#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Ingest GCAT's Worlds catalog (tsv/worlds/worlds.tsv).

Column reference: https://planet4589.org/space/gcat/data/worlds/worlds.html

GCAT Worlds is the reference dimension for natural solar system bodies
(Sun, planets, dwarf planets, moons, spacecraft-visited small bodies) plus
dynamical reference points (Lagrange points and barycenters). It provides the
connective tissue between deep-space missions/landers and solar system bodies.
"""

from __future__ import annotations

import csv
import io
import re
from typing import Optional

import pyarrow as pa

from ingest_core import BASE_URL, ENCODING, Layout, download_tsv, emit, is_blank

WORLDS_HEADERS = [
    "IDT",
    "IDName",
    "Name",
    "AltName",
    "Radius",
    "PolarRadius",
    "Mass",
    "SemiMajorAxis",
    "Periapsis",
    "Ecc",
    "Inc",
    "Node",
    "Peri",
    "M",
    "Epoch",
    "RotPeriod",
    "OrbPeriod",
    "Ephemeris",
    "WType",
    "Primary",
]

# Width-only Layout check plus Ecc/Inc; columns with '?' / 'M' / 'yr'
# qualifiers are validated and normalized explicitly below.
WORLDS_LAYOUT = Layout(WORLDS_HEADERS, numeric_columns=["Ecc", "Inc"])

_NUM_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)(M|yr)?(\?)?$")
_JPL_EPH_RE = re.compile(r"^JPL\s+(\d+)$", re.I)
_ASTEROID_NUM_RE = re.compile(r"^\((\d+)\)$")


def parse_gcat_scaled(raw: str, *, allow_yr: bool = False) -> Optional[float]:
    """Parse a GCAT value with optional scale suffix ('M' = 1e6, 'yr' = 365.25d) and '?'."""
    s = raw.strip()
    if not s or s in ("-", "?"):
        return None
    m = _NUM_RE.match(s)
    if not m:
        raise ValueError(f"Unrecognized GCAT numeric value: {raw!r}")
    val = float(m.group(1))
    suffix = m.group(2)
    if suffix == "M":
        return val * 1e6
    if suffix == "yr":
        if not allow_yr:
            raise ValueError(f"Unexpected 'yr' suffix in {raw!r}")
        return val * 365.25
    return val


def parse_plain_float(raw: str) -> Optional[float]:
    s = raw.strip().rstrip("?")
    if not s or s in ("-", "?"):
        return None
    return float(s)


def extract_jpl_spk_id(id_name: str, ephemeris: str) -> Optional[int]:
    """Derive a JPL SPK-ID crosswalk where unambiguous.

    - Numbered minor planets in GCAT use '(N)' as IDName -> 20000000 + N.
    - Major bodies carry 'JPL <id>' in Ephemeris (e.g. 'JPL 499' for Mars).
    """
    m_ast = _ASTEROID_NUM_RE.match(id_name.strip())
    if m_ast:
        return 20_000_000 + int(m_ast.group(1))
    m_jpl = _JPL_EPH_RE.match(ephemeris.strip())
    if m_jpl:
        code = int(m_jpl.group(1))
        # GCAT uses 'JPL 0' for Sun (NAIF SPK-ID 10) and 'JPL 13' for Earth (399)
        if code == 0 and id_name.strip() == "010":
            return 10
        if id_name.strip() == "399":
            return 399
        return code
    return None


# Notable planetary satellites absent from GCAT worlds.tsv (which stops at the
# 4 Galilean moons for Jupiter), sourced from NASA JPL Solar System Dynamics
# (JUP365 physical/orbital parameters: https://ssd.jpl.nasa.gov/sats/).
# Appended only when not already present in upstream worlds.tsv.
SUPPLEMENTAL_JPL_MOONS: tuple[dict[str, object], ...] = (
    {
        "IDT": "P",
        "IDName": "505",
        "Name": "Amalthea",
        "AltName": "Jupiter V",
        "RadiusKm": 83.5,
        "PolarRadiusKm": 64.0,
        "MassKg": 2.466e18,
        "SemiMajorAxisKm": 181400.0,
        "PeriapsisKm": 180856.0,
        "Ecc": 0.003,
        "Inc": 0.4,
        "Node": None,
        "Peri": None,
        "M": None,
        "Epoch": "2000-01-01.5",
        "RotPeriodDays": 0.4982,
        "OrbPeriodDays": 0.4982,
        "Ephemeris": "JPL 505",
        "WType": "M",
        "Primary": "Jupiter",
        "JplSpkId": 505,
    },
)


def parse_worlds_tsv(raw_bytes: io.BytesIO, *, include_supplemental: bool = False) -> pa.Table:
    raw_bytes.seek(0)
    lines = raw_bytes.read().decode(ENCODING, errors="replace").splitlines()
    rows: list[list[str]] = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        rows.append([field.strip() for field in next(csv.reader(io.StringIO(s), delimiter="\t"))])

    problems = WORLDS_LAYOUT.misfits(rows)
    if problems:
        detail = "\n".join(f"  - {p}" for p in problems)
        raise ValueError(f"{BASE_URL}tsv/worlds/worlds.tsv layout mismatch:\n{detail}")

    def opt_str(v: str) -> Optional[str]:
        return None if is_blank(v) or v == "?" else v

    cols: dict[str, list] = {
        "IDT": [],
        "IDName": [],
        "Name": [],
        "AltName": [],
        "RadiusKm": [],
        "PolarRadiusKm": [],
        "MassKg": [],
        "SemiMajorAxisKm": [],
        "PeriapsisKm": [],
        "Ecc": [],
        "Inc": [],
        "Node": [],
        "Peri": [],
        "M": [],
        "Epoch": [],
        "RotPeriodDays": [],
        "OrbPeriodDays": [],
        "Ephemeris": [],
        "WType": [],
        "Primary": [],
        "JplSpkId": [],
    }

    for r in rows:
        id_name = r[1]
        mass_e15 = parse_gcat_scaled(r[6])
        cols["IDT"].append(opt_str(r[0]))
        cols["IDName"].append(id_name)
        cols["Name"].append(opt_str(r[2]) or id_name)
        cols["AltName"].append(opt_str(r[3]))
        cols["RadiusKm"].append(parse_plain_float(r[4]))
        cols["PolarRadiusKm"].append(parse_plain_float(r[5]))
        # GCAT Mass column is in units of 10^15 kg (with 'M' = 10^6 -> 10^21 kg).
        cols["MassKg"].append(mass_e15 * 1e15 if mass_e15 is not None else None)
        cols["SemiMajorAxisKm"].append(parse_gcat_scaled(r[7]))
        cols["PeriapsisKm"].append(parse_gcat_scaled(r[8]))
        cols["Ecc"].append(parse_plain_float(r[9]))
        cols["Inc"].append(parse_plain_float(r[10]))
        cols["Node"].append(parse_plain_float(r[11]))
        cols["Peri"].append(parse_plain_float(r[12]))
        cols["M"].append(parse_plain_float(r[13]))
        cols["Epoch"].append(opt_str(r[14]))
        cols["RotPeriodDays"].append(parse_plain_float(r[15]))
        cols["OrbPeriodDays"].append(parse_gcat_scaled(r[16], allow_yr=True))
        cols["Ephemeris"].append(opt_str(r[17]))
        cols["WType"].append(opt_str(r[18]))
        cols["Primary"].append(opt_str(r[19]))
        cols["JplSpkId"].append(extract_jpl_spk_id(id_name, r[17]))

    if include_supplemental:
        existing_keys = {
            (id_name, name.lower())
            for id_name, name in zip(cols["IDName"], cols["Name"])
        }
        existing_ids = set(cols["IDName"])
        for extra in SUPPLEMENTAL_JPL_MOONS:
            ekey = (str(extra["IDName"]), str(extra["Name"]).lower())
            if ekey in existing_keys or str(extra["IDName"]) in existing_ids:
                continue
            for col_name, col_vals in cols.items():
                col_vals.append(extra.get(col_name))

    schema = pa.schema(
        [
            ("IDT", pa.string()),
            ("IDName", pa.string()),
            ("Name", pa.string()),
            ("AltName", pa.string()),
            ("RadiusKm", pa.float64()),
            ("PolarRadiusKm", pa.float64()),
            ("MassKg", pa.float64()),
            ("SemiMajorAxisKm", pa.float64()),
            ("PeriapsisKm", pa.float64()),
            ("Ecc", pa.float64()),
            ("Inc", pa.float64()),
            ("Node", pa.float64()),
            ("Peri", pa.float64()),
            ("M", pa.float64()),
            ("Epoch", pa.string()),
            ("RotPeriodDays", pa.float64()),
            ("OrbPeriodDays", pa.float64()),
            ("Ephemeris", pa.string()),
            ("WType", pa.string()),
            ("Primary", pa.string()),
            ("JplSpkId", pa.int64()),
        ]
    )
    return pa.table(cols, schema=schema)


if __name__ == "__main__":
    emit(parse_worlds_tsv(download_tsv("tsv/worlds/worlds.tsv"), include_supplemental=True))
