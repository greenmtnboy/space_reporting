#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Freshness probe for CelesTrak General Perturbations (GP) active catalog.

Strictly complies with CelesTrak Usage Policy (https://celestrak.org/usage-policy.php):
- Queries ONLY the ~107-byte directory listing endpoint (`jsonDir.php`) with gzip/br compression.
- Attempts that query at most once an hour, CelesTrak's limit for `jsonDir.php`.
- Never retries. On any failure the previous timestamp stands (see `celestrak_http`).
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import requests

from celestrak_http import (
    BULK,
    BULK_MIN_INTERVAL_S,
    DIRECTORY,
    DIRECTORY_MIN_INTERVAL_S,
    CelesTrakUnavailable,
    attempted_within,
    celestrak_get,
    celestrak_lock,
    log,
)
from ingest_core import emit, write_atomic

CELESTRAK_JSON_DIR_URL = "https://celestrak.org/NORAD/elements/jsonDir.php"
DIRECTORY_CACHE = "celestrak_jsondir_cache.json"
DEFAULT_CACHE_DIR = Path(
    os.environ.get("SPACE_REPORTING_CACHE_DIR")
    or os.environ.get("GCAT_CACHE_DIR")
    or (Path.home() / ".cache" / "space_reporting")
)


def parse_celestrak_mtime(raw: str) -> datetime:
    """Parse CelesTrak `FILE_MTIME` like `'2026-12-29 02:05:29 UTC'` to UTC datetime."""
    cleaned = raw.strip()
    if cleaned.endswith(" UTC"):
        cleaned = cleaned[:-4].strip()
    dt = datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S")
    return dt.replace(tzinfo=timezone.utc)


def _read_cache(cache_dir: Path) -> tuple[float, datetime] | None:
    """(fetched_at, file_mtime) of the last good directory listing, if there is one."""
    try:
        cached = json.loads((cache_dir / DIRECTORY_CACHE).read_text(encoding="utf-8"))
        return float(cached["fetched_at"]), parse_celestrak_mtime(cached["file_mtime"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def cached_file_mtime(cache_dir: Path) -> datetime | None:
    cached = _read_cache(cache_dir)
    return cached[1] if cached else None


def fetch_celestrak_update_date(
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    min_interval_s: int = DIRECTORY_MIN_INTERVAL_S,
    session: requests.Session | None = None,
) -> datetime:
    """Latest CelesTrak GP update time (UTC), queried at most once per `min_interval_s`."""
    with celestrak_lock(cache_dir):
        cached = _read_cache(cache_dir)
        if cached is not None:
            fetched_at, previous = cached
            if 0.0 <= time.time() - fetched_at < min_interval_s:
                return previous
            # The catalog cannot be downloaded again yet, so a newer timestamp would
            # only be one that no build can satisfy.
            if attempted_within(BULK, BULK_MIN_INTERVAL_S, cache_dir):
                return previous

        try:
            resp = celestrak_get(
                DIRECTORY,
                CELESTRAK_JSON_DIR_URL,
                cache_dir=cache_dir,
                min_interval_s=min_interval_s,
                timeout=30,
                session=session,
            )
            try:
                entries = resp.json()
                latest = max(parse_celestrak_mtime(e["FILE_MTIME"]) for e in entries if e.get("FILE_MTIME"))
            except (ValueError, TypeError, AttributeError) as exc:
                raise CelesTrakUnavailable(f"jsonDir.php 200 had no usable FILE_MTIME: {exc}") from exc
        except CelesTrakUnavailable as exc:
            if cached is None:
                raise
            log(f"keeping the previous directory timestamp {cached[1]}: {exc}")
            return cached[1]

        write_atomic(
            cache_dir / DIRECTORY_CACHE,
            json.dumps(
                {
                    "fetched_at": time.time(),
                    "file_mtime": latest.strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "entries": entries,
                },
                indent=2,
            ).encode("utf-8"),
        )
        return latest


if __name__ == "__main__":
    updated_at = fetch_celestrak_update_date()
    table = pa.table(
        {"celestrak_gp_update_date": pa.array([updated_at], type=pa.timestamp("us", tz="UTC"))}
    )
    emit(table)
