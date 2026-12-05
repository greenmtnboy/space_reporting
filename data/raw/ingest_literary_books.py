#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Emit the `literary_books` table from the two-phase HathiTrust EF v2.5 pipeline."""

from __future__ import annotations

from ingest_core import emit
from literary_core import build_literary_tables

if __name__ == "__main__":
    books_table, _ = build_literary_tables()
    emit(books_table)
