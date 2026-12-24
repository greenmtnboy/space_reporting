#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

# Column reference: https://planet4589.org/space/gcat/data/cat/satcat.html

import pyarrow as pa

from ingest_core import Layout, emit, ingest_gcat_file, is_blank

SATCAT_HEADERS = [
    "JCAT", "Satcat", "Launch_Tag", "Piece", "Type", "Name", "PLName",
    "LDate", "Parent", "SDate", "Primary", "DDate", "Status", "Dest",
    "Owner", "State", "Manufacturer", "Bus", "Motor", "Mass", "MassFlag",
    "DryMass", "DryFlag", "TotMass", "TotFlag", "Length", "LFlag",
    "Diameter", "DFlag", "Span", "SpanFlag", "Shape",
    "ODate", "Perigee", "PF", "Apogee", "AF", "Inc", "IF",
    "OpOrbit", "OQUAL", "AltNames",
]

SATCAT_LAYOUT = Layout(
    SATCAT_HEADERS,
    numeric_columns=[
        "Mass", "DryMass", "TotMass", "Length", "Diameter", "Span",
        "Perigee", "Apogee", "Inc",
    ],
    code_columns=["Owner", "State", "Manufacturer"],
)


def drop_reserved_rows(table: pa.Table) -> pa.Table:
    """
    Drop catalog numbers GCAT has listed but not filled in: '-' in every column
    but JCAT (S69475 in the 2026 Dec 24 data). They describe no object, and their
    '-' launch tag matches no launch.
    """
    columns = [table.column(n).to_pylist() for n in table.schema.names if n != "JCAT"]
    keep = [
        any(value is not None and not is_blank(str(value)) for value in row)
        for row in zip(*columns)
    ]
    return table.filter(pa.array(keep, type=pa.bool_()))


if __name__ == "__main__":
    emit(drop_reserved_rows(ingest_gcat_file("tsv/cat/satcat.tsv", SATCAT_LAYOUT)))
