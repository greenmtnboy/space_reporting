#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Freshness probe for the published DAMIT 3D asteroid shape catalog manifest."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import pyarrow as pa
import requests

from ingest_core import emit

DAMIT_MANIFEST_URL = (
    "https://storage.googleapis.com/trilogy_public_models/space/meshes/v1/asteroids/manifest.json"
)
HEADERS = {"User-Agent": "space_reporting/1.0 (compendium.space)"}


def fetch_damit_update_date() -> datetime:
    resp = requests.get(DAMIT_MANIFEST_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    payload = resp.json()
    gen = payload.get("generated_at")
    if isinstance(gen, str) and gen.strip():
        dt = datetime.fromisoformat(gen.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    lm = resp.headers.get("Last-Modified")
    if lm:
        dt = parsedate_to_datetime(lm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


if __name__ == "__main__":
    updated_at = fetch_damit_update_date()
    table = pa.table(
        {"damit_update_date": pa.array([updated_at], type=pa.timestamp("us", tz="UTC"))}
    )
    emit(table)
