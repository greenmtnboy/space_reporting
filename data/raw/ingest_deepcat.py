#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Ingest GCAT's Deep Space Catalog (tsv/cat/deepcat.tsv).

Column reference: https://planet4589.org/space/gcat/data/cat/deepcat.html
Uses the identical 42-column catalog schema as satcat.tsv.
"""

from ingest_core import emit, ingest_gcat_file
from ingest_satcat import SATCAT_LAYOUT

if __name__ == "__main__":
    emit(ingest_gcat_file("tsv/cat/deepcat.tsv", SATCAT_LAYOUT))
