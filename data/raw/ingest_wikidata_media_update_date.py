#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Freshness probe for the Wikidata Media & Rocket references corpus."""

from __future__ import annotations

import pyarrow as pa

from ingest_core import emit
from wikidata_media_core import get_cache_timestamp

if __name__ == "__main__":
    ts = get_cache_timestamp()
    table = pa.table(
        {
            "wikidata_media_update_date": pa.array([ts], type=pa.timestamp("us", tz="UTC"))
        }
    )
    emit(table)
