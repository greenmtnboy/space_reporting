#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Emit `wikidata_media_rocket_references` (work -> launch vehicle links)."""

from __future__ import annotations

from ingest_core import emit
from wikidata_media_core import build_wikidata_media_tables

if __name__ == "__main__":
    _, _, rocket_refs = build_wikidata_media_tables()
    emit(rocket_refs)
