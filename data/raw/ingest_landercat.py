#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Ingest GCAT's Lander and Impactor Catalog (tsv/cat/landercat.tsv).

Column reference: https://planet4589.org/space/gcat/data/cat/landercat.html
"""

from ingest_core import Layout, emit, ingest_gcat_file

LANDERCAT_HEADERS = [
    "JCAT",
    "Piece",
    "Name",
    "Owner",
    "State",
    "World",
    "Lon",
    "Lat",
    "LType",
    "Status",
    "LaunchDate",
    "LandDate",
    "OffDate",
    "Dur",
    "LSite",
    "Comment",
]

LANDERCAT_LAYOUT = Layout(
    LANDERCAT_HEADERS,
    numeric_columns=["Lon", "Lat", "Dur"],
)

if __name__ == "__main__":
    emit(ingest_gcat_file("tsv/cat/landercat.tsv", LANDERCAT_LAYOUT))
