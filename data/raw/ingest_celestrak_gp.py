#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests"]
# ///

"""Ingest CelesTrak General Perturbations (GP / OMM) active satellite catalog to Parquet.

Strictly follows CelesTrak Usage Policy (https://celestrak.org/usage-policy.php):
1. Single bulk request (`GROUP=active&FORMAT=csv`) — CSV is ~3x smaller than JSON and
   supports 6-digit NORAD catalog numbers (100000+, introduced 2026-07-11) without TLE overflow.
2. Requests HTTP compression (`Accept-Encoding: gzip, deflate`) with an explicit User-Agent.
3. Attempts the download at most once every 2 hours (CelesTrak GP updates every 2 hours),
   and serves the local disk cache in between.
4. Never retries. Any failure leaves the cached CSV untouched, and a published build fails
   rather than pair that CSV with a directory timestamp newer than it (see `celestrak_http`).
5. Writes once to ZSTD-compressed Parquet (via Trilogy Arrow IPC stream or `--write-parquet`),
   so downstream analytics and static website pages NEVER query CelesTrak directly.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pyarrow as pa
import pyarrow.parquet as pq
import requests

from celestrak_http import (
    BULK,
    BULK_MIN_INTERVAL_S,
    CelesTrakUnavailable,
    celestrak_get,
    celestrak_lock,
    log,
)
from ingest_celestrak_update_date import cached_file_mtime
from ingest_core import emit, write_atomic

CELESTRAK_ACTIVE_GP_CSV_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=csv"
DEFAULT_CACHE_DIR = Path(
    os.environ.get("SPACE_REPORTING_CACHE_DIR")
    or os.environ.get("GCAT_CACHE_DIR")
    or (Path.home() / ".cache" / "space_reporting")
)

# WGS-84 Earth constants for derived osculating apsides & period
MU_EARTH_KM3_S2 = 398600.4418
R_EARTH_EQ_KM = 6378.137
SECONDS_PER_DAY = 86400.0


def _opt_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return f if math.isfinite(f) else None


def _opt_int(val: Any) -> Optional[int]:
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        return int(s)
    except ValueError:
        return None


def _parse_epoch(val: str) -> Optional[datetime]:
    s = (val or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1]
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def derive_orbital_metrics(
    mean_motion_rev_day: Optional[float],
    eccentricity: Optional[float],
    inclination_deg: Optional[float],
) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float], Optional[str]]:
    """Compute (semi_major_axis_km, orbital_period_min, perigee_km, apogee_km, orbit_regime)."""
    if mean_motion_rev_day is None or mean_motion_rev_day <= 0.0:
        return None, None, None, None, None
    n_rad_s = mean_motion_rev_day * (2.0 * math.pi) / SECONDS_PER_DAY
    a_km = (MU_EARTH_KM3_S2 / (n_rad_s * n_rad_s)) ** (1.0 / 3.0)
    period_min = 1440.0 / mean_motion_rev_day
    e = eccentricity if (eccentricity is not None and 0.0 <= eccentricity < 1.0) else 0.0
    perigee_km = a_km * (1.0 - e) - R_EARTH_EQ_KM
    apogee_km = a_km * (1.0 + e) - R_EARTH_EQ_KM
    inc = inclination_deg if inclination_deg is not None else 0.0

    # Standard orbital regime classification aligned with GCAT / compendium.space
    if perigee_km < 2000.0 and apogee_km < 2000.0:
        if 95.0 <= inc <= 105.0 and 350.0 <= perigee_km <= 1200.0:
            regime = "SSO"
        else:
            regime = "LEO"
    elif 34500.0 <= perigee_km <= 37000.0 and 34500.0 <= apogee_km <= 37000.0 and inc < 20.0:
        regime = "GEO"
    elif perigee_km < 2500.0 and apogee_km >= 25000.0:
        regime = "GTO" if inc < 35.0 else "HEO"
    elif e >= 0.25:
        regime = "HEO"
    elif 2000.0 <= perigee_km < 34500.0 and apogee_km < 34500.0:
        regime = "MEO"
    else:
        regime = "HEO"

    return round(a_km, 3), round(period_min, 3), round(perigee_km, 2), round(apogee_km, 2), regime


def parse_celestrak_gp_csv(csv_text: str) -> pa.Table:
    """Parse CelesTrak OMM/GP CSV into a strongly-typed PyArrow table (deduped by norad_cat_id)."""
    reader = csv.DictReader(io.StringIO(csv_text))
    by_norad: dict[int, dict[str, Any]] = {}

    for row in reader:
        norad_id = _opt_int(row.get("NORAD_CAT_ID"))
        if norad_id is None:
            continue
        epoch = _parse_epoch(row.get("EPOCH", ""))
        if epoch is None:
            continue

        # Keep latest epoch if duplicate NORAD_CAT_ID appears
        prev = by_norad.get(norad_id)
        if prev is not None and prev["epoch"] >= epoch:
            continue

        mean_motion = _opt_float(row.get("MEAN_MOTION"))
        ecc = _opt_float(row.get("ECCENTRICITY"))
        inc = _opt_float(row.get("INCLINATION"))
        a_km, period_min, perigee_km, apogee_km, regime = derive_orbital_metrics(mean_motion, ecc, inc)

        by_norad[norad_id] = {
            "norad_cat_id": norad_id,
            "satcat_str": str(norad_id),
            "object_name": (row.get("OBJECT_NAME") or "").strip() or None,
            "object_id": (row.get("OBJECT_ID") or "").strip() or None,
            "epoch": epoch,
            "mean_motion": mean_motion,
            "eccentricity": ecc,
            "inclination_deg": inc,
            "ra_of_asc_node_deg": _opt_float(row.get("RA_OF_ASC_NODE")),
            "arg_of_pericenter_deg": _opt_float(row.get("ARG_OF_PERICENTER")),
            "mean_anomaly_deg": _opt_float(row.get("MEAN_ANOMALY")),
            "ephemeris_type": _opt_int(row.get("EPHEMERIS_TYPE")),
            "classification_type": (row.get("CLASSIFICATION_TYPE") or "").strip() or None,
            "element_set_no": _opt_int(row.get("ELEMENT_SET_NO")),
            "rev_at_epoch": _opt_int(row.get("REV_AT_EPOCH")),
            "bstar": _opt_float(row.get("BSTAR")),
            "mean_motion_dot": _opt_float(row.get("MEAN_MOTION_DOT")),
            "mean_motion_ddot": _opt_float(row.get("MEAN_MOTION_DDOT")),
            "semi_major_axis_km": a_km,
            "orbital_period_min": period_min,
            "perigee_km": perigee_km,
            "apogee_km": apogee_km,
            "orbit_regime": regime,
        }

    rows = [by_norad[k] for k in sorted(by_norad)]
    schema = pa.schema(
        [
            ("norad_cat_id", pa.int64()),
            ("satcat_str", pa.string()),
            ("object_name", pa.string()),
            ("object_id", pa.string()),
            ("epoch", pa.timestamp("us", tz="UTC")),
            ("mean_motion", pa.float64()),
            ("eccentricity", pa.float64()),
            ("inclination_deg", pa.float64()),
            ("ra_of_asc_node_deg", pa.float64()),
            ("arg_of_pericenter_deg", pa.float64()),
            ("mean_anomaly_deg", pa.float64()),
            ("ephemeris_type", pa.int32()),
            ("classification_type", pa.string()),
            ("element_set_no", pa.int32()),
            ("rev_at_epoch", pa.int64()),
            ("bstar", pa.float64()),
            ("mean_motion_dot", pa.float64()),
            ("mean_motion_ddot", pa.float64()),
            ("semi_major_axis_km", pa.float64()),
            ("orbital_period_min", pa.float64()),
            ("perigee_km", pa.float64()),
            ("apogee_km", pa.float64()),
            ("orbit_regime", pa.string()),
        ]
    )

    columns = {
        field.name: pa.array([r[field.name] for r in rows], type=field.type)
        for field in schema
    }
    return pa.table(columns, schema=schema)


def fetch_active_gp_csv(
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    min_interval_s: int = BULK_MIN_INTERVAL_S,
    session: requests.Session | None = None,
    allow_stale: bool = False,
) -> str:
    """The active GP catalog as CSV, downloaded at most once per `min_interval_s`.

    A published build stamps these rows with the directory's `FILE_MTIME`. So by
    default a cached CSV is returned only if it was downloaded after that time,
    and otherwise this raises `CelesTrakUnavailable`. `allow_stale` is for callers
    that publish no watermark, and accepts any cached CSV.
    """
    csv_cache = cache_dir / "celestrak_active_gp.csv"
    meta_cache = cache_dir / "celestrak_active_gp.meta.json"

    with celestrak_lock(cache_dir):
        fetched_at: float | None = None
        if csv_cache.is_file():
            try:
                fetched_at = float(json.loads(meta_cache.read_text(encoding="utf-8"))["fetched_at"])
            except (OSError, ValueError, KeyError, TypeError):
                fetched_at = 0.0  # a CSV of unknown age
        directory_mtime = cached_file_mtime(cache_dir)

        if fetched_at is not None and 0.0 <= time.time() - fetched_at < min_interval_s:
            if allow_stale or directory_mtime is None or fetched_at >= directory_mtime.timestamp():
                return csv_cache.read_text(encoding="utf-8")
            raise CelesTrakUnavailable(
                f"cached GP catalog predates the directory timestamp {directory_mtime}, and the "
                f"{min_interval_s}s download interval has not passed"
            )

        requested_at = time.time()
        try:
            resp = celestrak_get(
                BULK,
                CELESTRAK_ACTIVE_GP_CSV_URL,
                cache_dir=cache_dir,
                min_interval_s=min_interval_s,
                timeout=60,
                session=session,
            )
            text = resp.text
            if "NORAD_CAT_ID" not in text[:500]:
                raise CelesTrakUnavailable(f"gp.php 200 was not a GP CSV: {text[:300]!r}")
        except CelesTrakUnavailable as exc:
            if fetched_at is not None and (
                allow_stale
                or (directory_mtime is not None and fetched_at >= directory_mtime.timestamp())
            ):
                log(f"serving the cached GP catalog: {exc}")
                return csv_cache.read_text(encoding="utf-8")
            raise

        # CSV first: if the second write is lost, the new CSV only looks older than it is.
        data = text.encode("utf-8")
        write_atomic(csv_cache, data)
        write_atomic(
            meta_cache,
            json.dumps(
                {
                    # When the request began: the file may change while it downloads.
                    "fetched_at": requested_at,
                    "url": CELESTRAK_ACTIVE_GP_CSV_URL,
                    "bytes": len(data),
                    "last_modified": resp.headers.get("Last-Modified"),
                },
                indent=2,
            ).encode("utf-8"),
        )
        return text


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest CelesTrak active GP catalog (OMM CSV -> Arrow/Parquet)")
    parser.add_argument(
        "--write-parquet",
        default=None,
        help="Optional local Parquet path to write ZSTD-compressed Parquet v2 directly instead of streaming Arrow IPC",
    )
    parser.add_argument(
        "--cache-dir",
        default=str(DEFAULT_CACHE_DIR),
        help="Local cache directory enforcing the 2-hour CelesTrak cooldown",
    )
    args = parser.parse_args()

    # A local Parquet carries no watermark column, so a stale catalog is fine there.
    csv_text = fetch_active_gp_csv(
        cache_dir=Path(args.cache_dir), allow_stale=args.write_parquet is not None
    )
    table = parse_celestrak_gp_csv(csv_text)

    if args.write_parquet:
        out_path = Path(args.write_parquet)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, out_path, compression="zstd", version="2.6")
        print(f"[celestrak] wrote {table.num_rows:,} active GP rows -> {out_path} ({out_path.stat().st_size // 1024} KB)")
    else:
        emit(table)


if __name__ == "__main__":
    main()
