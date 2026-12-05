#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Ingest observation-derived DAMIT 3D asteroid shape metadata into Parquet.

Reads the published `compendium-space/meshes` asteroid manifest (CC BY 4.0
DAMIT shape inversions joined to NASA JPL SPK-IDs) and emits one normalized
row per asteroid keyed by NAIF/JPL `spkid`.
"""

from __future__ import annotations

import pyarrow as pa
import requests

from ingest_core import emit

DAMIT_MANIFEST_URL = (
    "https://storage.googleapis.com/trilogy_public_models/space/meshes/v1/asteroids/manifest.json"
)
HEADERS = {"User-Agent": "space_reporting/1.0 (compendium.space)"}


def fetch_damit_table(url: str = DAMIT_MANIFEST_URL) -> pa.Table:
    resp = requests.get(url, headers=HEADERS, timeout=60)
    resp.raise_for_status()
    payload = resp.json()
    base_url = str(payload.get("base_url") or "").rstrip("/")
    items = payload.get("items") or []

    rows: dict[str, list] = {
        "spkid": [],
        "asteroid_number": [],
        "name": [],
        "designation": [],
        "damit_asteroid_id": [],
        "damit_model_id": [],
        "nonconvex": [],
        "axis_a_ratio": [],
        "axis_b_ratio": [],
        "axis_c_ratio": [],
        "spin_lambda_deg": [],
        "spin_beta_deg": [],
        "spin_period_h": [],
        "vertices": [],
        "faces": [],
        "glb_url": [],
        "plate_url": [],
        "shape_references": [],
        "comment": [],
    }

    seen: set[int] = set()
    for item in items:
        spkid = item.get("spkid")
        if spkid is None:
            continue
        spkid_int = int(spkid)
        if spkid_int in seen:
            continue
        seen.add(spkid_int)

        axes = item.get("axes_ratio") or []
        spin = item.get("spin") or {}
        refs = item.get("references") or []
        glb = item.get("glb")
        plate = item.get("plate")

        rows["spkid"].append(spkid_int)
        rows["asteroid_number"].append(
            int(item["number"]) if item.get("number") is not None else None
        )
        rows["name"].append(item.get("name"))
        rows["designation"].append(item.get("designation"))
        rows["damit_asteroid_id"].append(
            int(item["damit_asteroid_id"]) if item.get("damit_asteroid_id") is not None else None
        )
        rows["damit_model_id"].append(
            int(item["damit_model_id"]) if item.get("damit_model_id") is not None else None
        )
        rows["nonconvex"].append(bool(item.get("nonconvex", False)))
        rows["axis_a_ratio"].append(float(axes[0]) if len(axes) > 0 and axes[0] is not None else None)
        rows["axis_b_ratio"].append(float(axes[1]) if len(axes) > 1 and axes[1] is not None else None)
        rows["axis_c_ratio"].append(float(axes[2]) if len(axes) > 2 and axes[2] is not None else None)
        rows["spin_lambda_deg"].append(
            float(spin["lambda_deg"]) if spin.get("lambda_deg") is not None else None
        )
        rows["spin_beta_deg"].append(
            float(spin["beta_deg"]) if spin.get("beta_deg") is not None else None
        )
        rows["spin_period_h"].append(
            float(spin["period_h"]) if spin.get("period_h") is not None else None
        )
        rows["vertices"].append(int(item["vertices"]) if item.get("vertices") is not None else None)
        rows["faces"].append(int(item["faces"]) if item.get("faces") is not None else None)
        rows["glb_url"].append(f"{base_url}/{glb}" if glb and base_url else glb)
        rows["plate_url"].append(f"{base_url}/{plate}" if plate and base_url else plate)
        rows["shape_references"].append("; ".join(str(r) for r in refs if r) or None)
        rows["comment"].append(item.get("comment"))

    schema = pa.schema(
        [
            ("spkid", pa.int64()),
            ("asteroid_number", pa.int64()),
            ("name", pa.string()),
            ("designation", pa.string()),
            ("damit_asteroid_id", pa.int64()),
            ("damit_model_id", pa.int64()),
            ("nonconvex", pa.bool_()),
            ("axis_a_ratio", pa.float64()),
            ("axis_b_ratio", pa.float64()),
            ("axis_c_ratio", pa.float64()),
            ("spin_lambda_deg", pa.float64()),
            ("spin_beta_deg", pa.float64()),
            ("spin_period_h", pa.float64()),
            ("vertices", pa.int64()),
            ("faces", pa.int64()),
            ("glb_url", pa.string()),
            ("plate_url", pa.string()),
            ("shape_references", pa.string()),
            ("comment", pa.string()),
        ]
    )
    return pa.table(rows, schema=schema)


if __name__ == "__main__":
    emit(fetch_damit_table())
