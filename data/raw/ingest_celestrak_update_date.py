#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Freshness probe for CelesTrak General Perturbations (GP) active catalog.

Strictly complies with CelesTrak Usage Policy (https://celestrak.org/usage-policy.php):
- Queries ONLY the ~107-byte directory listing endpoint (`jsonDir.php`) with gzip/br compression.
- Enforces a local 1-hour minimum interval cache so repeated local runs never exceed
  CelesTrak's 1-request/hour limit for `jsonDir.php`.
- Never retries in a loop on HTTP 403/429 responses. Transport failures and 5xx
  are retried with bounded backoff, then fall back to the last cached mtime.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import requests

from ingest_core import TransientFetchError, emit, request_with_retry

CELESTRAK_JSON_DIR_URL = "https://celestrak.org/NORAD/elements/jsonDir.php"
HEADERS = {
    "User-Agent": "space_reporting/1.0 (+https://compendium.space; celestrak-compliant-batch)",
    "Accept-Encoding": "gzip, deflate",
}
PROBE_MIN_INTERVAL_S = 3600  # CelesTrak policy: max 1 query/hour for jsonDir.php
DEFAULT_CACHE_DIR = Path(
    os.environ.get("SPACE_REPORTING_CACHE_DIR") or (Path.home() / ".cache" / "space_reporting")
)


def parse_celestrak_mtime(raw: str) -> datetime:
    """Parse CelesTrak `FILE_MTIME` like `'2026-12-29 02:05:29 UTC'` to UTC datetime."""
    cleaned = raw.strip()
    if cleaned.endswith(" UTC"):
        cleaned = cleaned[:-4].strip()
    dt = datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S")
    return dt.replace(tzinfo=timezone.utc)


def fetch_celestrak_update_date(
    *,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
    min_interval_s: int = PROBE_MIN_INTERVAL_S,
    session: requests.Session | None = None,
) -> datetime:
    """Return latest CelesTrak GP update timestamp (UTC), honoring the 1h local cache guard."""
    cache_file = (cache_dir / "celestrak_jsondir_cache.json") if cache_dir is not None else None
    now = time.time()

    if cache_file is not None and cache_file.is_file():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            age = now - float(cached.get("fetched_at", 0.0))
            if 0.0 <= age < min_interval_s and cached.get("file_mtime"):
                return parse_celestrak_mtime(cached["file_mtime"])
        except Exception:
            pass

    try:
        resp = request_with_retry(
            "get", CELESTRAK_JSON_DIR_URL, session=session, headers=HEADERS, timeout=30
        )
    except TransientFetchError:
        # Reuse the last known mtime rather than fail the refresh; at worst the
        # catalog is rebuilt against a slightly stale freshness watermark.
        if cache_file is not None and cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("file_mtime"):
                return parse_celestrak_mtime(cached["file_mtime"])
        raise
    if resp.status_code in (403, 429):
        if cache_file is not None and cache_file.is_file():
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if cached.get("file_mtime"):
                return parse_celestrak_mtime(cached["file_mtime"])
        raise RuntimeError(
            f"CelesTrak jsonDir.php returned HTTP {resp.status_code}; respecting rate limit without retry."
        )
    resp.raise_for_status()
    entries = resp.json()
    if not isinstance(entries, list) or not entries:
        raise RuntimeError("CelesTrak jsonDir.php returned unexpected empty payload")

    mtimes = [parse_celestrak_mtime(e["FILE_MTIME"]) for e in entries if e.get("FILE_MTIME")]
    if not mtimes:
        raise RuntimeError("CelesTrak jsonDir.php payload lacked FILE_MTIME")
    latest = max(mtimes)

    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps(
                {
                    "fetched_at": now,
                    "file_mtime": latest.strftime("%Y-%m-%d %H:%M:%S UTC"),
                    "entries": entries,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    return latest


if __name__ == "__main__":
    updated_at = fetch_celestrak_update_date()
    table = pa.table(
        {"celestrak_gp_update_date": pa.array([updated_at], type=pa.timestamp("us", tz="UTC"))}
    )
    emit(table)
