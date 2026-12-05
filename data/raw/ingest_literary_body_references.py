#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Emit the `literary_body_references` table linking sci-fi books to `celestial_bodies`."""

from __future__ import annotations

from ingest_core import emit
from literary_core import build_literary_tables

if __name__ == "__main__":
    _, refs_table = build_literary_tables()
    emit(refs_table)
