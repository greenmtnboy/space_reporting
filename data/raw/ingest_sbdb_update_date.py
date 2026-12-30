#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Freshness probe for NASA JPL Small-Body Database (SBDB) bulk catalogs.

Reads HTTP Last-Modified headers from JPL's daily bulk orbital element files
so `trilogy refresh` only rebuilds `small_bodies.parquet` when JPL has
published a new catalog snapshot.

Each HEAD goes through `request_with_retry`, so one reset or timeout from
ssd.jpl.nasa.gov retries with backoff instead of failing the refresh.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import pyarrow as pa

from ingest_core import emit, request_with_retry

JPL_BULK_URLS = (
    "https://ssd.jpl.nasa.gov/dat/ELEMENTS.NUMBR.gz",
    "https://ssd.jpl.nasa.gov/dat/ELEMENTS.UNNUM.gz",
    "https://ssd.jpl.nasa.gov/dat/ELEMENTS.COMET",
)
HEADERS = {"User-Agent": "space_reporting/1.0 (compendium.space)"}


def fetch_sbdb_update_date() -> datetime:
    timestamps: list[datetime] = []
    for url in JPL_BULK_URLS:
        resp = request_with_retry(
            "head", url, headers=HEADERS, timeout=30, allow_redirects=True
        )
        resp.raise_for_status()
        lm = resp.headers.get("Last-Modified")
        if lm:
            dt = parsedate_to_datetime(lm)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            timestamps.append(dt.astimezone(timezone.utc))
    if not timestamps:
        raise RuntimeError("Could not read Last-Modified header from any JPL SBDB bulk file")
    return max(timestamps)


if __name__ == "__main__":
    updated_at = fetch_sbdb_update_date()
    table = pa.table(
        {"sbdb_update_date": pa.array([updated_at], type=pa.timestamp("us", tz="UTC"))}
    )
    emit(table)
