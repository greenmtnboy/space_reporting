#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb>=2.0.0", "pyarrow", "requests", "tzdata; sys_platform == 'win32'"]
# ///

"""Semantic freshness probe for the unified `celestial_bodies.parquet` datasource.

Reads the actual data-release watermark columns stamped inside each upstream
Parquet (via DuckDB footer statistics) plus `generated_at` from the planetary
3D globe manifest, rather than GCS HTTP `Last-Modified` timestamps:
  - worlds.parquet, landercat.parquet, deepcat.parquet -> max(data_updated_through)
  - small_bodies.parquet                               -> max(sbdb_updated_through)
  - damit_models.parquet                               -> max(damit_updated_through)
  - space/meshes/v1/planets/manifest.json              -> generated_at

Re-writing or re-compressing an upstream Parquet leaves its semantic watermark
unchanged, avoiding spurious downstream rebuilds.
"""

from __future__ import annotations

from datetime import datetime, timezone

import duckdb
import pyarrow as pa
import requests

from ingest_core import emit

GCS_PARQUET_BASE = "https://storage.googleapis.com/trilogy_public_models/duckdb/launch_report"
UPSTREAM_PARQUET_WATERMARKS: tuple[tuple[str, str], ...] = (
    ("worlds.parquet", "data_updated_through"),
    ("landercat.parquet", "data_updated_through"),
    ("deepcat.parquet", "data_updated_through"),
    ("small_bodies.parquet", "sbdb_updated_through"),
    ("damit_models.parquet", "damit_updated_through"),
)
PLANET_MESHES_MANIFEST_URL = (
    "https://storage.googleapis.com/trilogy_public_models/space/meshes/v1/planets/manifest.json"
)
HEADERS = {"User-Agent": "space_reporting/1.0 (compendium.space)"}


def _to_utc(val: object) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.replace(tzinfo=timezone.utc) if val.tzinfo is None else val.astimezone(timezone.utc)
    s = str(val).strip()
    if not s:
        return None
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def fetch_celestial_update_date(parquet_base: str = GCS_PARQUET_BASE) -> datetime:
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    base = parquet_base.rstrip("/")
    timestamps: list[datetime] = []

    for fname, col in UPSTREAM_PARQUET_WATERMARKS:
        try:
            rows = con.execute(
                f"SELECT max({col}) FROM read_parquet('{base}/{fname}')"
            ).fetchall()
            if rows and rows[0][0] is not None:
                dt = _to_utc(rows[0][0])
                if dt is not None:
                    timestamps.append(dt)
        except Exception:
            continue

    try:
        resp = requests.get(PLANET_MESHES_MANIFEST_URL, headers=HEADERS, timeout=20)
        if resp.ok:
            dt = _to_utc(resp.json().get("generated_at"))
            if dt is not None:
                timestamps.append(dt)
    except Exception:
        pass

    if not timestamps:
        return datetime.now(timezone.utc)
    return max(timestamps)


if __name__ == "__main__":
    updated_at = fetch_celestial_update_date()
    table = pa.table(
        {"celestial_update_date": pa.array([updated_at], type=pa.timestamp("us", tz="UTC"))}
    )
    emit(table)
