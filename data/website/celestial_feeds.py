"""Solar system website aggregates built from the unified `celestial_bodies` model.

Reads the canonical `celestial_bodies` view (merging GCAT Worlds, NASA JPL SBDB,
and DAMIT 3D asteroid shape models) alongside GCAT Landercat and Deepcat to
publish:
  - `planets`: all GCAT Worlds + all DAMIT 3D asteroids (with full JPL SBDB
    orbital & physical telemetry) + all curated notable SBDB asteroids & comets
  - `small_bodies`: population histograms, diameter bins, spectral taxonomy,
    and the 200 notable small bodies linked to their canonical page slugs.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

AU_KM = 149_597_870.7

PLANET_ORDER = [
    "Sun",
    "Mercury",
    "Venus",
    "Earth",
    "Mars",
    "Jupiter",
    "Saturn",
    "Uranus",
    "Neptune",
    "Pluto",
    "Ceres",
    "Eris",
    "Haumea",
    "Makemake",
]

WORLD_TYPE_LABELS = {
    "*": "Star",
    "P": "Planet",
    "W": "Major World / Dwarf Planet",
    "M": "Moon",
    "A": "Asteroid",
    "AS": "Asteroid Moon",
    "C": "Comet",
    "CP": "Periodic Comet",
    "DL": "Lagrange Point",
    "DB": "Barycenter",
}

LANDER_TYPE_LABELS = {
    "L": "Lander",
    "LR": "Lander / Rover",
    "RO": "Rover",
    "LA": "Lander / Ascent",
    "LP": "Lander Probe",
    "LI": "Lander / Impactor",
    "LO": "Lander / Orbiter",
    "I": "Impactor",
    "AV": "Atmospheric Probe",
    "AX": "Atmospheric Descent",
    "H": "Crewed Lander",
    "O": "Orbiter Impact",
    "C": "Component",
    "R": "Rocket Stage",
    "P": "Probe",
}

SBDB_CLASS_LABELS = {
    "MBA": "Main Belt Asteroid",
    "OMB": "Outer Main Belt",
    "IMB": "Inner Main Belt",
    "MCA": "Mars-Crossing",
    "APO": "Apollo (Near-Earth)",
    "AMO": "Amor (Near-Earth)",
    "ATE": "Aten (Near-Earth)",
    "IEO": "Atira (Interior Earth)",
    "TJN": "Jupiter Trojan",
    "TNO": "Trans-Neptunian Object",
    "CEN": "Centaur",
    "JFc": "Jupiter-Family Comet",
    "JFC": "Jupiter-Family Comet",
    "HTC": "Halley-Type Comet",
    "ETc": "Encke-Type Comet",
    "CTc": "Chiron-Type Comet",
    "PAR": "Parabolic Comet",
    "HYP": "Hyperbolic Comet",
    "COM": "Comet",
    "AST": "Other Asteroid",
    "HYA": "Hyperbolic Asteroid",
}

NOTABLE_SBDB_PDES = (
    "1",       # Ceres
    "2",       # Pallas
    "3",       # Juno
    "4",       # Vesta
    "10",      # Hygiea
    "16",      # Psyche
    "243",     # Ida
    "433",     # Eros
    "951",     # Gaspra
    "1566",    # Icarus
    "2060",    # Chiron
    "4179",    # Toutatis
    "10199",   # Chariklo
    "20000",   # Varuna
    "25143",   # Itokawa
    "50000",   # Quaoar
    "65803",   # Didymos
    "90377",   # Sedna
    "90482",   # Orcus
    "99942",   # Apophis
    "101955",  # Bennu
    "134340",  # Pluto
    "136108",  # Haumea
    "136199",  # Eris
    "136472",  # Makemake
    "162173",  # Ryugu
    "486958",  # Arrokoth
    "1P",      # Halley
    "2P",      # Encke
    "9P",      # Tempel 1
    "67P",     # Churyumov-Gerasimenko
    "81P",     # Wild 2
    "103P",    # Hartley 2
    "1I",      # 'Oumuamua
    "2I",      # Borisov
)


def _opt_num(val: Any, digits: int = 3) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, digits)


def _opt_str(val: Any) -> str | None:
    if val is None:
        return None
    s = str(val).strip()
    return None if not s or s in ("-", "?") else s


_PERIODIC_COMET_RE = re.compile(r"^(\d+P)(?:/.*)?$", re.IGNORECASE)


def normalize_world_alias(raw: str | None) -> str | None:
    """Normalize a GCAT world/target label into a canonical lookup key.

    Resolves GCAT comet aliases such as `'67P/'` and `'9P/Tempel 1'` to
    `'cp:67P'` / `'cp:9P'`, and standard world names (`'Luna'`, `'Ryugu'`)
    to `'name:<lower>'`.
    """
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned in ("-", "?"):
        return None
    m = _PERIODIC_COMET_RE.match(cleaned)
    if m:
        return f"cp:{m.group(1).upper()}"
    return f"name:{cleaned.lower()}"


def body_world_keys(
    name: str,
    *,
    gcat_id: str | None = None,
    pdes: str | None = None,
    full_name: str | None = None,
) -> list[str]:
    """Return ordered, deduplicated canonical lookup keys for a celestial body."""
    keys: list[str] = []
    for candidate in (name, gcat_id, pdes, full_name):
        key = normalize_world_alias(candidate)
        if key and key not in keys:
            keys.append(key)
    return keys


def _lookup_world_entries(
    mapping: dict[str, list[dict]],
    keys: list[str],
) -> list[dict]:
    """Collect entries matching any alias key, preserving order without duplicates."""
    out: list[dict] = []
    seen_ids: set[int] = set()
    for key in keys:
        for entry in mapping.get(key, ()):
            marker = id(entry)
            if marker not in seen_ids:
                seen_ids.add(marker)
                out.append(entry)
    return out


def _bare_slug_token(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")


def _resolve_small_body_slug(
    name: str,
    pdes: str | None,
    category: str,
    used_slugs: set[str],
    slugify: Callable[[str, set[str], str], str],
) -> str:
    """Choose a clean, memorable slug for an asteroid or comet.

    - Numbered asteroids like '14 Irene' prefer bare 'irene' unless it collides
      with an existing planet/moon (e.g. '52 Europa' -> '52-europa').
    - Comets like '1P/Halley' use '1p-halley' (or designation + name) so
      periodic designations stay unambiguous.
    """
    if category == "Comet":
        base = f"{pdes} {name}" if pdes and pdes.lower() not in name.lower() else name
        return slugify(base, used_slugs, "comet")

    # Strip leading minor-planet number (e.g. '14 Irene' -> 'Irene') for cleaner URLs
    bare_name = re.sub(r"^\d+\s+", "", name).strip()
    candidate = _bare_slug_token(bare_name)
    if candidate and candidate not in used_slugs:
        used_slugs.add(candidate)
        return candidate

    if pdes:
        numbered = _bare_slug_token(f"{pdes}-{bare_name}") if bare_name else _bare_slug_token(pdes)
        if numbered and numbered not in used_slugs:
            used_slugs.add(numbered)
            return numbered

    return slugify(name, used_slugs, "body")


def collect_planets_and_small_bodies(
    con,
    slugify: Callable[[str, set[str], str], str],
    org_meta: dict[str, dict],
    org_slug_by_code: dict[str, str],
    earth_object_stats: dict[str, Any],
) -> tuple[list[dict], dict[str, Any]]:
    """Aggregate unified `celestial_bodies` + Landercat + Deepcat website feeds."""

    # ------------------------------------------------------------------
    # 1. Load landers grouped by canonicalized target world alias key
    # ------------------------------------------------------------------
    landers_by_world: dict[str, list[dict]] = defaultdict(list)
    total_landers = 0
    for row in con.execute("""
        SELECT
            lander_jcat, land_datetime, lander_name, lander_owner, lander_state,
            world, longitude, latitude, lander_type, lander_status,
            lander_launch_date::VARCHAR, land_date::VARCHAR, off_date::VARCHAR,
            duration_days, landing_site, comment
        FROM landercat
        WHERE world IS NOT NULL
        ORDER BY land_date ASC NULLS LAST, lander_jcat ASC
    """).fetchall():
        total_landers += 1
        wkey = normalize_world_alias(_opt_str(row[5]))
        if not wkey:
            continue
        owner_code = _opt_str(row[3])
        ltype = _opt_str(row[8]) or "L"
        landers_by_world[wkey].append(
            {
                "jcat": row[0],
                "name": _opt_str(row[2]) or row[0],
                "owner_code": owner_code,
                "owner_name": org_meta.get(owner_code or "", {}).get("short_name") or owner_code,
                "owner_slug": org_slug_by_code.get(owner_code) if owner_code else None,
                "state": _opt_str(row[4]),
                "longitude": _opt_num(row[6], 2),
                "latitude": _opt_num(row[7], 2),
                "lander_type": ltype,
                "lander_type_label": LANDER_TYPE_LABELS.get(ltype, ltype),
                "status": _opt_str(row[9]),
                "launch_date": row[10],
                "land_date": row[11] or _opt_str(row[1]),
                "off_date": row[12],
                "duration_days": _opt_num(row[13], 1),
                "landing_site": _opt_str(row[14]),
                "comment": _opt_str(row[15]),
            }
        )

    # ------------------------------------------------------------------
    # 2. Load deep-space spacecraft grouped by canonicalized world alias key
    # ------------------------------------------------------------------
    deep_by_world: dict[str, list[dict]] = defaultdict(list)
    total_deep_space_craft = con.execute("SELECT count(*) FROM deepcat").fetchone()[0]
    for row in con.execute("""
        SELECT
            deep_jcat, name, launch_date::VARCHAR, primary_body, dest, status,
            owner, state, mass, op_orbit, type
        FROM deepcat
        WHERE substr(coalesce(type, ''), 1, 1) = 'P'
        ORDER BY launch_date DESC NULLS LAST
    """).fetchall():
        entry = {
            "jcat": row[0],
            "name": _opt_str(row[1]) or row[0],
            "launch_date": row[2],
            "primary_body": _opt_str(row[3]),
            "dest": _opt_str(row[4]),
            "status": _opt_str(row[5]),
            "owner": _opt_str(row[6]),
            "state": _opt_str(row[7]),
            "mass_kg": _opt_num(row[8], 1),
            "op_orbit": _opt_str(row[9]),
        }
        dest = entry["dest"]
        prim = entry["primary_body"]
        if dest and dest not in ("HCO", "LOST", "Lost", "CLO"):
            dkey = normalize_world_alias(dest)
            if dkey:
                deep_by_world[dkey].append(entry)
        elif prim and prim != "Earth":
            pkey = normalize_world_alias(prim)
            if pkey:
                deep_by_world[pkey].append(entry)

    # ------------------------------------------------------------------
    # 3. Identify curated 200 notable SBDB bodies (landmarks, large belt,
    #    prominent PHAs, famous comets) directly from unified celestial_bodies
    # ------------------------------------------------------------------
    notable_sql = ", ".join(f"'{p}'" for p in NOTABLE_SBDB_PDES)
    notable_rows = con.execute(f"""
        WITH ranked AS (
            SELECT
                body_id, spkid, pdes, name, full_name, category, orbit_class,
                orbit_class_label, is_neo, is_pha, semi_major_axis_au,
                eccentricity, inclination_deg, perihelion_au, aphelion_au,
                orb_period_days, h_mag, diameter_km, albedo, rot_period_hours,
                spec_smass, spec_tholen, moid_au, first_obs, last_obs, n_obs_used,
                CASE WHEN pdes IN ({notable_sql}) THEN 1 ELSE 0 END AS is_notable
            FROM celestial_bodies
            WHERE in_sbdb = true
              AND (
                  pdes IN ({notable_sql})
                  OR (diameter_km IS NOT NULL AND diameter_km >= 110)
                  OR (is_pha = true AND diameter_km IS NOT NULL AND diameter_km >= 2.2)
                  OR (category = 'Comet' AND (diameter_km IS NOT NULL OR pdes IN ('1P','2P','9P','67P','81P','103P')))
              )
        )
        SELECT *
        FROM ranked
        ORDER BY
            is_notable DESC,
            CASE WHEN category = 'Comet' THEN 1 ELSE 0 END DESC,
            coalesce(diameter_km, 0) DESC,
            coalesce(h_mag, 99) ASC
        LIMIT 200
    """).fetchall()
    notable_body_ids = {row[0] for row in notable_rows}

    # ------------------------------------------------------------------
    # 4. Select all catalogued bodies for full pages from `celestial_bodies`:
    #    - All GCAT Worlds (Sun, Planets, Moons, Major Worlds/Dwarfs, visited bodies)
    #    - All DAMIT 3D shape-modeled asteroids (with full JPL SBDB telemetry!)
    #    - All remaining curated notable SBDB asteroids & comets
    # ------------------------------------------------------------------
    notable_ids_sql = ", ".join("'" + bid.replace("'", "''") + "'" for bid in sorted(notable_body_ids))
    visited_cp_pdes = sorted(
        key[3:]
        for key in (set(landers_by_world) | set(deep_by_world))
        if key.startswith("cp:")
    )
    visited_cp_sql = ", ".join("'" + p.replace("'", "''") + "'" for p in visited_cp_pdes)
    visited_cp_clause = (
        f"OR (world_type = 'CP' AND upper(rtrim(coalesce(gcat_id, ''), '/')) IN ({visited_cp_sql}))"
        if visited_cp_sql
        else ""
    )
    notable_or_clause = f"OR body_id IN ({notable_ids_sql})" if notable_ids_sql else ""
    raw_bodies = con.execute(f"""
        SELECT
            body_id, spkid, pdes, gcat_id, name, full_name, alt_name,
            category, world_type, orbit_class, orbit_class_label,
            primary_body, is_numbered, is_neo, is_pha,
            radius_km, polar_radius_km, diameter_km, mass_kg, albedo,
            h_mag, spec_smass, spec_tholen,
            semi_major_axis_au, semi_major_axis_km, periapsis_km,
            perihelion_au, aphelion_au, eccentricity, inclination_deg,
            orb_period_days, rot_period_hours, moid_au,
            first_obs, last_obs, n_obs_used, ephemeris,
            has_3d_model, shape_model_source, has_rings,
            damit_asteroid_id, damit_model_id, nonconvex,
            axis_b_ratio, axis_c_ratio, spin_lambda_deg, spin_beta_deg,
            model_glb_url, model_plate_url, shape_references,
            moon_count, lander_count, deep_space_count,
            in_gcat, in_sbdb, in_damit
        FROM celestial_bodies
        WHERE (
            in_gcat = true AND (
                world_type IN ('*', 'P', 'W', 'M')
                OR lander_count > 0
                OR deep_space_count > 0
                {visited_cp_clause}
            )
        )
        OR in_damit = true
        {notable_or_clause}
    """).fetchall()

    # Guard against duplicate periodic-comet rows if running against an older
    # un-merged celestial_bodies.parquet (prefer unified GCAT+SBDB rows).
    comet_best_by_key: dict[str, tuple[tuple[int, int], int]] = {}
    for idx, row in enumerate(raw_bodies):
        if row[7] != "Comet":
            continue
        ckey = normalize_world_alias(_opt_str(row[2]) or _opt_str(row[3]) or _opt_str(row[5]))
        if not ckey or not ckey.startswith("cp:"):
            continue
        score = (int(bool(row[53]) and bool(row[54])), int(bool(row[54])), int(bool(row[53])))
        prev = comet_best_by_key.get(ckey)
        if prev is None or score > prev[0]:
            comet_best_by_key[ckey] = (score, idx)
    if comet_best_by_key:
        keep_indices = {idx for _, idx in comet_best_by_key.values()}
        deduped_bodies = []
        for idx, row in enumerate(raw_bodies):
            if row[7] == "Comet":
                ckey = normalize_world_alias(_opt_str(row[2]) or _opt_str(row[3]) or _opt_str(row[5]))
                if ckey and ckey.startswith("cp:") and idx not in keep_indices:
                    continue
            deduped_bodies.append(row)
        raw_bodies = deduped_bodies

    # Sort cleanly:
    # 0. Sun -> 8 Planets -> Pluto/Ceres/Eris/Haumea/Makemake
    # 1. Other GCAT Planets / Major Worlds / Dwarfs
    # 2. GCAT Moons grouped by parent planet
    # 3. GCAT Visited small bodies
    # 4. DAMIT 3D asteroids (largest diameter first, then minor-planet number)
    # 5. Notable SBDB comets & asteroids
    planet_idx = {name: i for i, name in enumerate(PLANET_ORDER)}

    def body_sort_key(row):
        name = _opt_str(row[4]) or row[0]
        category = row[7]
        wtype = _opt_str(row[8]) or "-"
        prim = _opt_str(row[11])
        radius = row[15] or 0.0
        landers_n = row[51] or 0
        in_gcat = bool(row[53])
        in_damit = bool(row[55])
        spkid = row[1] or 999_999_999
        if in_gcat:
            if name in planet_idx:
                return (0, planet_idx[name], -radius, 0, name)
            if wtype == "P":
                return (1, 0, -radius, 0, name)
            if wtype == "W" and prim in (None, "Sun", "Sol", "EMB"):
                return (2, 0, -radius, 0, name)
            if category == "Moon":
                return (3, planet_idx.get(prim or "", 99), -radius, 0, name)
            return (4, 0, -landers_n, -radius, name)
        if in_damit:
            return (5, 0, -radius, spkid, name)
        return (6, 0 if category == "Comet" else 1, -radius, spkid, name)

    raw_bodies.sort(key=body_sort_key)

    # Assign canonical slugs: GCAT worlds first so planets & moons always keep their
    # iconic bare slugs (e.g. 'europa', 'io', 'dione'), while colliding asteroids
    # cleanly disambiguate ('52-europa', '85-io', '106-dione').
    world_slugs: set[str] = set()
    world_slug_by_body_id: dict[str, str] = {}
    world_slug_by_name: dict[str, str] = {}
    world_slug_by_spkid: dict[int, str] = {}

    for row in raw_bodies:
        body_id = row[0]
        spkid = int(row[1]) if row[1] is not None else None
        pdes = _opt_str(row[2])
        name = _opt_str(row[4]) or body_id
        category = row[7]
        in_gcat = bool(row[53])
        if in_gcat and category not in ("Asteroid", "Comet"):
            sl = slugify(name, world_slugs, "world")
            world_slug_by_name[name] = sl
        else:
            sl = _resolve_small_body_slug(name, pdes, category, world_slugs, slugify)
            if in_gcat and name not in world_slug_by_name:
                world_slug_by_name[name] = sl
        world_slug_by_body_id[body_id] = sl
        if spkid is not None:
            world_slug_by_spkid[spkid] = sl

    # Group moons by parent planet/world
    moons_by_parent: dict[str, list[dict]] = defaultdict(list)
    for row in raw_bodies:
        if row[7] != "Moon":
            continue
        name = _opt_str(row[4]) or row[0]
        prim = _opt_str(row[11])
        if prim and prim != "Sun":
            moon_keys = body_world_keys(
                name,
                gcat_id=_opt_str(row[3]),
                pdes=_opt_str(row[2]),
                full_name=_opt_str(row[5]),
            )
            moons_by_parent[prim].append(
                {
                    "name": name,
                    "slug": world_slug_by_body_id.get(row[0]),
                    "radius_km": _opt_num(row[15], 1),
                    "orb_period_days": _opt_num(row[30], 2),
                    "semi_major_axis_km": _opt_num(row[24], 0) if (row[24] and row[24] > 0) else None,
                    "lander_count": len(_lookup_world_entries(landers_by_world, moon_keys)),
                }
            )
    for prim_list in moons_by_parent.values():
        prim_list.sort(key=lambda m: -(m["radius_km"] or 0))

    planets: list[dict] = []
    for rank, row in enumerate(raw_bodies, 1):
        body_id = row[0]
        spkid = int(row[1]) if row[1] is not None else None
        pdes = _opt_str(row[2])
        gcat_id = _opt_str(row[3])
        name = _opt_str(row[4]) or body_id
        full_name = _opt_str(row[5]) or name
        alt_name = _opt_str(row[6])
        category = row[7]
        wtype = _opt_str(row[8]) or "-"
        orbit_class = _opt_str(row[9])
        orbit_class_label = _opt_str(row[10])
        prim = _opt_str(row[11])
        in_gcat = bool(row[53])
        in_sbdb = bool(row[54])
        in_damit = bool(row[55])
        rot_h = _opt_num(row[31], 3)

        wkeys = body_world_keys(name, gcat_id=gcat_id, pdes=pdes, full_name=full_name)
        landers = _lookup_world_entries(landers_by_world, wkeys)
        deep_all = _lookup_world_entries(deep_by_world, wkeys)
        deep_craft = deep_all[:40]
        moons = moons_by_parent.get(name, [])

        orbiting_summary = None
        if name == "Earth" and in_gcat:
            orbiting_summary = {
                "total_catalogued": earth_object_stats["total_objects"],
                "in_orbit": earth_object_stats["objects_in_orbit"],
                "active_payloads": earth_object_stats["active_payloads"],
            }

        sbdb_block = None
        if in_sbdb and pdes:
            sbdb_block = {
                "spkid": spkid,
                "pdes": pdes,
                "orbit_class": orbit_class or "",
                "orbit_class_label": orbit_class_label or orbit_class or "",
                "diameter_km": _opt_num(row[17], 2),
                "albedo": _opt_num(row[19], 3),
                "rot_period_h": rot_h,
                "spec_smass": _opt_str(row[21]),
                "spec_tholen": _opt_str(row[22]),
                "h_mag": _opt_num(row[20], 2),
                "semi_major_axis_au": _opt_num(row[23], 4),
                "eccentricity": _opt_num(row[28], 4),
                "inclination_deg": _opt_num(row[29], 2),
                "n_obs_used": int(row[35]) if row[35] is not None else None,
                "first_obs": row[33],
                "last_obs": row[34],
            }

        planets.append(
            {
                "rank": rank,
                "slug": world_slug_by_body_id[body_id],
                "body_id": body_id,
                "id_name": gcat_id or pdes or (str(spkid) if spkid is not None else body_id),
                "name": name,
                "alt_name": alt_name or (full_name if full_name != name else None),
                "world_type": wtype,
                "category": category,
                "primary_body": prim,
                "primary_slug": world_slug_by_name.get(prim) if prim else None,
                "radius_km": _opt_num(row[15], 2),
                "polar_radius_km": _opt_num(row[16], 2),
                "mass_kg": float(row[18]) if row[18] is not None else None,
                "semi_major_axis_km": _opt_num(row[24], 1),
                "semi_major_axis_au": _opt_num(row[23], 4),
                "periapsis_km": _opt_num(row[25], 1),
                "eccentricity": _opt_num(row[28], 4),
                "inclination_deg": _opt_num(row[29], 2),
                "rot_period_days": _opt_num(rot_h / 24.0, 4) if rot_h is not None else None,
                "orb_period_days": _opt_num(row[30], 2),
                "ephemeris": _opt_str(row[36]),
                "jpl_spk_id": spkid,
                "has_3d_model": bool(row[37]),
                "in_gcat": in_gcat,
                "in_sbdb": in_sbdb,
                "in_damit": in_damit,
                "moon_count": len(moons),
                "moons": moons,
                "lander_count": len(landers),
                "landers": landers,
                "deep_space_count": len(deep_all),
                "deep_space_craft": deep_craft,
                "orbiting_summary": orbiting_summary,
                "sbdb": sbdb_block,
            }
        )

    # ------------------------------------------------------------------
    # 5. Aggregate NASA JPL Small-Body population statistics from unified table
    # ------------------------------------------------------------------
    sb_totals = con.execute("""
        SELECT
            count(*) AS total,
            count(*) FILTER (WHERE category != 'Comet') AS asteroids,
            count(*) FILTER (WHERE category != 'Comet' AND is_numbered) AS numbered_asteroids,
            count(*) FILTER (WHERE category != 'Comet' AND NOT is_numbered) AS unnumbered_asteroids,
            count(*) FILTER (WHERE category = 'Comet') AS comets,
            count(*) FILTER (WHERE is_neo) AS neos,
            count(*) FILTER (WHERE is_pha) AS phas,
            count(*) FILTER (WHERE diameter_km IS NOT NULL) AS with_diameter,
            count(*) FILTER (WHERE albedo IS NOT NULL) AS with_albedo,
            count(*) FILTER (WHERE rot_period_hours IS NOT NULL) AS with_rot,
            count(*) FILTER (WHERE spec_smass IS NOT NULL OR spec_tholen IS NOT NULL) AS with_spectral,
            max(celestial_updated_through)::VARCHAR AS updated_at
        FROM celestial_bodies
        WHERE in_sbdb = true
    """).fetchone()

    orbit_classes = [
        {
            "code": row[0],
            "label": SBDB_CLASS_LABELS.get(row[0], row[0]),
            "count": int(row[1]),
            "neos": int(row[2]),
            "phas": int(row[3]),
            "with_diameter": int(row[4]),
        }
        for row in con.execute("""
            SELECT
                orbit_class,
                count(*) AS n,
                count(*) FILTER (WHERE is_neo) AS neos,
                count(*) FILTER (WHERE is_pha) AS phas,
                count(*) FILTER (WHERE diameter_km IS NOT NULL) AS with_diam
            FROM celestial_bodies
            WHERE in_sbdb = true AND orbit_class IS NOT NULL
            GROUP BY 1
            ORDER BY 2 DESC
        """).fetchall()
    ]

    spectral_classes = [
        {"taxonomy": row[0], "count": int(row[1])}
        for row in con.execute("""
            SELECT coalesce(spec_smass, spec_tholen) AS tax, count(*) AS n
            FROM celestial_bodies
            WHERE in_sbdb = true AND (spec_smass IS NOT NULL OR spec_tholen IS NOT NULL)
            GROUP BY 1
            ORDER BY 2 DESC
            LIMIT 16
        """).fetchall()
    ]

    diameter_bins = [
        {"bucket": row[0], "count": int(row[1])}
        for row in con.execute("""
            SELECT bucket, count(*) AS n
            FROM (
                SELECT CASE
                    WHEN diameter_km < 1 THEN '< 1 km'
                    WHEN diameter_km < 5 THEN '1 – 5 km'
                    WHEN diameter_km < 10 THEN '5 – 10 km'
                    WHEN diameter_km < 50 THEN '10 – 50 km'
                    WHEN diameter_km < 100 THEN '50 – 100 km'
                    ELSE '100+ km'
                END AS bucket,
                CASE
                    WHEN diameter_km < 1 THEN 1
                    WHEN diameter_km < 5 THEN 2
                    WHEN diameter_km < 10 THEN 3
                    WHEN diameter_km < 50 THEN 4
                    WHEN diameter_km < 100 THEN 5
                    ELSE 6
                END AS ord
                FROM celestial_bodies
                WHERE in_sbdb = true AND diameter_km IS NOT NULL AND diameter_km > 0
            )
            GROUP BY bucket, ord
            ORDER BY ord
        """).fetchall()
    ]

    sma_histogram = [
        {"au": round(float(row[0]), 2), "count": int(row[1])}
        for row in con.execute("""
            SELECT
                floor(semi_major_axis_au * 20.0) / 20.0 AS bin_au,
                count(*) AS n
            FROM celestial_bodies
            WHERE in_sbdb = true
              AND category != 'Comet'
              AND semi_major_axis_au >= 0.5
              AND semi_major_axis_au < 5.6
            GROUP BY 1
            ORDER BY 1
        """).fetchall()
    ]

    notable_small_bodies = []
    for row in notable_rows:
        body_id = row[0]
        spkid = int(row[1]) if row[1] is not None else None
        orb_days = row[15]
        notable_small_bodies.append(
            {
                "spkid": spkid,
                "pdes": row[2],
                "name": _opt_str(row[3]) or _opt_str(row[4]) or row[2],
                "full_name": _opt_str(row[4]) or row[2],
                "kind": "c" if row[5] == "Comet" else "a",
                "kind_label": "Comet" if row[5] == "Comet" else "Asteroid",
                "orbit_class": row[6] or "",
                "orbit_class_label": row[7] or SBDB_CLASS_LABELS.get(row[6] or "", row[6] or ""),
                "neo": bool(row[8]),
                "pha": bool(row[9]),
                "semi_major_axis_au": _opt_num(row[10], 3),
                "eccentricity": _opt_num(row[11], 4),
                "inclination_deg": _opt_num(row[12], 2),
                "perihelion_au": _opt_num(row[13], 3),
                "aphelion_au": _opt_num(row[14], 3),
                "period_years": _opt_num(orb_days / 365.25, 2) if orb_days is not None else None,
                "h_mag": _opt_num(row[16], 2),
                "diameter_km": _opt_num(row[17], 2),
                "albedo": _opt_num(row[18], 3),
                "rot_period_h": _opt_num(row[19], 2),
                "spec_smass": _opt_str(row[20]),
                "spec_tholen": _opt_str(row[21]),
                "moid_au": _opt_num(row[22], 4),
                "first_obs": row[23],
                "last_obs": row[24],
                "n_obs_used": int(row[25]) if row[25] is not None else None,
                "is_notable": bool(row[26]),
                "world_slug": world_slug_by_body_id.get(body_id) or (world_slug_by_spkid.get(spkid) if spkid is not None else None),
            }
        )

    small_bodies_summary = {
        "total": int(sb_totals[0]),
        "asteroids": int(sb_totals[1]),
        "numbered_asteroids": int(sb_totals[2]),
        "unnumbered_asteroids": int(sb_totals[3]),
        "comets": int(sb_totals[4]),
        "neos": int(sb_totals[5]),
        "phas": int(sb_totals[6]),
        "with_diameter": int(sb_totals[7]),
        "with_albedo": int(sb_totals[8]),
        "with_rotation": int(sb_totals[9]),
        "with_spectral": int(sb_totals[10]),
        "updated_at": sb_totals[11],
        "total_landers": total_landers,
        "total_deep_space_craft": int(total_deep_space_craft),
        "orbit_classes": orbit_classes,
        "spectral_classes": spectral_classes,
        "diameter_bins": diameter_bins,
        "sma_histogram": sma_histogram,
        "notable": notable_small_bodies,
    }

    return planets, small_bodies_summary


def _norm_title_author_key(title: str, creator: str) -> tuple[str, str]:
    """Canonical (title, creator_last) key for deduplicating Wikidata books against HathiTrust."""
    t = re.sub(r"[:;(\[].*$", "", title or "").lower()
    t = re.sub(r"^(?:the|a|an)\s+", "", t.strip())
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    c_part = (creator or "").split(",")[0].strip()
    last = c_part.split()[-1].lower() if c_part else ""
    last = re.sub(r"[^a-z0-9]+", "", last)
    return t, last


def _table_exists(con, name: str) -> bool:
    try:
        rows = con.execute("SHOW TABLES").fetchall()
        return any(r[0] == name for r in rows)
    except Exception:
        return False


def collect_literary_references(
    con,
    slugify: Callable[[str, set[str], str], str],
    planets: list[dict],
    rockets: list[dict] | None = None,
) -> tuple[list[dict], dict[str, Any]]:
    """Aggregate Sci-Fi books, films, and TV series referencing Solar System bodies
    and launch vehicles from `literary_books` / `literary_body_references` and
    (when present) `wikidata_media_*`, enriching `planets` and `rockets` in place."""

    planet_by_body_id = {p["body_id"]: p for p in planets if p.get("body_id")}
    planet_by_name = {p["name"].lower(): p for p in planets if p.get("name")}
    rocket_by_name = {r["name"]: r for r in (rockets or []) if r.get("name")}
    rocket_by_lower = {r["name"].lower(): r for r in (rockets or []) if r.get("name")}

    book_cols = {row[0] for row in con.execute("DESCRIBE literary_books").fetchall()}
    ref_cols = {row[0] for row in con.execute("DESCRIBE literary_body_references").fetchall()}
    has_first_ed = "first_pub_year" in book_cols and "edition_year" in book_cols
    has_first_src = "first_pub_year_source" in book_cols
    has_work_type = "work_type" in book_cols
    has_matched_alias = "matched_alias" in ref_cols
    first_pub_expr = "first_pub_year" if has_first_ed else "NULL::BIGINT AS first_pub_year"
    edition_yr_expr = "edition_year" if has_first_ed else "pub_year AS edition_year"
    first_src_expr = "first_pub_year_source" if has_first_src else "NULL::VARCHAR AS first_pub_year_source"
    work_type_expr = "coalesce(work_type, 'novel')" if has_work_type else "'novel'::VARCHAR AS work_type"
    matched_alias_expr = "matched_alias" if has_matched_alias else "NULL::VARCHAR AS matched_alias"

    raw_books = con.execute(f"""
        SELECT
            book_id, htid, title, author, author_sort, pub_year, page_count,
            space_page_ratio, referenced_body_count, total_body_mentions,
            book_source, hathitrust_url,
            {first_pub_expr}, {edition_yr_expr}, {first_src_expr}, {work_type_expr}
        FROM literary_books
        ORDER BY
            coalesce(total_body_mentions, 0) DESC,
            referenced_body_count DESC,
            coalesce(pub_year, 9999) ASC,
            title ASC
    """).fetchall()

    raw_refs = con.execute(f"""
        SELECT
            book_id, body_id, body_name, body_category, relationship,
            mention_count, ref_page_count, parent_cue_pages, confidence,
            in_title, ref_source, {matched_alias_expr}
        FROM literary_body_references
        ORDER BY
            CASE WHEN relationship = 'featured' THEN 0 ELSE 1 END,
            coalesce(mention_count, 0) DESC,
            body_name ASC
    """).fetchall()

    refs_by_book: dict[str, list[dict]] = defaultdict(list)
    for row in raw_refs:
        book_id = row[0]
        body_id = row[1]
        p = planet_by_body_id.get(body_id) or planet_by_name.get(str(row[2]).lower())
        refs_by_book[book_id].append(
            {
                "body_id": body_id,
                "slug": p["slug"] if p else None,
                "name": p["name"] if p else row[2],
                "category": p["category"] if p else row[3],
                "relationship": row[4],
                "mention_count": int(row[5]) if row[5] is not None else None,
                "page_count": int(row[6]) if row[6] is not None else None,
                "confidence": _opt_num(row[8], 2),
                "in_title": bool(row[9]),
                "source": row[10],
                "matched_alias": row[11],
            }
        )

    book_slugs: set[str] = set()
    books: list[dict] = []
    book_by_dedup: dict[tuple[str, str], dict] = {}
    book_by_title_only: dict[str, list[dict]] = defaultdict(list)

    for rank, row in enumerate(raw_books, 1):
        book_id = row[0]
        title = row[2]
        author = row[3]
        author_last = (row[4] or author).split(",")[0].strip().split(" ")[-1]
        short_title = title.split(":")[0].split(";")[0].strip()
        slug_seed = f"{short_title} {author_last}" if author_last else short_title
        slug = slugify(slug_seed[:72], book_slugs, "book")

        b_refs = refs_by_book.get(book_id, [])
        featured_bodies = [r for r in b_refs if r["relationship"] == "featured"]
        primary_body = featured_bodies[0] if featured_bodies else (b_refs[0] if b_refs else None)

        book_rec = {
            "rank": rank,
            "slug": slug,
            "book_id": book_id,
            "media_type": "book",
            "htid": row[1],
            "title": title,
            "author": author,
            "creator": author,
            "pub_year": int(row[5]) if row[5] is not None else None,
            "first_pub_year": int(row[12]) if row[12] is not None else None,
            "edition_year": int(row[13]) if row[13] is not None else None,
            "first_pub_year_source": row[14],
            "work_type": row[15] or "novel",
            "page_count": int(row[6]) if row[6] is not None else None,
            "space_page_ratio": _opt_num(row[7], 3),
            "referenced_body_count": len(b_refs),
            "featured_body_count": len(featured_bodies),
            "referenced_rocket_count": 0,
            "total_body_mentions": int(row[9]) if row[9] is not None else None,
            "primary_body_slug": primary_body["slug"] if primary_body else None,
            "primary_body_name": primary_body["name"] if primary_body else None,
            "source": row[10],
            "hathitrust_url": row[11],
            "wikidata_qid": None,
            "wikidata_url": None,
            "wikipedia_url": None,
            "imdb_id": None,
            "description": None,
            "sitelinks": None,
            "bodies": b_refs,
            "rockets": [],
        }
        books.append(book_rec)
        dk = _norm_title_author_key(title, author)
        if dk[0]:
            book_by_dedup[dk] = book_rec
            book_by_title_only[dk[0]].append(book_rec)

    # Layer Wikidata media works (books supplement + films + TV series + rocket links)
    if _table_exists(con, "wikidata_media_works"):
        wd_body_by_qid: dict[str, list[dict]] = defaultdict(list)
        if _table_exists(con, "wikidata_media_body_references"):
            for br in con.execute("""
                SELECT wikidata_qid, body_id, body_name, body_category,
                       body_relationship, body_in_title, body_link_basis, body_ref_source
                FROM wikidata_media_body_references
                ORDER BY CASE WHEN body_relationship = 'featured' THEN 0 ELSE 1 END, body_name ASC
            """).fetchall():
                p = planet_by_body_id.get(br[1]) or planet_by_name.get(str(br[2]).lower())
                wd_body_by_qid[br[0]].append(
                    {
                        "body_id": br[1],
                        "slug": p["slug"] if p else None,
                        "name": p["name"] if p else br[2],
                        "category": p["category"] if p else br[3],
                        "relationship": br[4] or "featured",
                        "mention_count": None,
                        "page_count": None,
                        "confidence": None,
                        "in_title": bool(br[5]),
                        "source": br[7] or "Wikidata",
                        "matched_alias": None,
                    }
                )

        wd_rocket_by_qid: dict[str, list[dict]] = defaultdict(list)
        if _table_exists(con, "wikidata_media_rocket_references"):
            for rr in con.execute("""
                SELECT wikidata_qid, rocket_name, rocket_relationship,
                       depiction_note, rocket_link_basis, rocket_ref_source
                FROM wikidata_media_rocket_references
                ORDER BY rocket_name ASC
            """).fetchall():
                r_obj = rocket_by_name.get(rr[1]) or rocket_by_lower.get(str(rr[1]).lower())
                wd_rocket_by_qid[rr[0]].append(
                    {
                        "name": r_obj["name"] if r_obj else rr[1],
                        "slug": r_obj["slug"] if r_obj else None,
                        "family": r_obj.get("family") if r_obj else None,
                        "relationship": rr[2] or "featured",
                        "depiction_note": rr[3],
                        "link_basis": rr[4],
                        "source": rr[5] or "Wikidata",
                    }
                )

        for wr in con.execute("""
            SELECT wikidata_qid, media_type, title, creator, pub_year, description,
                   wikidata_url, wikipedia_url, imdb_id, open_library_id, sitelinks, work_source
            FROM wikidata_media_works
            ORDER BY sitelinks DESC, coalesce(pub_year, 9999) ASC, title ASC
        """).fetchall():
            qid = wr[0]
            media_type = wr[1] or "book"
            title = wr[2]
            creator = wr[3] or "Unknown"
            pub_year = int(wr[4]) if wr[4] is not None else None
            description = wr[5]
            wikidata_url = wr[6]
            wikipedia_url = wr[7]
            imdb_id = wr[8]
            sitelinks = int(wr[10]) if wr[10] is not None else 0
            source = wr[11] or "Wikidata"
            w_bodies = wd_body_by_qid.get(qid, [])
            w_rockets = wd_rocket_by_qid.get(qid, [])

            # Deduplicate Wikidata books against existing HathiTrust / Modern SF books
            existing_match: dict | None = None
            if media_type == "book":
                dk = _norm_title_author_key(title, creator)
                existing_match = book_by_dedup.get(dk)
                if existing_match is None and dk[0] and len(book_by_title_only.get(dk[0], [])) == 1:
                    cand = book_by_title_only[dk[0]][0]
                    if pub_year is None or cand["pub_year"] is None or abs(cand["pub_year"] - pub_year) <= 5:
                        existing_match = cand

            if existing_match is not None:
                # Enrich existing book with Wikidata metadata + missing bodies + rocket links
                existing_match["wikidata_qid"] = existing_match["wikidata_qid"] or qid
                existing_match["wikidata_url"] = existing_match["wikidata_url"] or wikidata_url
                existing_match["wikipedia_url"] = existing_match["wikipedia_url"] or wikipedia_url
                existing_match["description"] = existing_match["description"] or description
                existing_match["sitelinks"] = max(existing_match.get("sitelinks") or 0, sitelinks)
                seen_bids = {r["body_id"] for r in existing_match["bodies"]}
                for br in w_bodies:
                    if br["body_id"] not in seen_bids:
                        existing_match["bodies"].append(br)
                        seen_bids.add(br["body_id"])
                seen_rnames = {r["name"] for r in existing_match["rockets"]}
                for rr in w_rockets:
                    if rr["name"] not in seen_rnames:
                        existing_match["rockets"].append(rr)
                        seen_rnames.add(rr["name"])
                existing_match["referenced_body_count"] = len(existing_match["bodies"])
                existing_match["featured_body_count"] = sum(
                    1 for r in existing_match["bodies"] if r["relationship"] == "featured"
                )
                existing_match["referenced_rocket_count"] = len(existing_match["rockets"])
                if not existing_match["primary_body_name"] and existing_match["bodies"]:
                    pb = existing_match["bodies"][0]
                    existing_match["primary_body_slug"] = pb["slug"]
                    existing_match["primary_body_name"] = pb["name"]
                continue

            short_title = title.split(":")[0].split(";")[0].strip()
            suffix = f"{media_type}-{pub_year}" if pub_year else media_type
            slug_seed = f"{short_title} {suffix}" if media_type != "book" else f"{short_title} {creator.split(',')[0].split()[-1] if creator != 'Unknown' else 'book'}"
            slug = slugify(slug_seed[:72], book_slugs, media_type)

            featured_bodies = [r for r in w_bodies if r["relationship"] == "featured"]
            primary_body = featured_bodies[0] if featured_bodies else (w_bodies[0] if w_bodies else None)
            work_type = "film" if media_type == "film" else "tv_series" if media_type == "tv" else "novel"

            work_rec = {
                "rank": 0,
                "slug": slug,
                "book_id": f"wd:{qid}",
                "media_type": media_type,
                "htid": None,
                "title": title,
                "author": creator,
                "creator": creator,
                "pub_year": pub_year,
                "first_pub_year": pub_year,
                "edition_year": pub_year,
                "first_pub_year_source": source,
                "work_type": work_type,
                "page_count": None,
                "space_page_ratio": None,
                "referenced_body_count": len(w_bodies),
                "featured_body_count": len(featured_bodies),
                "referenced_rocket_count": len(w_rockets),
                "total_body_mentions": None,
                "primary_body_slug": primary_body["slug"] if primary_body else None,
                "primary_body_name": primary_body["name"] if primary_body else None,
                "source": source,
                "hathitrust_url": None,
                "wikidata_qid": qid,
                "wikidata_url": wikidata_url,
                "wikipedia_url": wikipedia_url,
                "imdb_id": imdb_id,
                "description": description,
                "sitelinks": sitelinks,
                "bodies": w_bodies,
                "rockets": w_rockets,
            }
            books.append(work_rec)
            if media_type == "book":
                dk = _norm_title_author_key(title, creator)
                if dk[0]:
                    book_by_dedup[dk] = work_rec
                    book_by_title_only[dk[0]].append(work_rec)

    # Re-sort & re-rank unified media catalog
    books.sort(
        key=lambda b: (
            -(b.get("total_body_mentions") or 0),
            -(b.get("sitelinks") or 0),
            -(b["referenced_body_count"] + b["referenced_rocket_count"]),
            b["pub_year"] or 9999,
            b["title"].lower(),
        )
    )
    for idx, b in enumerate(books, 1):
        b["rank"] = idx

    # Build reverse indexes: body_id -> works, rocket_name -> works
    works_by_body_id: dict[str, list[dict]] = defaultdict(list)
    works_by_rocket_name: dict[str, list[dict]] = defaultdict(list)

    for b in books:
        for r in b["bodies"]:
            works_by_body_id[r["body_id"]].append(
                {
                    "slug": b["slug"],
                    "title": b["title"],
                    "author": b["author"],
                    "creator": b["creator"],
                    "media_type": b["media_type"],
                    "pub_year": b["pub_year"],
                    "first_pub_year": b["first_pub_year"],
                    "edition_year": b["edition_year"],
                    "work_type": b["work_type"],
                    "relationship": r["relationship"],
                    "mention_count": r["mention_count"],
                    "page_count": r["page_count"],
                    "confidence": r["confidence"],
                    "in_title": r["in_title"],
                    "source": r["source"],
                    "matched_alias": r["matched_alias"],
                    "hathitrust_url": b["hathitrust_url"],
                    "wikidata_qid": b["wikidata_qid"],
                    "wikidata_url": b["wikidata_url"],
                    "wikipedia_url": b["wikipedia_url"],
                    "imdb_id": b["imdb_id"],
                    "sitelinks": b["sitelinks"],
                }
            )
        for rr in b["rockets"]:
            works_by_rocket_name[rr["name"]].append(
                {
                    "slug": b["slug"],
                    "title": b["title"],
                    "creator": b["creator"],
                    "media_type": b["media_type"],
                    "pub_year": b["pub_year"],
                    "relationship": rr["relationship"],
                    "depiction_note": rr.get("depiction_note"),
                    "source": rr["source"],
                    "wikidata_qid": b["wikidata_qid"],
                    "wikidata_url": b["wikidata_url"],
                    "wikipedia_url": b["wikipedia_url"],
                    "imdb_id": b["imdb_id"],
                    "hathitrust_url": b["hathitrust_url"],
                    "sitelinks": b["sitelinks"],
                }
            )

    # Enrich every planet/moon/asteroid/comet in `planets` with its media appearances
    def _media_prominence(item: dict) -> float:
        sl = float(item.get("sitelinks") or 0)
        mc = float(item.get("mention_count") or 0)
        m_score = math.log10(mc + 1.0) * 12.0 if mc > 0 else 0.0
        return max(sl, m_score) + min(sl, m_score) * 0.25

    for p in planets:
        bid = p.get("body_id")
        blist = works_by_body_id.get(bid, []) if bid else []
        blist.sort(
            key=lambda x: (
                -(x["pub_year"] if x["pub_year"] is not None else -1),
                -_media_prominence(x),
                x["title"].lower(),
            )
        )
        years = [x["pub_year"] for x in blist if x["pub_year"] is not None]
        n_books = sum(1 for x in blist if x["media_type"] == "book")
        n_films = sum(1 for x in blist if x["media_type"] == "film")
        n_tv = sum(1 for x in blist if x["media_type"] == "tv")
        p["book_count"] = n_books
        p["media_count"] = len(blist)
        p["literary_references"] = (
            {
                "book_count": n_books,
                "film_count": n_films,
                "tv_count": n_tv,
                "media_count": len(blist),
                "featured_count": sum(1 for x in blist if x["relationship"] == "featured"),
                "total_mentions": sum(x["mention_count"] or 0 for x in blist),
                "earliest_year": min(years) if years else None,
                "books": blist,
            }
            if blist
            else None
        )

    # Enrich every rocket in `rockets` with its media appearances
    for rk in rockets or []:
        rlist = works_by_rocket_name.get(rk["name"], [])
        rlist.sort(
            key=lambda x: (
                -(x["pub_year"] if x["pub_year"] is not None else -1),
                -(x.get("sitelinks") or 0),
                x["title"].lower(),
            )
        )
        rk["media_count"] = len(rlist)
        rk["media_references"] = (
            {
                "media_count": len(rlist),
                "book_count": sum(1 for x in rlist if x["media_type"] == "book"),
                "film_count": sum(1 for x in rlist if x["media_type"] == "film"),
                "tv_count": sum(1 for x in rlist if x["media_type"] == "tv"),
                "items": rlist,
            }
            if rlist
            else None
        )

    all_years = [b["pub_year"] for b in books if b["pub_year"] is not None]
    body_counts = defaultdict(lambda: {"slug": None, "name": "", "category": "", "books": 0, "featured": 0, "mentions": 0})
    rocket_counts = defaultdict(lambda: {"slug": None, "name": "", "family": None, "works": 0, "books": 0, "films": 0, "tv": 0})
    for b in books:
        for r in b["bodies"]:
            if not r["slug"]:
                continue
            bc = body_counts[r["slug"]]
            bc["slug"] = r["slug"]
            bc["name"] = r["name"]
            bc["category"] = r["category"]
            bc["books"] += 1
            if r["relationship"] == "featured":
                bc["featured"] += 1
            bc["mentions"] += r["mention_count"] or 0
        for rr in b["rockets"]:
            if not rr["slug"]:
                continue
            rc = rocket_counts[rr["slug"]]
            rc["slug"] = rr["slug"]
            rc["name"] = rr["name"]
            rc["family"] = rr.get("family")
            rc["works"] += 1
            if b["media_type"] == "book":
                rc["books"] += 1
            elif b["media_type"] == "film":
                rc["films"] += 1
            elif b["media_type"] == "tv":
                rc["tv"] += 1

    sf_baseline_by_decade: list[dict[str, Any]] = []
    baseline_path = Path(__file__).resolve().parents[1] / "raw" / "literary_sf_baseline.json"
    if baseline_path.is_file():
        try:
            baseline_data = json.loads(baseline_path.read_text(encoding="utf-8"))
            dec_map: dict[str, dict[str, int]] = defaultdict(
                lambda: {"post45_speculative": 0, "ol_matched": 0, "sf_classified": 0, "solar_system_books": 0}
            )
            for yrow in baseline_data.get("years") or []:
                yr = yrow.get("year")
                if not isinstance(yr, int):
                    continue
                dk = f"{(yr // 10) * 10}s" if yr >= 1900 else "1800s"
                dec_map[dk]["post45_speculative"] += int(yrow.get("post45_speculative") or 0)
                dec_map[dk]["ol_matched"] += int(yrow.get("ol_matched") or 0)
                dec_map[dk]["sf_classified"] += int(yrow.get("sf_classified") or 0)
            for b in books:
                if b["media_type"] != "book":
                    continue
                yr = b.get("pub_year")
                if isinstance(yr, int) and yr >= 1800:
                    dk = f"{(yr // 10) * 10}s" if yr >= 1900 else "1800s"
                    dec_map[dk]["solar_system_books"] += 1
            for dk in sorted(dec_map.keys()):
                rec = dec_map[dk]
                sf_n = rec["sf_classified"]
                sf_baseline_by_decade.append(
                    {
                        "decade": dk,
                        "post45_speculative": rec["post45_speculative"],
                        "ol_matched": rec["ol_matched"],
                        "sf_classified": sf_n,
                        "solar_system_books": rec["solar_system_books"],
                        "solar_pct_of_sf": round(100.0 * rec["solar_system_books"] / sf_n, 2) if sf_n else None,
                    }
                )
        except Exception:
            sf_baseline_by_decade = []

    top_bodies = sorted(body_counts.values(), key=lambda x: (-x["books"], -x["mentions"], x["name"]))
    top_rockets = sorted(rocket_counts.values(), key=lambda x: (-x["works"], x["name"]))
    n_books_total = sum(1 for b in books if b["media_type"] == "book")
    n_films_total = sum(1 for b in books if b["media_type"] == "film")
    n_tv_total = sum(1 for b in books if b["media_type"] == "tv")
    book_stats = {
        "total_media": len(books),
        "total_books": n_books_total,
        "total_films": n_films_total,
        "total_tv": n_tv_total,
        "hathitrust_books": sum(1 for b in books if b["source"] == "HathiTrust EF v2.5"),
        "supplement_books": sum(1 for b in books if b["media_type"] == "book" and b["source"] != "HathiTrust EF v2.5"),
        "wikidata_works": sum(1 for b in books if b.get("wikidata_qid") is not None),
        "total_references": sum(len(b["bodies"]) for b in books),
        "total_rocket_references": sum(len(b["rockets"]) for b in books),
        "total_mentions": sum(b["total_body_mentions"] or 0 for b in books),
        "distinct_bodies": len(body_counts),
        "distinct_rockets": len(rocket_counts),
        "earliest_year": min(all_years) if all_years else None,
        "latest_year": max(all_years) if all_years else None,
        "top_bodies": top_bodies,
        "top_rockets": top_rockets,
        "sf_baseline_by_decade": sf_baseline_by_decade,
    }
    return books, book_stats
