#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Freshness probe for the Solar System literary reference corpus."""

from __future__ import annotations

from datetime import datetime, timezone

import pyarrow as pa

from ingest_core import emit

# Bump when the HathiTrust EF snapshot (`features-2025.04`), SF workset,
# manual books, disambiguation rules, first-edition date table, or target body_id mappings change.
LITERARY_CORPUS_VERSION_DATE = datetime(2025, 4, 15, 0, 15, 0, tzinfo=timezone.utc)


if __name__ == "__main__":
    table = pa.table(
        {
            "literary_update_date": pa.array(
                [LITERARY_CORPUS_VERSION_DATE], type=pa.timestamp("us", tz="UTC")
            )
        }
    )
    emit(table)
