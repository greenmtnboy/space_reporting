#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Ingest NASA JPL Small-Body Database (SBDB) — asteroids, TNOs, dwarf planets, and comets.

Data licensing: Public domain (NASA/JPL Solar System Dynamics, https://ssd.jpl.nasa.gov).
JPL prohibits embedding its live API directly in public websites; periodic batch
ingestion into our own Parquet tables is the sanctioned architecture.

Strategy (hybrid bulk + SBDB Query API enrichment):
1. Download JPL's daily bulk orbital catalogs (~1.59M asteroids):
   - https://ssd.jpl.nasa.gov/dat/ELEMENTS.NUMBR.gz (numbered asteroids)
   - https://ssd.jpl.nasa.gov/dat/ELEMENTS.UNNUM.gz (unnumbered asteroids)
2. Supplement from the JPL SBDB Query API (https://ssd-api.jpl.nasa.gov/sbdb_query.api):
   - All comets (`sb-kind=c`, ~4,100 objects) with full orbital, physical, and class metadata.
   - All asteroids with physical/spectral properties or NEO/PHA flags (~195k objects),
     joined onto the bulk catalog by primary designation (`pdes`) to attach diameter,
     albedo, rotation period, Tholen/SMASS spectral class, MOID, observation history,
     authoritative JPL orbit class, and SPK-ID.
3. For un-enriched bulk asteroids, compute `q = a*(1-e)`, `ad = a*(1+e)`, `per_y = a^1.5`,
   deterministic NAIF SPK-ID (`20000000 + num` for numbered bodies), and standard JPL
   orbital population classification (`IEO`, `ATE`, `APO`, `AMO`, `MCA`, `IMB`, `MBA`,
   `OMB`, `TJN`, `CEN`, `TNO`, `AST`).

Streamed out as an Arrow IPC table for Trilogy / DuckDB materialization to Parquet.
"""

from __future__ import annotations

import gzip
import io
import json
import math
import sys
from typing import Any, Optional

import pyarrow as pa
import requests

from ingest_core import emit

NUMBR_URL = "https://ssd.jpl.nasa.gov/dat/ELEMENTS.NUMBR.gz"
UNNUM_URL = "https://ssd.jpl.nasa.gov/dat/ELEMENTS.UNNUM.gz"
SBDB_API_URL = "https://ssd-api.jpl.nasa.gov/sbdb_query.api"
HEADERS = {"User-Agent": "space_reporting/1.0 (compendium.space)"}

SBDB_FIELDS = (
    "spkid,pdes,full_name,name,neo,pha,H,diameter,albedo,rot_per,"
    "spec_B,spec_T,class,a,e,i,om,w,ma,q,ad,per_y,moid,epoch,"
    "first_obs,last_obs,n_obs_used,condition_code"
)

# Filter for asteroids carrying physical, spectral, or Earth-proximity data in SBDB.
ENRICHED_ASTEROID_CDATA = json.dumps(
    {
        "OR": [
            "diameter|DF",
            "albedo|DF",
            "rot_per|DF",
            "spec_B|DF",
            "spec_T|DF",
            "neo|EQ|Y",
            "pha|EQ|Y",
        ]
    },
    separators=(",", ":"),
)


def _opt_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _opt_int(val: Any) -> Optional[int]:
    if val is None or val == "":
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _opt_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _opt_bool_yn(val: Any) -> Optional[bool]:
    if val is None or val == "":
        return None
    s = str(val).strip().upper()
    if s == "Y":
        return True
    if s == "N":
        return False
    return None


def classify_asteroid_orbit(a: Optional[float], e: Optional[float], q: Optional[float], ad: Optional[float]) -> str:
    """Derive JPL SBDB standard orbital population class from Keplerian elements (AU)."""
    if a is None or e is None or q is None or ad is None:
        return "AST"
    if e >= 1.0 or a <= 0.0:
        return "HYA"
    # Near-Earth asteroids (q <= 1.3 AU)
    if a < 1.0 and ad < 0.983:
        return "IEO"  # Atira / Interior Earth Object
    if a < 1.0 and ad > 0.983:
        return "ATE"  # Aten
    if a >= 1.0 and q < 1.017:
        return "APO"  # Apollo
    if 1.017 <= q <= 1.3:
        return "AMO"  # Amor
    # Mars-crossing (1.3 < q < 1.666 and a < 3.2)
    if 1.3 < q < 1.666 and a < 3.2:
        return "MCA"
    # Inner, Main, and Outer Main Belt
    if a < 2.0 and q > 1.666:
        return "IMB"
    if 2.0 <= a <= 3.2 and q > 1.666:
        return "MBA"
    if 3.2 < a < 4.6:
        return "OMB"
    # Jupiter Trojans (4.6 <= a <= 5.5 and e < 0.3)
    if 4.6 <= a <= 5.5 and e < 0.3:
        return "TJN"
    # Centaurs (5.5 < a < 30.1) and Trans-Neptunian Objects (a >= 30.1)
    if 5.5 < a < 30.1:
        return "CEN"
    if a >= 30.1:
        return "TNO"
    return "AST"


def _download_gzip_lines(url: str) -> list[str]:
    resp = requests.get(url, headers=HEADERS, timeout=180)
    resp.raise_for_status()
    with gzip.GzipFile(fileobj=io.BytesIO(resp.content)) as gz:
        return gz.read().decode("ascii", errors="replace").splitlines()


def parse_numbered_lines(lines: list[str]) -> list[dict[str, Any]]:
    """Parse JPL ELEMENTS.NUMBR fixed-width lines.

    Format:
      cols  0..6   Num (int)
      cols  7..24  Name (17 chars; e.g. 'Ceres' or '2000 AA1')
      cols 25..30  Epoch (MJD)
      rest         a, e, i, w, Node, M, H, G, Ref...
    """
    records: list[dict[str, Any]] = []
    for line in lines[2:]:
        if len(line) < 90:
            continue
        num_str = line[:6].strip()
        if not num_str.isdigit():
            continue
        num = int(num_str)
        name_raw = line[7:25].strip()
        tail = line[25:].split()
        if len(tail) < 9:
            continue
        epoch_mjd = _opt_float(tail[0])
        a = _opt_float(tail[1])
        e = _opt_float(tail[2])
        inc = _opt_float(tail[3])
        w = _opt_float(tail[4])
        om = _opt_float(tail[5])
        ma = _opt_float(tail[6])
        h_mag = _opt_float(tail[7])
        g_slope = _opt_float(tail[8])
        orbit_ref = " ".join(tail[9:]).strip() or None

        # JPL uses H=99.00 as a placeholder for missing magnitude
        if h_mag is not None and h_mag >= 99.0:
            h_mag = None
        epoch_jd = round(epoch_mjd + 2400000.5, 1) if epoch_mjd is not None else None
        q = a * (1.0 - e) if (a is not None and e is not None) else None
        ad = a * (1.0 + e) if (a is not None and e is not None and e < 1.0) else None
        per_y = (a ** 1.5) if (a is not None and a > 0 and (e is None or e < 1.0)) else None

        records.append(
            {
                "spkid": 20_000_000 + num,
                "pdes": num_str,
                "name": name_raw or None,
                "full_name": f"{num} {name_raw}" if name_raw else num_str,
                "kind": "a",
                "is_numbered": True,
                "orbit_class": classify_asteroid_orbit(a, e, q, ad),
                "neo": (q is not None and q <= 1.3),
                "pha": False,
                "a": a,
                "e": e,
                "i": inc,
                "om": om,
                "w": w,
                "ma": ma,
                "q": q,
                "ad": ad,
                "per_y": per_y,
                "epoch_jd": epoch_jd,
                "h_mag": h_mag,
                "g_slope": g_slope,
                "diameter_km": None,
                "albedo": None,
                "rot_per_h": None,
                "spec_smass": None,
                "spec_tholen": None,
                "moid_au": None,
                "first_obs": None,
                "last_obs": None,
                "n_obs_used": None,
                "condition_code": None,
                "orbit_ref": orbit_ref,
            }
        )
    return records


def parse_unnumbered_lines(lines: list[str]) -> list[dict[str, Any]]:
    """Parse JPL ELEMENTS.UNNUM fixed-width lines."""
    records: list[dict[str, Any]] = []
    for line in lines[2:]:
        if len(line) < 80:
            continue
        pdes = line[:14].strip()
        if not pdes:
            continue
        tail = line[14:].split()
        if len(tail) < 9:
            continue
        epoch_mjd = _opt_float(tail[0])
        a = _opt_float(tail[1])
        e = _opt_float(tail[2])
        inc = _opt_float(tail[3])
        w = _opt_float(tail[4])
        om = _opt_float(tail[5])
        ma = _opt_float(tail[6])
        h_mag = _opt_float(tail[7])
        g_slope = _opt_float(tail[8])
        orbit_ref = " ".join(tail[9:]).strip() or None

        if h_mag is not None and h_mag >= 99.0:
            h_mag = None
        epoch_jd = round(epoch_mjd + 2400000.5, 1) if epoch_mjd is not None else None
        q = a * (1.0 - e) if (a is not None and e is not None) else None
        ad = a * (1.0 + e) if (a is not None and e is not None and e < 1.0) else None
        per_y = (a ** 1.5) if (a is not None and a > 0 and (e is None or e < 1.0)) else None

        records.append(
            {
                "spkid": None,
                "pdes": pdes,
                "name": None,
                "full_name": pdes,
                "kind": "a",
                "is_numbered": False,
                "orbit_class": classify_asteroid_orbit(a, e, q, ad),
                "neo": (q is not None and q <= 1.3),
                "pha": False,
                "a": a,
                "e": e,
                "i": inc,
                "om": om,
                "w": w,
                "ma": ma,
                "q": q,
                "ad": ad,
                "per_y": per_y,
                "epoch_jd": epoch_jd,
                "h_mag": h_mag,
                "g_slope": g_slope,
                "diameter_km": None,
                "albedo": None,
                "rot_per_h": None,
                "spec_smass": None,
                "spec_tholen": None,
                "moid_au": None,
                "first_obs": None,
                "last_obs": None,
                "n_obs_used": None,
                "condition_code": None,
                "orbit_ref": orbit_ref,
            }
        )
    return records


def fetch_sbdb_api(params: dict[str, str]) -> tuple[list[str], list[list[Any]]]:
    resp = requests.get(SBDB_API_URL, params=params, headers=HEADERS, timeout=300)
    resp.raise_for_status()
    payload = resp.json()
    return payload["fields"], payload["data"]


def apply_asteroid_enrichment(
    records: list[dict[str, Any]],
    fields: list[str],
    rows: list[list[Any]],
) -> None:
    """Overlay physical, spectral, NEO/PHA, and authoritative class metadata by `pdes`."""
    idx = {f: i for i, f in enumerate(fields)}
    by_pdes: dict[str, list[Any]] = {}
    for row in rows:
        pdes = _opt_str(row[idx["pdes"]])
        if pdes:
            by_pdes[pdes] = row

    for rec in records:
        row = by_pdes.get(rec["pdes"])
        if row is None:
            continue
        spkid = _opt_int(row[idx["spkid"]])
        if spkid is not None:
            rec["spkid"] = spkid
        full_name = _opt_str(row[idx["full_name"]])
        if full_name:
            rec["full_name"] = full_name
        name = _opt_str(row[idx["name"]])
        if name:
            rec["name"] = name
        neo = _opt_bool_yn(row[idx["neo"]])
        if neo is not None:
            rec["neo"] = neo
        pha = _opt_bool_yn(row[idx["pha"]])
        if pha is not None:
            rec["pha"] = pha
        cls = _opt_str(row[idx["class"]])
        if cls:
            rec["orbit_class"] = cls
        h_val = _opt_float(row[idx["H"]])
        if h_val is not None:
            rec["h_mag"] = h_val
        rec["diameter_km"] = _opt_float(row[idx["diameter"]])
        rec["albedo"] = _opt_float(row[idx["albedo"]])
        rec["rot_per_h"] = _opt_float(row[idx["rot_per"]])
        rec["spec_smass"] = _opt_str(row[idx["spec_B"]])
        rec["spec_tholen"] = _opt_str(row[idx["spec_T"]])
        rec["moid_au"] = _opt_float(row[idx["moid"]])
        rec["first_obs"] = _opt_str(row[idx["first_obs"]])
        rec["last_obs"] = _opt_str(row[idx["last_obs"]])
        rec["n_obs_used"] = _opt_int(row[idx["n_obs_used"]])
        rec["condition_code"] = _opt_str(row[idx["condition_code"]])


def parse_comet_api_rows(fields: list[str], rows: list[list[Any]]) -> list[dict[str, Any]]:
    idx = {f: i for i, f in enumerate(fields)}
    out: list[dict[str, Any]] = []
    for row in rows:
        pdes = _opt_str(row[idx["pdes"]])
        if not pdes:
            continue
        full_name = _opt_str(row[idx["full_name"]]) or pdes
        out.append(
            {
                "spkid": _opt_int(row[idx["spkid"]]),
                "pdes": pdes,
                "name": _opt_str(row[idx["name"]]),
                "full_name": full_name,
                "kind": "c",
                "is_numbered": pdes[0].isdigit() and any(ch in pdes for ch in ("P", "D", "I")),
                "orbit_class": _opt_str(row[idx["class"]]) or "COM",
                "neo": bool(_opt_bool_yn(row[idx["neo"]])),
                "pha": bool(_opt_bool_yn(row[idx["pha"]])),
                "a": _opt_float(row[idx["a"]]),
                "e": _opt_float(row[idx["e"]]),
                "i": _opt_float(row[idx["i"]]),
                "om": _opt_float(row[idx["om"]]),
                "w": _opt_float(row[idx["w"]]),
                "ma": _opt_float(row[idx["ma"]]),
                "q": _opt_float(row[idx["q"]]),
                "ad": _opt_float(row[idx["ad"]]),
                "per_y": _opt_float(row[idx["per_y"]]),
                "epoch_jd": _opt_float(row[idx["epoch"]]),
                "h_mag": _opt_float(row[idx["H"]]),
                "g_slope": None,
                "diameter_km": _opt_float(row[idx["diameter"]]),
                "albedo": _opt_float(row[idx["albedo"]]),
                "rot_per_h": _opt_float(row[idx["rot_per"]]),
                "spec_smass": _opt_str(row[idx["spec_B"]]),
                "spec_tholen": _opt_str(row[idx["spec_T"]]),
                "moid_au": _opt_float(row[idx["moid"]]),
                "first_obs": _opt_str(row[idx["first_obs"]]),
                "last_obs": _opt_str(row[idx["last_obs"]]),
                "n_obs_used": _opt_int(row[idx["n_obs_used"]]),
                "condition_code": _opt_str(row[idx["condition_code"]]),
                "orbit_ref": None,
            }
        )
    return out


SBDB_SCHEMA = pa.schema(
    [
        ("spkid", pa.int64()),
        ("pdes", pa.string()),
        ("name", pa.string()),
        ("full_name", pa.string()),
        ("kind", pa.string()),
        ("is_numbered", pa.bool_()),
        ("orbit_class", pa.string()),
        ("neo", pa.bool_()),
        ("pha", pa.bool_()),
        ("a", pa.float64()),
        ("e", pa.float64()),
        ("i", pa.float64()),
        ("om", pa.float64()),
        ("w", pa.float64()),
        ("ma", pa.float64()),
        ("q", pa.float64()),
        ("ad", pa.float64()),
        ("per_y", pa.float64()),
        ("epoch_jd", pa.float64()),
        ("h_mag", pa.float32()),
        ("g_slope", pa.float32()),
        ("diameter_km", pa.float32()),
        ("albedo", pa.float32()),
        ("rot_per_h", pa.float32()),
        ("spec_smass", pa.string()),
        ("spec_tholen", pa.string()),
        ("moid_au", pa.float32()),
        ("first_obs", pa.string()),
        ("last_obs", pa.string()),
        ("n_obs_used", pa.int32()),
        ("condition_code", pa.string()),
        ("orbit_ref", pa.string()),
    ]
)


def records_to_table(records: list[dict[str, Any]]) -> pa.Table:
    columns = {field.name: [r[field.name] for r in records] for field in SBDB_SCHEMA}
    return pa.table(columns, schema=SBDB_SCHEMA)


def ingest_sbdb() -> pa.Table:
    print("[sbdb] downloading ELEMENTS.NUMBR.gz ...", file=sys.stderr, flush=True)
    numbered = parse_numbered_lines(_download_gzip_lines(NUMBR_URL))
    print(f"[sbdb] parsed {len(numbered):,} numbered asteroids", file=sys.stderr, flush=True)

    print("[sbdb] downloading ELEMENTS.UNNUM.gz ...", file=sys.stderr, flush=True)
    unnumbered = parse_unnumbered_lines(_download_gzip_lines(UNNUM_URL))
    print(f"[sbdb] parsed {len(unnumbered):,} unnumbered asteroids", file=sys.stderr, flush=True)

    asteroids = numbered + unnumbered
    del numbered, unnumbered

    print("[sbdb] fetching physical/spectral/NEO/PHA asteroid enrichment from SBDB API ...", file=sys.stderr, flush=True)
    ast_fields, ast_rows = fetch_sbdb_api(
        {
            "sb-kind": "a",
            "sb-cdata": ENRICHED_ASTEROID_CDATA,
            "fields": (
                "spkid,pdes,full_name,name,neo,pha,H,diameter,albedo,rot_per,"
                "spec_B,spec_T,class,moid,first_obs,last_obs,n_obs_used,condition_code"
            ),
        }
    )
    print(f"[sbdb] applying {len(ast_rows):,} enriched asteroid records ...", file=sys.stderr, flush=True)
    apply_asteroid_enrichment(asteroids, ast_fields, ast_rows)
    del ast_rows

    print("[sbdb] fetching all comets from SBDB API ...", file=sys.stderr, flush=True)
    com_fields, com_rows = fetch_sbdb_api({"sb-kind": "c", "fields": SBDB_FIELDS})
    comets = parse_comet_api_rows(com_fields, com_rows)
    print(f"[sbdb] parsed {len(comets):,} comets", file=sys.stderr, flush=True)

    all_records = asteroids + comets
    if len(all_records) < 1_000_000:
        raise RuntimeError(f"Expected >= 1,000,000 SBDB objects, got {len(all_records):,}")
    print(f"[sbdb] building Arrow table for {len(all_records):,} small bodies ...", file=sys.stderr, flush=True)
    return records_to_table(all_records)


if __name__ == "__main__":
    emit(ingest_sbdb())
