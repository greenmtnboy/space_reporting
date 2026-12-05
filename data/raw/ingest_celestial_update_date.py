#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Freshness probe for the unified celestial_bodies.parquet datasource.

Reads HTTP Last-Modified headers from the upstream published Parquets
(GCAT Worlds, Landers, Deep Space, JPL SBDB, DAMIT) plus the DAMIT mesh
manifest so `trilogy refresh` rebuilds `celestial_bodies.parquet` whenever
any contributing solar-system catalog updates.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import pyarrow as pa
import requests

from ingest_core import emit

UPSTREAM_URLS = (
    "https://storage.googleapis.com/trilogy_public_models/duckdb/launch_report/worlds.parquet",
    "https://storage.googleapis.com/trilogy_public_models/duckdb/launch_report/landercat.parquet",
    "https://storage.googleapis.com/trilogy_public_models/duckdb/launch_report/deepcat.parquet",
    "https://storage.googleapis.com/trilogy_public_models/duckdb/launch_report/small_bodies.parquet",
    "https://storage.googleapis.com/trilogy_public_models/duckdb/launch_report/damit_models.parquet",
    "https://storage.googleapis.com/trilogy_public_models/space/meshes/v1/asteroids/manifest.json",
    "https://storage.googleapis.com/trilogy_public_models/space/meshes/v1/planets/manifest.json",
)
HEADERS = {"User-Agent": "space_reporting/1.0 (compendium.space)"}


def fetch_celestial_update_date() -> datetime:
    timestamps: list[datetime] = []
    for url in UPSTREAM_URLS:
        try:
            resp = requests.head(url, headers=HEADERS, timeout=30, allow_redirects=True)
            if resp.status_code >= 400:
                continue
            lm = resp.headers.get("Last-Modified")
            if lm:
                dt = parsedate_to_datetime(lm)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                timestamps.append(dt.astimezone(timezone.utc))
        except requests.RequestException:
            continue
    if not timestamps:
        return datetime.now(timezone.utc)
    return max(timestamps)


if __name__ == "__main__":
    updated_at = fetch_celestial_update_date()
    table = pa.table(
        {"celestial_update_date": pa.array([updated_at], type=pa.timestamp("us", tz="UTC"))}
    )
    emit(table)
