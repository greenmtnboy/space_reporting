"""Offline unit tests for CelesTrak GP ingestor and freshness probe.

Strictly offline — makes zero live HTTP requests to CelesTrak. Verifies:
  - CSV parsing including 6-digit NORAD catalog numbers (100000+, post 2026-07-11)
  - Deduplication by norad_cat_id keeping the latest epoch
  - WGS-84 derived semi-major axis, orbital period, perigee/apogee, and orbit regime
  - Local cooldown caches (1h for jsonDir.php, 2h for gp.php) to guarantee good citizenship
  - Graceful fallback on HTTP 403/429 rate-limit responses without retry loops
  - ZSTD Parquet v2 round-trip integrity
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pyarrow.parquet as pq

RAW_DIR = Path(__file__).resolve().parents[1]
if str(RAW_DIR) not in sys.path:
    sys.path.insert(0, str(RAW_DIR))

import ingest_celestrak_gp
import ingest_celestrak_update_date

SAMPLE_GP_CSV = "\n".join(
    [
        "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT",
        # ISS (Zarya) — 5-digit LEO
        "ISS (ZARYA),1998-067A,2026-12-29T01:12:34.567890,15.49500000,0.0005123,51.6412,123.4567,45.6789,314.1592,0,U,25544,999,54321,0.0001234,0.0000456,0",
        # Older duplicate ISS row — should be ignored in favor of newer epoch above
        "ISS (ZARYA),1998-067A,2026-12-28T01:00:00.000000,15.49000000,0.0005123,51.6412,120.0000,40.0000,10.0000,0,U,25544,998,54305,0.0001200,0.0000400,0",
        # GOES-18 — GEO
        "GOES 18,2022-021A,2026-12-29T00:00:00.000000,1.00270000,0.0001200,0.0450,75.1234,180.0000,90.0000,0,U,51850,999,1720,0,0,0",
        # Post-2026-07-11 6-digit NORAD catalog ID (101844) in Sun-Synchronous Orbit (SSO)
        "SENTINEL-NEXT,2026-188A,2026-12-29T02:00:00.000000,14.57100000,0.0001500,98.1800,210.5000,89.5000,270.5000,0,U,101844,999,120,0.0000210,0.0000012,0",
    ]
)


class TestCelesTrakIngest(unittest.TestCase):
    def test_parse_gp_csv_including_6_digit_norad_and_dedup(self) -> None:
        table = ingest_celestrak_gp.parse_celestrak_gp_csv(SAMPLE_GP_CSV)
        self.assertEqual(table.num_rows, 3)
        by_id = {r["norad_cat_id"]: r for r in table.to_pylist()}

        # ISS: newer epoch won deduplication; LEO ~415-425 km, ~92.9 min
        iss = by_id[25544]
        self.assertEqual(iss["satcat_str"], "25544")
        self.assertEqual(iss["rev_at_epoch"], 54321)
        self.assertEqual(iss["orbit_regime"], "LEO")
        self.assertAlmostEqual(iss["orbital_period_min"], 92.933, places=2)
        self.assertTrue(400.0 < iss["perigee_km"] < 435.0)
        self.assertTrue(400.0 < iss["apogee_km"] < 440.0)

        # GOES-18: GEO ~35,786 km, ~1436 min
        goes = by_id[51850]
        self.assertEqual(goes["orbit_regime"], "GEO")
        self.assertAlmostEqual(goes["orbital_period_min"], 1436.122, places=1)
        self.assertTrue(35600.0 < goes["perigee_km"] < 36000.0)

        # 6-digit NORAD ID (101844) preserved without truncation; SSO classified
        s6 = by_id[101844]
        self.assertEqual(s6["satcat_str"], "101844")
        self.assertEqual(s6["object_name"], "SENTINEL-NEXT")
        self.assertEqual(s6["orbit_regime"], "SSO")
        self.assertTrue(680.0 < s6["perigee_km"] < 730.0)

    def test_gp_cache_guard_and_rate_limit_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            mock_session = MagicMock()
            ok_resp = MagicMock()
            ok_resp.status_code = 200
            ok_resp.text = SAMPLE_GP_CSV
            ok_resp.headers = {"Last-Modified": "Tue, 29 Dec 2026 02:05:29 GMT"}
            mock_session.get.return_value = ok_resp

            # First call hits network once
            csv1 = ingest_celestrak_gp.fetch_active_gp_csv(cache_dir=cache_dir, min_interval_s=7200, session=mock_session)
            self.assertIn("101844", csv1)
            self.assertEqual(mock_session.get.call_count, 1)

            # Second call inside 2-hour window must NOT hit network
            csv2 = ingest_celestrak_gp.fetch_active_gp_csv(cache_dir=cache_dir, min_interval_s=7200, session=mock_session)
            self.assertEqual(csv1, csv2)
            self.assertEqual(mock_session.get.call_count, 1)

            # Even if window expires and CelesTrak returns 429, fall back to cached CSV without retrying
            rate_resp = MagicMock()
            rate_resp.status_code = 429
            mock_session.get.return_value = rate_resp
            csv3 = ingest_celestrak_gp.fetch_active_gp_csv(cache_dir=cache_dir, min_interval_s=0, session=mock_session)
            self.assertEqual(csv3, csv1)
            self.assertEqual(mock_session.get.call_count, 2)

    def test_jsondir_probe_parse_and_1h_cache(self) -> None:
        dt = ingest_celestrak_update_date.parse_celestrak_mtime("2026-12-29 02:05:29 UTC")
        self.assertEqual(dt, datetime(2026, 12, 29, 2, 5, 29, tzinfo=timezone.utc))

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            mock_session = MagicMock()
            ok_resp = MagicMock()
            ok_resp.status_code = 200
            ok_resp.json.return_value = [
                {"FILE_NAME": "gp-data.csv", "FILE_SIZE": 4962170, "FILE_MTIME": "2026-12-29 02:05:29 UTC"}
            ]
            mock_session.get.return_value = ok_resp

            t1 = ingest_celestrak_update_date.fetch_celestrak_update_date(
                cache_dir=cache_dir, min_interval_s=3600, session=mock_session
            )
            t2 = ingest_celestrak_update_date.fetch_celestrak_update_date(
                cache_dir=cache_dir, min_interval_s=3600, session=mock_session
            )
            self.assertEqual(t1, dt)
            self.assertEqual(t2, dt)
            self.assertEqual(mock_session.get.call_count, 1)

    def test_parquet_zstd_roundtrip(self) -> None:
        table = ingest_celestrak_gp.parse_celestrak_gp_csv(SAMPLE_GP_CSV)
        with tempfile.TemporaryDirectory() as tmp:
            pq_path = Path(tmp) / "celestrak_gp.parquet"
            pq.write_table(table, pq_path, compression="zstd", version="2.6")
            loaded = pq.read_table(pq_path)
            self.assertEqual(loaded.num_rows, 3)
            self.assertIn("norad_cat_id", loaded.column_names)
            self.assertIn("perigee_km", loaded.column_names)


if __name__ == "__main__":
    unittest.main()
