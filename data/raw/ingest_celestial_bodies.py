#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb>=2.0.0", "pyarrow", "requests"]
# ///

"""Build the unified, consumer-facing `celestial_bodies` solar-system dataset.

Merges:
  - GCAT Worlds (Sun, planets, moons, dwarf planets, TNOs, Lagrange points)
  - NASA JPL Small-Body Database (~1.6M asteroids, TNOs, and comets)
  - DAMIT 3D Asteroid Shape Models (497 observed shape inversions & spin poles)
  - GCAT Landercat & Deepcat mission counts
  - Planetary 3D globe manifest (Solar System Scope / NASA PDS plates)

Emits one normalized row per solar-system body keyed by `body_id`, with
coalesced physical/orbital/3D properties so downstream consumers (Chat UI,
compendium.space website, DuckDB-WASM notebooks) are completely decoupled
from individual upstream ingests.
"""

from __future__ import annotations

import duckdb
import pyarrow as pa
import requests

from ingest_core import emit
from ingest_damit import fetch_damit_table

GCS_PARQUET_BASE = "https://storage.googleapis.com/trilogy_public_models/duckdb/launch_report"
PLANET_MESHES_MANIFEST_URL = (
    "https://storage.googleapis.com/trilogy_public_models/space/meshes/v1/planets/manifest.json"
)
HEADERS = {"User-Agent": "space_reporting/1.0 (compendium.space)"}
AU_KM = 149_597_870.7


def _fetch_planet_meshes_table() -> pa.Table:
    """Fetch planetary/moon 3D globe manifest keyed by body name."""
    try:
        resp = requests.get(PLANET_MESHES_MANIFEST_URL, headers=HEADERS, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
        base_url = str(payload.get("base_url") or "").rstrip("/")
        items = payload.get("items") or []
    except Exception:
        base_url = ""
        items = []

    rows: dict[str, list] = {
        "name_lower": [],
        "planet_glb_url": [],
        "planet_plate_url": [],
        "planet_shape_source": [],
        "has_rings": [],
    }
    seen: set[str] = set()
    for item in items:
        name = str(item.get("name") or "").strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        glb = item.get("glb")
        plate = item.get("plate")
        rows["name_lower"].append(name)
        rows["planet_glb_url"].append(f"{base_url}/{glb}" if glb and base_url else glb)
        rows["planet_plate_url"].append(f"{base_url}/{plate}" if plate and base_url else plate)
        rows["planet_shape_source"].append(item.get("texture_source") or "Planetary 3D Globe")
        rows["has_rings"].append(bool(item.get("has_rings", False)))

    return pa.table(
        rows,
        schema=pa.schema(
            [
                ("name_lower", pa.string()),
                ("planet_glb_url", pa.string()),
                ("planet_plate_url", pa.string()),
                ("planet_shape_source", pa.string()),
                ("has_rings", pa.bool_()),
            ]
        ),
    )


def build_celestial_bodies_table(
    parquet_base: str = GCS_PARQUET_BASE,
    damit_table: pa.Table | None = None,
    planet_meshes_table: pa.Table | None = None,
) -> pa.Table:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")

    base = parquet_base.rstrip("/")
    con.execute(f"CREATE VIEW worlds_src AS SELECT * FROM read_parquet('{base}/worlds.parquet')")
    con.execute(f"CREATE VIEW sbdb_src AS SELECT * FROM read_parquet('{base}/small_bodies.parquet')")
    con.execute(f"CREATE VIEW landercat_src AS SELECT * FROM read_parquet('{base}/landercat.parquet')")
    con.execute(f"CREATE VIEW deepcat_src AS SELECT * FROM read_parquet('{base}/deepcat.parquet')")

    if damit_table is not None:
        con.register("damit_src", damit_table)
    else:
        try:
            con.execute(
                f"CREATE VIEW damit_src AS SELECT * FROM read_parquet('{base}/damit_models.parquet')"
            )
            con.execute("SELECT count(*) FROM damit_src").fetchall()
        except Exception:
            con.register("damit_src", fetch_damit_table())

    p_meshes = planet_meshes_table if planet_meshes_table is not None else _fetch_planet_meshes_table()
    con.register("planet_meshes_src", p_meshes)

    query = f"""
    WITH worlds_norm AS (
        SELECT
            id_name,
            name,
            alt_name,
            id_type,
            world_type,
            CASE WHEN primary_body = 'EMB' THEN 'Sol' ELSE primary_body END AS raw_primary,
            radius_km,
            polar_radius_km,
            mass_kg,
            NULLIF(semi_major_axis_km, 0) AS semi_major_axis_km,
            NULLIF(periapsis_km, 0) AS periapsis_km,
            eccentricity,
            inclination_deg,
            rot_period_days,
            NULLIF(orb_period_days, 0) AS orb_period_days,
            ephemeris,
            -- GCAT assigns 10 to both Sun and Luna; Luna's NAIF SPK-ID is 301.
            CASE
                WHEN name = 'Luna' AND jpl_spk_id = 10 THEN 301::BIGINT
                ELSE jpl_spk_id::BIGINT
            END AS norm_spkid,
            -- Prefer actual bodies over barycenters/Lagrange points when matching SBDB spkid.
            ROW_NUMBER() OVER (
                PARTITION BY CASE WHEN name = 'Luna' AND jpl_spk_id = 10 THEN 301::BIGINT ELSE jpl_spk_id::BIGINT END
                ORDER BY CASE WHEN world_type IN ('DB', 'DL') THEN 1 ELSE 0 END, id_name, name
            ) AS spk_rank
        FROM worlds_src
    ),
    sbdb_dedup AS (
        SELECT
            *,
            ROW_NUMBER() OVER (
                PARTITION BY spkid
                ORDER BY CASE WHEN is_numbered THEN 0 ELSE 1 END, pdes
            ) AS sb_spk_rank
        FROM sbdb_src
    ),
    sbdb_comets AS (
        -- GCAT periodic comets (world_type = 'CP', e.g. '67P/', '9P/', '1P/')
        -- omit jpl_spk_id; match them 1-to-1 to SBDB comets by periodic pdes
        -- so they merge into one unified row instead of duplicating.
        SELECT
            upper(pdes) AS comet_pdes,
            MIN(spkid)::BIGINT AS comet_spkid
        FROM sbdb_dedup
        WHERE sb_spk_rank = 1
          AND kind = 'c'
          AND pdes IS NOT NULL
        GROUP BY 1
    ),
    worlds_joinable AS (
        SELECT
            w.*,
            COALESCE(
                CASE WHEN w.norm_spkid IS NOT NULL AND w.spk_rank = 1 THEN w.norm_spkid ELSE NULL END,
                sc.comet_spkid
            ) AS join_spkid
        FROM worlds_norm w
        LEFT JOIN sbdb_comets sc
          ON w.norm_spkid IS NULL
         AND w.world_type = 'CP'
         AND w.id_name IS NOT NULL
         AND upper(rtrim(w.id_name, '/')) = sc.comet_pdes
    ),
    moon_counts AS (
        SELECT
            raw_primary AS parent_name,
            COUNT(*)::BIGINT AS moon_count
        FROM worlds_norm
        WHERE raw_primary IS NOT NULL
          AND raw_primary NOT IN ('Sol', 'EMB')
          AND world_type IN ('W', 'M', 'AS')
        GROUP BY 1
    ),
    lander_counts AS (
        -- Resolve GCAT Landercat world aliases (e.g. '67P/' -> 'cp:67P',
        -- '9P/Tempel 1' -> 'cp:9P', 'Luna' -> 'name:luna') into canonical keys.
        SELECT
            CASE
                WHEN regexp_matches(trim(world), '^[0-9]+[Pp](/|$)')
                    THEN 'cp:' || upper(regexp_extract(trim(world), '^([0-9]+[Pp])', 1))
                ELSE 'name:' || lower(trim(world))
            END AS world_key,
            COUNT(*)::BIGINT AS lander_count
        FROM landercat_src
        WHERE world IS NOT NULL AND trim(world) NOT IN ('', '-', '?')
        GROUP BY 1
    ),
    deep_counts AS (
        SELECT
            CASE
                WHEN regexp_matches(trim(target_world), '^[0-9]+[Pp](/|$)')
                    THEN 'cp:' || upper(regexp_extract(trim(target_world), '^([0-9]+[Pp])', 1))
                ELSE 'name:' || lower(trim(target_world))
            END AS world_key,
            COUNT(*)::BIGINT AS deep_space_count
        FROM (
            SELECT
                CASE
                    WHEN dest IS NOT NULL AND dest NOT IN ('HCO', 'LOST', 'Lost', 'CLO', '-', '?') THEN dest
                    WHEN primary_body IS NOT NULL AND primary_body NOT IN ('Earth', '-', '?') THEN primary_body
                    ELSE NULL
                END AS target_world
            FROM deepcat_src
            WHERE substr(coalesce(type, ''), 1, 1) = 'P'
        )
        WHERE target_world IS NOT NULL AND trim(target_world) NOT IN ('', '-', '?')
        GROUP BY 1
    ),
    merged AS (
        SELECT
            w.id_name AS gcat_id,
            w.name AS w_name,
            w.alt_name AS w_alt_name,
            w.world_type AS w_world_type,
            w.raw_primary AS w_primary,
            w.radius_km AS w_radius_km,
            w.polar_radius_km AS w_polar_radius_km,
            w.mass_kg AS w_mass_kg,
            w.semi_major_axis_km AS w_sma_km,
            w.periapsis_km AS w_periapsis_km,
            w.eccentricity AS w_ecc,
            w.inclination_deg AS w_inc,
            w.rot_period_days AS w_rot_days,
            w.orb_period_days AS w_orb_days,
            w.ephemeris AS w_ephemeris,
            w.norm_spkid AS w_spkid,
            s.spkid::BIGINT AS s_spkid,
            s.pdes AS s_pdes,
            s.name AS s_name,
            s.full_name AS s_full_name,
            s.kind AS s_kind,
            s.is_numbered AS s_is_numbered,
            s.orbit_class AS s_orbit_class,
            s.neo AS s_neo,
            s.pha AS s_pha,
            s.semi_major_axis_au AS s_sma_au,
            s.eccentricity AS s_ecc,
            s.inclination_deg AS s_inc,
            s.perihelion_au AS s_peri_au,
            s.aphelion_au AS s_aph_au,
            s.period_years AS s_per_y,
            s.h_mag AS s_h_mag,
            s.diameter_km AS s_diam_km,
            s.albedo AS s_albedo,
            s.rot_period_h AS s_rot_h,
            s.spec_smass AS s_spec_smass,
            s.spec_tholen AS s_spec_tholen,
            s.moid_au AS s_moid_au,
            s.first_obs AS s_first_obs,
            s.last_obs AS s_last_obs,
            s.n_obs_used AS s_n_obs_used,
            d.spkid::BIGINT AS d_spkid,
            d.asteroid_number AS d_number,
            d.name AS d_name,
            d.designation AS d_designation,
            d.damit_asteroid_id,
            d.damit_model_id,
            d.nonconvex AS d_nonconvex,
            d.axis_b_ratio AS d_axis_b,
            d.axis_c_ratio AS d_axis_c,
            d.spin_lambda_deg AS d_spin_lambda,
            d.spin_beta_deg AS d_spin_beta,
            d.spin_period_h AS d_spin_period_h,
            d.glb_url AS d_glb_url,
            d.plate_url AS d_plate_url,
            d.shape_references AS d_refs
        FROM worlds_joinable w
        FULL OUTER JOIN sbdb_dedup s
          ON w.join_spkid IS NOT NULL
         AND s.spkid IS NOT NULL
         AND s.sb_spk_rank = 1
         AND w.join_spkid = s.spkid
        LEFT JOIN damit_src d
          ON COALESCE(w.norm_spkid, s.spkid) IS NOT NULL
         AND COALESCE(w.norm_spkid, s.spkid) = d.spkid
    ),
    enriched AS (
        SELECT
            -- Globally unique canonical body_id
            CASE
                WHEN m.gcat_id IS NOT NULL THEN 'gcat:' || m.gcat_id || ':' || m.w_name
                ELSE 'sbdb:' || m.s_pdes
            END AS body_id,
            COALESCE(m.w_spkid, m.s_spkid, m.d_spkid)::BIGINT AS spkid,
            m.s_pdes AS pdes,
            m.gcat_id,
            -- Clean human-readable name
            COALESCE(
                m.w_name,
                CASE
                    WHEN m.s_kind = 'a' AND m.s_is_numbered AND m.s_name IS NOT NULL AND m.s_pdes IS NOT NULL
                        THEN m.s_pdes || ' ' || m.s_name
                    WHEN m.d_number IS NOT NULL AND m.d_name IS NOT NULL
                        THEN m.d_number::VARCHAR || ' ' || m.d_name
                    ELSE COALESCE(m.s_name, m.s_full_name, m.s_pdes)
                END
            ) AS name,
            COALESCE(m.s_full_name, m.w_name, m.s_pdes) AS full_name,
            COALESCE(m.w_alt_name, m.d_designation) AS alt_name,
            -- Unified category decoupled from upstream catalogs
            CASE
                WHEN m.w_world_type = '*' THEN 'Star'
                WHEN m.w_world_type = 'P' THEN 'Planet'
                WHEN m.w_primary IS NOT NULL AND m.w_primary NOT IN ('Sol', 'EMB')
                     AND m.w_world_type IN ('W', 'M', 'AS') THEN 'Moon'
                WHEN m.w_world_type = 'W' THEN 'Dwarf Planet / Major World'
                WHEN m.w_world_type = 'DL' THEN 'Lagrange Point'
                WHEN m.w_world_type = 'DB' THEN 'Barycenter'
                WHEN m.w_world_type IN ('C', 'CP') OR m.s_kind = 'c' THEN 'Comet'
                WHEN m.w_world_type IN ('A', 'AS') OR m.s_kind = 'a' THEN 'Asteroid'
                ELSE 'Small Body'
            END AS category,
            COALESCE(
                m.w_world_type,
                CASE WHEN m.s_kind = 'c' THEN 'C' ELSE 'A' END
            ) AS world_type,
            m.s_orbit_class AS orbit_class,
            CASE m.s_orbit_class
                WHEN 'IEO' THEN 'Atira (Interior Earth)'
                WHEN 'ATE' THEN 'Aten (Near-Earth)'
                WHEN 'APO' THEN 'Apollo (Near-Earth)'
                WHEN 'AMO' THEN 'Amor (Near-Earth)'
                WHEN 'MCA' THEN 'Mars-Crossing'
                WHEN 'IMB' THEN 'Inner Main Belt'
                WHEN 'MBA' THEN 'Main Belt Asteroid'
                WHEN 'OMB' THEN 'Outer Main Belt'
                WHEN 'TJN' THEN 'Jupiter Trojan'
                WHEN 'CEN' THEN 'Centaur'
                WHEN 'TNO' THEN 'Trans-Neptunian Object'
                WHEN 'JFc' THEN 'Jupiter-Family Comet'
                WHEN 'JFC' THEN 'Jupiter-Family Comet'
                WHEN 'HTC' THEN 'Halley-Type Comet'
                WHEN 'ETc' THEN 'Encke-Type Comet'
                WHEN 'CTc' THEN 'Chiron-Type Comet'
                WHEN 'HYP' THEN 'Hyperbolic Comet'
                WHEN 'PAR' THEN 'Parabolic Comet'
                WHEN 'COM' THEN 'Comet'
                ELSE m.s_orbit_class
            END AS orbit_class_label,
            CASE
                WHEN m.w_world_type = '*' THEN NULL
                WHEN m.w_primary IS NOT NULL AND m.w_primary NOT IN ('Sol', 'EMB') THEN m.w_primary
                ELSE 'Sun'
            END AS primary_body,
            COALESCE(m.s_is_numbered, false) AS is_numbered,
            COALESCE(m.s_neo, false) AS is_neo,
            COALESCE(m.s_pha, false) AS is_pha,
            -- Coalesced physical measurements (canonical units: km, kg, hours, AU, days)
            COALESCE(m.w_radius_km, CASE WHEN m.s_diam_km IS NOT NULL THEN m.s_diam_km / 2.0 ELSE NULL END) AS radius_km,
            COALESCE(
                m.w_polar_radius_km,
                CASE
                    WHEN COALESCE(m.w_radius_km, m.s_diam_km / 2.0) IS NOT NULL AND m.d_axis_c IS NOT NULL
                        THEN COALESCE(m.w_radius_km, m.s_diam_km / 2.0) * m.d_axis_c
                    ELSE NULL
                END
            ) AS polar_radius_km,
            COALESCE(m.s_diam_km, CASE WHEN m.w_radius_km IS NOT NULL THEN m.w_radius_km * 2.0 ELSE NULL END) AS diameter_km,
            m.w_mass_kg AS mass_kg,
            m.s_albedo AS albedo,
            m.s_h_mag AS h_mag,
            m.s_spec_smass AS spec_smass,
            m.s_spec_tholen AS spec_tholen,
            -- Coalesced heliocentric semi-major axis in AU (NULL for moons and the Sun)
            CASE
                WHEN m.w_world_type = '*' THEN NULL
                WHEN m.w_primary IS NOT NULL AND m.w_primary NOT IN ('Sol', 'EMB')
                     AND m.w_world_type IN ('W', 'M', 'AS') THEN NULL
                ELSE COALESCE(
                    m.s_sma_au,
                    CASE WHEN m.w_sma_km IS NOT NULL THEN m.w_sma_km / {AU_KM} ELSE NULL END,
                    CASE WHEN m.w_orb_days IS NOT NULL AND m.w_orb_days > 0 THEN POWER(m.w_orb_days / 365.25, 2.0 / 3.0) ELSE NULL END,
                    CASE WHEN m.w_periapsis_km IS NOT NULL THEN m.w_periapsis_km / {AU_KM} ELSE NULL END
                )
            END AS semi_major_axis_au,
            CASE
                WHEN m.w_name = 'Luna' AND m.w_sma_km IS NULL THEN 384400.0
                ELSE COALESCE(
                    m.w_sma_km,
                    CASE WHEN m.s_sma_au IS NOT NULL THEN m.s_sma_au * {AU_KM} ELSE NULL END
                )
            END AS semi_major_axis_km,
            m.w_periapsis_km AS periapsis_km,
            m.s_peri_au AS perihelion_au,
            m.s_aph_au AS aphelion_au,
            COALESCE(m.w_ecc, m.s_ecc) AS eccentricity,
            COALESCE(m.w_inc, m.s_inc) AS inclination_deg,
            COALESCE(m.w_orb_days, CASE WHEN m.s_per_y IS NOT NULL THEN m.s_per_y * 365.25 ELSE NULL END) AS orb_period_days,
            COALESCE(
                m.d_spin_period_h,
                CASE WHEN m.w_rot_days IS NOT NULL THEN m.w_rot_days * 24.0 ELSE NULL END,
                m.s_rot_h
            ) AS rot_period_hours,
            m.s_moid_au AS moid_au,
            m.s_first_obs AS first_obs,
            m.s_last_obs AS last_obs,
            m.s_n_obs_used::BIGINT AS n_obs_used,
            COALESCE(m.w_ephemeris, CASE WHEN m.d_spkid IS NOT NULL THEN 'DAMIT / JPL SBDB' WHEN m.s_pdes IS NOT NULL THEN 'JPL SBDB' ELSE NULL END) AS ephemeris,
            -- 3D shape & spin properties (DAMIT or planetary globe)
            (m.d_spkid IS NOT NULL OR pm.planet_glb_url IS NOT NULL) AS has_3d_model,
            CASE
                WHEN m.d_spkid IS NOT NULL THEN 'DAMIT'
                WHEN pm.planet_glb_url IS NOT NULL THEN pm.planet_shape_source
                ELSE NULL
            END AS shape_model_source,
            COALESCE(pm.has_rings, false) AS has_rings,
            m.damit_asteroid_id::BIGINT AS damit_asteroid_id,
            m.damit_model_id::BIGINT AS damit_model_id,
            COALESCE(m.d_nonconvex, false) AS nonconvex,
            m.d_axis_b AS axis_b_ratio,
            m.d_axis_c AS axis_c_ratio,
            m.d_spin_lambda AS spin_lambda_deg,
            m.d_spin_beta AS spin_beta_deg,
            COALESCE(m.d_glb_url, pm.planet_glb_url) AS model_glb_url,
            COALESCE(m.d_plate_url, pm.planet_plate_url) AS model_plate_url,
            m.d_refs AS shape_references,
            -- Exploration counts
            COALESCE(mc.moon_count, 0)::BIGINT AS moon_count,
            COALESCE(lc.lander_count, 0)::BIGINT AS lander_count,
            COALESCE(dc.deep_space_count, 0)::BIGINT AS deep_space_count,
            -- Source provenance
            (m.gcat_id IS NOT NULL) AS in_gcat,
            (m.s_pdes IS NOT NULL) AS in_sbdb,
            (m.d_spkid IS NOT NULL) AS in_damit
        FROM merged m
        LEFT JOIN planet_meshes_src pm
          ON m.w_name IS NOT NULL AND lower(m.w_name) = pm.name_lower
        LEFT JOIN moon_counts mc
          ON m.w_name IS NOT NULL AND m.w_name = mc.parent_name
        LEFT JOIN lander_counts lc
          ON (
              CASE
                  WHEN (m.w_world_type = 'CP' OR m.s_kind = 'c')
                       AND COALESCE(m.s_pdes, rtrim(m.gcat_id, '/')) IS NOT NULL
                       AND regexp_matches(COALESCE(m.s_pdes, rtrim(m.gcat_id, '/')), '^[0-9]+[Pp]$')
                      THEN 'cp:' || upper(COALESCE(m.s_pdes, rtrim(m.gcat_id, '/')))
                  WHEN m.w_name IS NOT NULL
                      THEN 'name:' || lower(trim(m.w_name))
                  ELSE NULL
              END
          ) = lc.world_key
        LEFT JOIN deep_counts dc
          ON (
              CASE
                  WHEN (m.w_world_type = 'CP' OR m.s_kind = 'c')
                       AND COALESCE(m.s_pdes, rtrim(m.gcat_id, '/')) IS NOT NULL
                       AND regexp_matches(COALESCE(m.s_pdes, rtrim(m.gcat_id, '/')), '^[0-9]+[Pp]$')
                      THEN 'cp:' || upper(COALESCE(m.s_pdes, rtrim(m.gcat_id, '/')))
                  WHEN m.w_name IS NOT NULL
                      THEN 'name:' || lower(trim(m.w_name))
                  ELSE NULL
              END
          ) = dc.world_key
    )
    SELECT *
    FROM enriched
    ORDER BY
        in_gcat DESC,
        in_damit DESC,
        category,
        orbit_class,
        spkid,
        body_id
    """
    return con.sql(query).to_arrow_table()


if __name__ == "__main__":
    emit(build_celestial_bodies_table())
