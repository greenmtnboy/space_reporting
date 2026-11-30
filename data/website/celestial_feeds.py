"""Solar system (GCAT Worlds + Landers + Deep Space) and NASA JPL SBDB website aggregates."""

from __future__ import annotations

import math
from collections import defaultdict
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
    "134340",  # Pluto (if present in SBDB)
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


def collect_planets_and_small_bodies(
    con,
    slugify: Callable[[str, set[str], str], str],
    org_meta: dict[str, dict],
    org_slug_by_code: dict[str, str],
    earth_object_stats: dict[str, Any],
) -> tuple[list[dict], dict[str, Any]]:
    """Aggregate GCAT Worlds + Landercat + Deepcat and NASA JPL SBDB."""

    # ------------------------------------------------------------------
    # 1. Load landers grouped by target world name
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
        wname = _opt_str(row[5])
        if not wname:
            continue
        owner_code = _opt_str(row[3])
        ltype = _opt_str(row[8]) or "L"
        landers_by_world[wname].append(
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
    # 2. Load deep-space spacecraft grouped by Primary / Dest world name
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
            deep_by_world[dest].append(entry)
        elif prim and prim != "Earth":
            deep_by_world[prim].append(entry)

    # ------------------------------------------------------------------
    # 3. Load SBDB crosswalk matches for worlds with a JPL SPK-ID
    # ------------------------------------------------------------------
    sbdb_by_spkid: dict[int, dict] = {}
    for row in con.execute("""
        SELECT
            s.spkid, s.pdes, s.orbit_class, s.diameter_km, s.albedo,
            s.rot_period_h, s.spec_smass, s.spec_tholen, s.h_mag,
            s.semi_major_axis_au, s.eccentricity, s.inclination_deg,
            s.n_obs_used, s.first_obs, s.last_obs
        FROM small_bodies s
        JOIN (SELECT DISTINCT jpl_spk_id FROM worlds WHERE jpl_spk_id IS NOT NULL) w
          ON s.spkid = w.jpl_spk_id
    """).fetchall():
        sbdb_by_spkid[int(row[0])] = {
            "spkid": int(row[0]),
            "pdes": row[1],
            "orbit_class": row[2],
            "orbit_class_label": SBDB_CLASS_LABELS.get(row[2] or "", row[2] or ""),
            "diameter_km": _opt_num(row[3], 2),
            "albedo": _opt_num(row[4], 3),
            "rot_period_h": _opt_num(row[5], 2),
            "spec_smass": _opt_str(row[6]),
            "spec_tholen": _opt_str(row[7]),
            "h_mag": _opt_num(row[8], 2),
            "semi_major_axis_au": _opt_num(row[9], 4),
            "eccentricity": _opt_num(row[10], 4),
            "inclination_deg": _opt_num(row[11], 2),
            "n_obs_used": int(row[12]) if row[12] is not None else None,
            "first_obs": row[13],
            "last_obs": row[14],
        }

    # ------------------------------------------------------------------
    # 4. Build Planets & Worlds catalogue (Sun, Planets, Moons, Dwarf Planets, Visited Small Bodies)
    # ------------------------------------------------------------------
    raw_worlds = con.execute("""
        SELECT
            id_name, name, alt_name, id_type, world_type, primary_body,
            radius_km, polar_radius_km, mass_kg, semi_major_axis_km,
            periapsis_km, eccentricity, inclination_deg, rot_period_days,
            orb_period_days, ephemeris, jpl_spk_id
        FROM worlds
    """).fetchall()

    # Keep: Sun (*), Planets (P), Major Worlds / Dwarf Planets / Large Moons (W),
    # Moons (M), plus any world visited by a lander or deep-space craft.
    selected_worlds = []
    for row in raw_worlds:
        name = _opt_str(row[1]) or row[0]
        wtype = _opt_str(row[4]) or "-"
        has_missions = name in landers_by_world or name in deep_by_world
        if wtype in ("*", "P", "W", "M") or has_missions:
            selected_worlds.append(row)

    # Sort cleanly: Sun -> 8 Planets in heliocentric order -> Dwarf planets -> Major Moons -> Visited bodies
    planet_idx = {name: i for i, name in enumerate(PLANET_ORDER)}

    def world_sort_key(row):
        name = _opt_str(row[1]) or row[0]
        wtype = _opt_str(row[4]) or "-"
        prim = _opt_str(row[5])
        if name in planet_idx:
            return (0, planet_idx[name], -(row[6] or 0), name)
        if wtype == "P":
            return (1, 0, -(row[6] or 0), name)
        if wtype == "W" and prim in (None, "Sol", "EMB"):
            return (2, 0, -(row[6] or 0), name)
        if wtype in ("W", "M") and prim not in (None, "Sol"):
            return (3, planet_idx.get(prim, 99), -(row[6] or 0), name)
        return (4, 0, -len(landers_by_world.get(name, [])), -(row[6] or 0), name)

    selected_worlds.sort(key=world_sort_key)

    world_slugs: set[str] = set()
    world_slug_by_name: dict[str, str] = {}
    for row in selected_worlds:
        name = _opt_str(row[1]) or row[0]
        world_slug_by_name[name] = slugify(name, world_slugs, "world")

    # Group moons by parent planet/world
    moons_by_parent: dict[str, list[dict]] = defaultdict(list)
    for row in selected_worlds:
        name = _opt_str(row[1]) or row[0]
        prim = _opt_str(row[5])
        wtype = _opt_str(row[4]) or "-"
        if prim and prim not in ("Sol", "EMB") and wtype in ("W", "M", "AS"):
            moons_by_parent[prim].append(
                {
                    "name": name,
                    "slug": world_slug_by_name.get(name),
                    "radius_km": _opt_num(row[6], 1),
                    "orb_period_days": _opt_num(row[14], 2),
                    "semi_major_axis_km": _opt_num(row[9], 0) if (row[9] and row[9] > 0) else None,
                    "lander_count": len(landers_by_world.get(name, [])),
                }
            )
    for prim_list in moons_by_parent.values():
        prim_list.sort(key=lambda m: -(m["radius_km"] or 0))

    planets: list[dict] = []
    for rank, row in enumerate(selected_worlds, 1):
        id_name = row[0]
        name = _opt_str(row[1]) or id_name
        wtype = _opt_str(row[4]) or "-"
        prim = _opt_str(row[5])
        if prim == "EMB":
            prim = "Sol"
        is_moon = bool(prim and prim != "Sol" and wtype in ("W", "M", "AS"))
        category = (
            "Star"
            if wtype == "*"
            else "Planet"
            if wtype == "P"
            else "Moon"
            if is_moon
            else "Dwarf Planet / Major World"
            if wtype == "W"
            else WORLD_TYPE_LABELS.get(wtype, "Small Body")
        )

        sma_km = float(row[9]) if (row[9] is not None and float(row[9]) > 0) else None
        peri_km = float(row[10]) if (row[10] is not None and float(row[10]) > 0) else None
        orb_days = float(row[14]) if (row[14] is not None and float(row[14]) > 0) else None
        spkid = int(row[16]) if row[16] is not None else None
        sbdb_match = sbdb_by_spkid.get(spkid) if spkid is not None else None

        # Derive heliocentric semi-major axis in AU when GCAT leaves SemiMajorAxis=0
        sma_au: float | None = None
        if not is_moon and wtype != "*":
            if sbdb_match and sbdb_match.get("semi_major_axis_au"):
                sma_au = sbdb_match["semi_major_axis_au"]
            elif sma_km:
                sma_au = round(sma_km / AU_KM, 4)
            elif orb_days:
                sma_au = round((orb_days / 365.25) ** (2.0 / 3.0), 4)
                sma_km = round(sma_au * AU_KM, 0)
            elif peri_km:
                sma_au = round(peri_km / AU_KM, 4)
        elif name == "Luna" and sma_km is None:
            sma_km = 384_400.0

        landers = landers_by_world.get(name, [])
        deep_craft = deep_by_world.get(name, [])[:40]
        moons = moons_by_parent.get(name, [])

        # Earth carries the full GCAT satcat summary
        orbiting_summary = None
        if name == "Earth":
            orbiting_summary = {
                "total_catalogued": earth_object_stats["total_objects"],
                "in_orbit": earth_object_stats["objects_in_orbit"],
                "active_payloads": earth_object_stats["active_payloads"],
            }

        planets.append(
            {
                "rank": rank,
                "slug": world_slug_by_name[name],
                "id_name": id_name,
                "name": name,
                "alt_name": _opt_str(row[2]),
                "world_type": wtype,
                "category": category,
                "primary_body": prim if prim and prim != "Sol" else ("Sun" if wtype != "*" else None),
                "primary_slug": world_slug_by_name.get(prim) if prim and prim != "Sol" else (world_slug_by_name.get("Sun") if wtype != "*" else None),
                "radius_km": _opt_num(row[6], 2),
                "polar_radius_km": _opt_num(row[7], 2),
                "mass_kg": float(row[8]) if row[8] is not None else None,
                "semi_major_axis_km": _opt_num(sma_km, 1),
                "semi_major_axis_au": sma_au,
                "periapsis_km": _opt_num(peri_km, 1),
                "eccentricity": _opt_num(row[11], 4),
                "inclination_deg": _opt_num(row[12], 2),
                "rot_period_days": _opt_num(row[13], 4),
                "orb_period_days": _opt_num(orb_days, 2),
                "ephemeris": _opt_str(row[15]),
                "jpl_spk_id": spkid,
                "moon_count": len(moons),
                "moons": moons,
                "lander_count": len(landers),
                "landers": landers,
                "deep_space_count": len(deep_by_world.get(name, [])),
                "deep_space_craft": deep_craft,
                "orbiting_summary": orbiting_summary,
                "sbdb": sbdb_match,
            }
        )

    # ------------------------------------------------------------------
    # 5. Aggregate NASA JPL Small-Body Database (1.594M objects)
    # ------------------------------------------------------------------
    sb_totals = con.execute("""
        SELECT
            count(*) AS total,
            count(*) FILTER (WHERE kind = 'a') AS asteroids,
            count(*) FILTER (WHERE kind = 'a' AND is_numbered) AS numbered_asteroids,
            count(*) FILTER (WHERE kind = 'a' AND NOT is_numbered) AS unnumbered_asteroids,
            count(*) FILTER (WHERE kind = 'c') AS comets,
            count(*) FILTER (WHERE neo) AS neos,
            count(*) FILTER (WHERE pha) AS phas,
            count(*) FILTER (WHERE diameter_km IS NOT NULL) AS with_diameter,
            count(*) FILTER (WHERE albedo IS NOT NULL) AS with_albedo,
            count(*) FILTER (WHERE rot_period_h IS NOT NULL) AS with_rot,
            count(*) FILTER (WHERE spec_smass IS NOT NULL OR spec_tholen IS NOT NULL) AS with_spectral,
            max(sbdb_updated_through)::VARCHAR AS updated_at
        FROM small_bodies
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
                count(*) FILTER (WHERE neo) AS neos,
                count(*) FILTER (WHERE pha) AS phas,
                count(*) FILTER (WHERE diameter_km IS NOT NULL) AS with_diam
            FROM small_bodies
            WHERE orbit_class IS NOT NULL
            GROUP BY 1
            ORDER BY 2 DESC
        """).fetchall()
    ]

    spectral_classes = [
        {"taxonomy": row[0], "count": int(row[1])}
        for row in con.execute("""
            SELECT coalesce(spec_smass, spec_tholen) AS tax, count(*) AS n
            FROM small_bodies
            WHERE spec_smass IS NOT NULL OR spec_tholen IS NOT NULL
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
                FROM small_bodies
                WHERE diameter_km IS NOT NULL AND diameter_km > 0
            )
            GROUP BY bucket, ord
            ORDER BY ord
        """).fetchall()
    ]

    # Semi-major axis distribution (0.5 to 5.6 AU in 0.05 AU bins -> Kirkwood gaps + Jupiter Trojans!)
    sma_histogram = [
        {"au": round(float(row[0]), 2), "count": int(row[1])}
        for row in con.execute("""
            SELECT
                floor(semi_major_axis_au * 20.0) / 20.0 AS bin_au,
                count(*) AS n
            FROM small_bodies
            WHERE kind = 'a'
              AND semi_major_axis_au >= 0.5
              AND semi_major_axis_au < 5.6
            GROUP BY 1
            ORDER BY 1
        """).fetchall()
    ]

    # Curated 200 notable small bodies: landmarks + largest asteroids/TNOs + prominent PHAs + famous comets
    notable_sql = ", ".join(f"'{p}'" for p in NOTABLE_SBDB_PDES)
    notable_rows = con.execute(f"""
        WITH ranked AS (
            SELECT
                spkid, pdes, name, full_name, kind, orbit_class, neo, pha,
                semi_major_axis_au, eccentricity, inclination_deg, perihelion_au,
                aphelion_au, period_years, h_mag, diameter_km, albedo, rot_period_h,
                spec_smass, spec_tholen, moid_au, first_obs, last_obs, n_obs_used,
                CASE WHEN pdes IN ({notable_sql}) THEN 1 ELSE 0 END AS is_notable
            FROM small_bodies
            WHERE pdes IN ({notable_sql})
               OR (diameter_km IS NOT NULL AND diameter_km >= 110)
               OR (pha = true AND diameter_km IS NOT NULL AND diameter_km >= 2.2)
               OR (kind = 'c' AND (diameter_km IS NOT NULL OR pdes IN ('1P','2P','9P','67P','81P','103P')))
        )
        SELECT *
        FROM ranked
        ORDER BY
            is_notable DESC,
            CASE WHEN kind = 'c' THEN 1 ELSE 0 END DESC,
            coalesce(diameter_km, 0) DESC,
            coalesce(h_mag, 99) ASC
        LIMIT 200
    """).fetchall()

    notable_small_bodies = []
    for row in notable_rows:
        spkid = int(row[0]) if row[0] is not None else None
        world_slug = None
        for p in planets:
            if spkid is not None and p["jpl_spk_id"] == spkid:
                world_slug = p["slug"]
                break
        notable_small_bodies.append(
            {
                "spkid": spkid,
                "pdes": row[1],
                "name": _opt_str(row[2]) or _opt_str(row[3]) or row[1],
                "full_name": _opt_str(row[3]) or row[1],
                "kind": row[4],
                "kind_label": "Comet" if row[4] == "c" else "Asteroid",
                "orbit_class": row[5],
                "orbit_class_label": SBDB_CLASS_LABELS.get(row[5] or "", row[5] or ""),
                "neo": bool(row[6]),
                "pha": bool(row[7]),
                "semi_major_axis_au": _opt_num(row[8], 3),
                "eccentricity": _opt_num(row[9], 4),
                "inclination_deg": _opt_num(row[10], 2),
                "perihelion_au": _opt_num(row[11], 3),
                "aphelion_au": _opt_num(row[12], 3),
                "period_years": _opt_num(row[13], 2),
                "h_mag": _opt_num(row[14], 2),
                "diameter_km": _opt_num(row[15], 2),
                "albedo": _opt_num(row[16], 3),
                "rot_period_h": _opt_num(row[17], 2),
                "spec_smass": _opt_str(row[18]),
                "spec_tholen": _opt_str(row[19]),
                "moid_au": _opt_num(row[20], 4),
                "first_obs": row[21],
                "last_obs": row[22],
                "n_obs_used": int(row[23]) if row[23] is not None else None,
                "is_notable": bool(row[24]),
                "world_slug": world_slug,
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
