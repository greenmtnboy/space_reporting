#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Emit `wikidata_media_body_references` (work -> Solar System body links)."""

from __future__ import annotations

from ingest_core import emit
from wikidata_media_core import build_wikidata_media_tables

if __name__ == "__main__":
    _, body_refs, _ = build_wikidata_media_tables()
    emit(body_refs)
