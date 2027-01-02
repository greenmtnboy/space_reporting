"""Offline unit tests for CelesTrak GP ingestor and freshness probe.

Strictly offline — makes zero live HTTP requests to CelesTrak. Verifies:
  - CSV parsing including 6-digit NORAD catalog numbers (100000+, post 2026-07-11)
  - Deduplication by norad_cat_id keeping the latest epoch
  - WGS-84 derived semi-major axis, orbital period, perigee/apogee, and orbit regime
  - One request per call, and a minimum interval between attempts (1h jsonDir.php, 2h gp.php)
  - A cooldown shared by both endpoints after any non-200 response
  - A failed download never publishes an old catalog under a newer directory timestamp
  - ZSTD Parquet v2 round-trip integrity
"""

from __future__ import annotations

import io
import re
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pyarrow as pa
import pyarrow.parquet as pq
import requests

try:
    from trilogy import Dialects, Environment
    from trilogy.dialect.config import DuckDBConfig

    TRILOGY_AVAILABLE = True
except ImportError:
    TRILOGY_AVAILABLE = False

RAW_DIR = Path(__file__).resolve().parents[1]
if str(RAW_DIR) not in sys.path:
    sys.path.insert(0, str(RAW_DIR))

import celestrak_http
import ingest_celestrak_gp
import ingest_celestrak_update_date
import ingest_core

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


OLD_MTIME = "2026-12-29 02:05:29 UTC"
NEW_MTIME = "2026-12-30 02:05:29 UTC"


def response(status: int = 200, text: str = SAMPLE_GP_CSV, mtime: str = OLD_MTIME, **headers: str) -> MagicMock:
    resp = MagicMock(status_code=status, text=text, headers=headers)
    resp.json.return_value = [{"FILE_NAME": "gp-data.csv", "FILE_MTIME": mtime}]
    return resp


class TestCelesTrakRequests(unittest.TestCase):
    """Each test drives both scripts against a fake session and a fake clock."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache_dir = Path(tmp.name)
        self.session = MagicMock()
        self.now = datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc).timestamp()
        for patcher in (
            patch("time.time", lambda: self.now),
            patch("time.sleep", side_effect=AssertionError("CelesTrak code must not wait and retry")),
            patch("sys.stderr", new_callable=io.StringIO),
            # Nothing here may reach the network, whatever the code under test does.
            patch.object(requests.Session, "request", side_effect=AssertionError("live request")),
        ):
            started = patcher.start()
            self.addCleanup(patcher.stop)
            if isinstance(started, io.StringIO):
                self.stderr = started

    def probe(self, outcome: object = None) -> datetime:
        self.session.get.side_effect = [outcome]
        return ingest_celestrak_update_date.fetch_celestrak_update_date(
            cache_dir=self.cache_dir, session=self.session
        )

    def bulk(self, outcome: object = None, **kwargs: bool) -> str:
        self.session.get.side_effect = [outcome]
        return ingest_celestrak_gp.fetch_active_gp_csv(
            cache_dir=self.cache_dir, session=self.session, **kwargs
        )

    def requests_made(self) -> int:
        return self.session.get.call_count

    def catalog_files(self) -> dict[str, bytes]:
        return {
            p.name: p.read_bytes()
            for p in self.cache_dir.iterdir()
            if p.name.startswith(("celestrak_active_gp", "celestrak_jsondir"))
        }

    def warm(self) -> None:
        """A good probe and download, then enough time for both to be due again."""
        self.probe(response())
        self.bulk(response())
        self.now += 86400
        self.session.reset_mock()

    def test_one_request_per_http_error(self) -> None:
        for status in (301, 302, 304, 400, 403, 404, 429, 500, 502, 503, 504):
            for fetch in (self.probe, self.bulk):
                with self.subTest(status=status, fetch=fetch.__name__):
                    (self.cache_dir / celestrak_http.STATE_FILE).unlink(missing_ok=True)
                    self.session.reset_mock()
                    with self.assertRaisesRegex(celestrak_http.CelesTrakUnavailable, f"HTTP {status}"):
                        fetch(response(status, "Forbidden: too many requests"))
                    self.assertEqual(self.requests_made(), 1)
                    self.assertIs(self.session.get.call_args.kwargs["allow_redirects"], False)
                    self.assertIn("too many requests", self.stderr.getvalue())

    def test_http_error_cools_down_both_endpoints(self) -> None:
        for status in (500, 503):
            for first, second in ((self.probe, self.bulk), (self.bulk, self.probe)):
                with self.subTest(status=status, first=first.__name__):
                    (self.cache_dir / celestrak_http.STATE_FILE).unlink(missing_ok=True)
                    self.session.reset_mock()
                    with self.assertRaises(celestrak_http.CelesTrakUnavailable):
                        first(response(status))
                    self.now += celestrak_http.ERROR_COOLDOWN_S - 1
                    with self.assertRaisesRegex(celestrak_http.CelesTrakUnavailable, "cooling down"):
                        second(response())
                    self.assertEqual(self.requests_made(), 1)
                    self.now += 2
                    second(response())
                    self.assertEqual(self.requests_made(), 2)
                    for name in self.catalog_files():
                        (self.cache_dir / name).unlink()

    def test_longer_retry_after_extends_the_cooldown(self) -> None:
        with self.assertRaises(celestrak_http.CelesTrakUnavailable):
            self.probe(response(503, **{"Retry-After": "5400"}))
        self.now += 5399
        with self.assertRaisesRegex(celestrak_http.CelesTrakUnavailable, "cooling down"):
            self.bulk(response())
        self.assertEqual(self.requests_made(), 1)

    def test_transport_reset_still_uses_up_the_interval(self) -> None:
        for fetch, interval_s in ((self.probe, 3600), (self.bulk, 7200)):
            with self.subTest(fetch=fetch.__name__):
                self.session.reset_mock()
                with self.assertRaisesRegex(celestrak_http.CelesTrakUnavailable, "transport failure"):
                    fetch(requests.ConnectionError("reset by peer"))
                self.now += interval_s - 1
                with self.assertRaisesRegex(celestrak_http.CelesTrakUnavailable, "not requested"):
                    fetch(response())
                self.assertEqual(self.requests_made(), 1)
                self.now += 2
                fetch(response())
                self.assertEqual(self.requests_made(), 2)

    def test_failures_leave_a_warm_cache_untouched(self) -> None:
        self.warm()
        before = self.catalog_files()
        for failure in (response(503), response(200, "<html>not a catalog</html>"), requests.Timeout("slow")):
            with self.subTest(failure=failure):
                (self.cache_dir / celestrak_http.STATE_FILE).unlink()
                self.assertEqual(self.bulk(failure, allow_stale=True), SAMPLE_GP_CSV)
                self.assertEqual(self.catalog_files(), before)
        bad_listing = response()
        bad_listing.json.return_value = []
        for failure in (response(503), bad_listing, requests.Timeout("slow")):
            with self.subTest(probe_failure=failure):
                (self.cache_dir / celestrak_http.STATE_FILE).unlink()
                self.assertEqual(
                    self.probe(failure), ingest_celestrak_update_date.parse_celestrak_mtime(OLD_MTIME)
                )
                self.assertEqual(self.catalog_files(), before)

    def test_cached_within_interval_makes_no_request(self) -> None:
        self.probe(response())
        self.bulk(response())
        self.now += 3599
        self.probe()
        self.assertEqual(self.bulk(), SAMPLE_GP_CSV)
        self.assertEqual(self.requests_made(), 2)

    def test_newer_directory_then_failed_bulk_is_not_published(self) -> None:
        for failure in (response(503), response(403), requests.ConnectionError("reset by peer")):
            with self.subTest(failure=failure):
                self.cache_dir.joinpath(celestrak_http.STATE_FILE).unlink(missing_ok=True)
                self.now = datetime(2026, 12, 29, 3, 0, tzinfo=timezone.utc).timestamp()
                for name in self.catalog_files():
                    (self.cache_dir / name).unlink()
                self.warm()
                newer = self.probe(response(mtime=NEW_MTIME))
                self.assertEqual(newer, ingest_celestrak_update_date.parse_celestrak_mtime(NEW_MTIME))
                before = self.catalog_files()

                with self.assertRaises(celestrak_http.CelesTrakUnavailable):
                    self.bulk(failure)
                # Trying again at once is refused locally, and still not published.
                with self.assertRaises(celestrak_http.CelesTrakUnavailable):
                    self.bulk(response())
                self.assertEqual(self.requests_made(), 2)
                self.assertEqual(self.bulk(allow_stale=True), SAMPLE_GP_CSV)
                self.assertEqual(self.catalog_files(), before)

    def test_failed_bulk_may_publish_a_catalog_newer_than_the_directory(self) -> None:
        self.warm()
        self.assertEqual(self.bulk(response(503)), SAMPLE_GP_CSV)

    def test_probe_holds_while_the_catalog_cannot_be_downloaded(self) -> None:
        """Otherwise a good 90-minute-old catalog would be refused for its newer timestamp."""
        self.probe(response())
        self.bulk(response())
        self.now += 5400
        self.assertEqual(
            self.probe(response(mtime=NEW_MTIME)),
            ingest_celestrak_update_date.parse_celestrak_mtime(OLD_MTIME),
        )
        self.assertEqual(self.bulk(), SAMPLE_GP_CSV)
        self.assertEqual(self.requests_made(), 2)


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

    def test_request_with_retry_retries_5xx_and_returns_last_response(self) -> None:
        mock_session = MagicMock()
        server_error = MagicMock()
        server_error.status_code = 503
        mock_session.get.return_value = server_error

        resp = ingest_core.request_with_retry(
            "get", "https://example.invalid/x", session=mock_session, backoff_seconds=0
        )

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(mock_session.get.call_count, ingest_core.RETRY_ATTEMPTS)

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


@unittest.skipUnless(TRILOGY_AVAILABLE, "pytrilogy not installed")
class TestSatelliteCelesTrakTrilogyBlend(unittest.TestCase):
    """Offline Trilogy blend tests verifying seamless GCAT satcat <-> CelesTrak GP queries."""

    def test_seamless_union_blend_across_satcat_and_celestrak_gp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            model_dir = Path(tmp) / "model"
            raw_copy = model_dir / "raw"
            pub_dir = model_dir / "published"
            shutil.copytree(RAW_DIR, raw_copy, ignore=shutil.ignore_patterns("__pycache__", "tests"))
            pub_dir.mkdir(parents=True, exist_ok=True)

            # Rewrite published parquet URLs in copied .preql files to local temp directory
            published_re = re.compile(
                r"file `https://storage\.googleapis\.com/[^`]*/([^/`]+\.parquet)`:`gcs://[^`]*`"
            )
            for preql in raw_copy.glob("*.preql"):
                text = preql.read_text(encoding="utf-8")
                new_text, count = published_re.subn(
                    lambda m: f"file `{(pub_dir / m.group(1)).as_posix()}`", text
                )
                if count:
                    preql.write_text(new_text, encoding="utf-8")

            # Materialize synthetic satcat_three.parquet covering:
            #  - 5-digit active match ('25544' ISS)
            #  - leading-zero 5-digit active match ('00900' -> NORAD 900 CalSphere 1)
            #  - historical decayed GCAT-only object ('00002' Sputnik 1)
            #  - non-numeric GCAT Satcat ('NNA')
            now_utc = datetime(2026, 12, 29, 2, 0, 0, tzinfo=timezone.utc)
            satcat_table = pa.table(
                {
                    "JCAT": pa.array(["S25544", "S00900", "S00002", "S99999"], type=pa.string()),
                    "Satcat": pa.array(["25544", "00900", "00002", "NNA"], type=pa.string()),
                    "Launch_Tag": pa.array(["1998-067", "1964-063", "1957-ALP", "2020-001"], type=pa.string()),
                    "Piece": pa.array(["1998-067A", "1964-063C", "1957-ALP 2", "2020-001A"], type=pa.string()),
                    "Type": pa.array(["P", "P", "P", "P"], type=pa.string()),
                    "Name": pa.array(["Zarya", "Dragsphere 1", "1-y ISZ", "Unnumbered Probe"], type=pa.string()),
                    "PLName": pa.array(["ISS", "CalSphere 1", "Sputnik 1", "Probe"], type=pa.string()),
                    "LDate": pa.array([None, None, None, None], type=pa.date32()),
                    "Parent": pa.array(["-", "-", "-", "-"], type=pa.string()),
                    "Primary": pa.array(["Earth", "Earth", "Earth", "Earth"], type=pa.string()),
                    "status_start_date": pa.array([None, None, None, None], type=pa.date32()),
                    "status_end_date": pa.array([None, None, None, None], type=pa.date32()),
                    "orbit_date": pa.array([None, None, None, None], type=pa.date32()),
                    "Status": pa.array(["O", "O", "R", "O"], type=pa.string()),
                    "Dest": pa.array(["-", "-", "-", "-"], type=pa.string()),
                    "Owner": pa.array(["NASA", "NRL", "OKB1", "NASA"], type=pa.string()),
                    "composed_owners": pa.array(["NASA", "NRL", "OKB1", "NASA"], type=pa.string()),
                    "State": pa.array(["US", "US", "SU", "US"], type=pa.string()),
                    "Manufacturer": pa.array(["KRUN", "NRL", "OKB1", "NASA"], type=pa.string()),
                    "composed_manufacturers": pa.array(["KRUN", "NRL", "OKB1", "NASA"], type=pa.string()),
                    "Bus": pa.array(["FGB", "Sphere", "PS-1", "-"], type=pa.string()),
                    "Motor": pa.array(["-", "-", "-", "-"], type=pa.string()),
                    "Mass": pa.array([20000.0, 1.0, 83.6, 50.0], type=pa.float64()),
                    "DryMass": pa.array([19323.0, 1.0, 83.6, 40.0], type=pa.float64()),
                    "TotMass": pa.array([20000.0, 1.0, 83.6, 50.0], type=pa.float64()),
                    "Length": pa.array([12.6, 0.36, 0.58, 1.0], type=pa.float64()),
                    "Diameter": pa.array([4.1, 0.36, 0.58, 1.0], type=pa.float64()),
                    "Span": pa.array([24.4, 0.36, 2.4, 1.0], type=pa.float64()),
                    "Shape": pa.array(["Cyl", "Sph", "Sph", "Box"], type=pa.string()),
                    "Perigee": pa.array([400, 950, 214, 500], type=pa.int64()),
                    "Apogee": pa.array([410.0, 990.0, 938.0, 510.0], type=pa.float64()),
                    "Inc": pa.array([51.6, 90.2, 65.1, 45.0], type=pa.float64()),
                    "OpOrbit": pa.array(["LLEO/I", "LEO/P", "LEO/I", "LEO/I"], type=pa.string()),
                    "OQUAL": pa.array(["-", "-", "-", "-"], type=pa.string()),
                    "AltNames": pa.array(["-", "-", "-", "-"], type=pa.string()),
                    "data_update_date": pa.array([now_utc] * 4, type=pa.timestamp("us", tz="UTC")),
                }
            )
            pq.write_table(satcat_table, pub_dir / "satcat_three.parquet")

            # Materialize synthetic celestrak_gp.parquet covering:
            #  - 25544 (ISS match)
            #  - 900 (leading-zero '00900' match!)
            #  - 101844 (6-digit active satellite NOT yet in GCAT)
            gp_csv = "\n".join(
                [
                    "OBJECT_NAME,OBJECT_ID,EPOCH,MEAN_MOTION,ECCENTRICITY,INCLINATION,RA_OF_ASC_NODE,ARG_OF_PERICENTER,MEAN_ANOMALY,EPHEMERIS_TYPE,CLASSIFICATION_TYPE,NORAD_CAT_ID,ELEMENT_SET_NO,REV_AT_EPOCH,BSTAR,MEAN_MOTION_DOT,MEAN_MOTION_DDOT",
                    "CALSPHERE 1,1964-063C,2026-12-29T01:00:00.000000,13.76000000,0.0025000,90.2200,40.0,10.0,20.0,0,U,900,999,12000,0.0001,0,0",
                    "ISS (ZARYA),1998-067A,2026-12-29T01:12:34.567890,15.49500000,0.0005123,51.6412,123.4567,45.6789,314.1592,0,U,25544,999,54321,0.0001234,0.0000456,0",
                    "SENTINEL-NEXT,2026-188A,2026-12-29T02:00:00.000000,14.57100000,0.0001500,98.1800,210.5000,89.5000,270.5000,0,U,101844,999,120,0.0000210,0.0000012,0",
                ]
            )
            gp_table = ingest_celestrak_gp.parse_celestrak_gp_csv(gp_csv)
            gp_table = gp_table.append_column(
                "celestrak_gp_updated_through",
                pa.array([now_utc] * gp_table.num_rows, type=pa.timestamp("us", tz="UTC")),
            )
            pq.write_table(gp_table, pub_dir / "celestrak_gp.parquet")

            def run_preql(query: str) -> list[tuple]:
                env = Environment(working_path=model_dir)
                executor = Dialects.DUCK_DB.default_executor(
                    environment=env,
                    working_path=model_dir,
                    conf=DuckDBConfig(enable_gcs=False, enable_python_datasources=False),
                )
                return executor.execute_text(query)[-1].fetchall()

            # 1. Full union blend returns ALL GCAT rows (including leading-zero '00900' -> 900,
            #    historical decayed 'S00002', non-numeric 'NNA') PLUS GP-only 6-digit 101844
            rows = run_preql(
                """
                import raw.satellite;
                select jcat, satcat, norad_cat_id, name, gp.object_name, gp.orbit_regime
                order by norad_cat_id asc;
                """
            )
            self.assertEqual(len(rows), 5)
            by_jcat = {r[0]: r for r in rows if r[0] is not None}
            gp_only = [r for r in rows if r[0] is None]
            self.assertEqual(set(by_jcat), {"S00002", "S00900", "S25544", "S99999"})
            self.assertEqual(by_jcat["S00900"][2], 900)
            self.assertEqual(by_jcat["S00900"][4], "CALSPHERE 1")
            self.assertEqual(by_jcat["S25544"][4], "ISS (ZARYA)")
            self.assertEqual(by_jcat["S25544"][5], "LEO")
            self.assertIsNone(by_jcat["S00002"][4])  # decayed, not in active GP
            self.assertIsNone(by_jcat["S99999"][2])  # NNA -> NULL norad_cat_id
            self.assertIsNone(by_jcat["S99999"][4])
            self.assertEqual(len(gp_only), 1)
            self.assertEqual(gp_only[0][2], 101844)
            self.assertEqual(gp_only[0][4], "SENTINEL-NEXT")
            self.assertEqual(gp_only[0][5], "SSO")

            # 2. GP -> GCAT filtered lookup preserves 6-digit 100000+ active satellites absent from GCAT
            gp_rows = run_preql(
                """
                import raw.satellite;
                where gp.norad_cat_id >= 100000
                select gp.norad_cat_id, gp.object_name, gp.orbit_regime, jcat, name;
                """
            )
            self.assertEqual(len(gp_rows), 1)
            self.assertEqual(gp_rows[0][0], 101844)
            self.assertEqual(gp_rows[0][1], "SENTINEL-NEXT")
            self.assertEqual(gp_rows[0][2], "SSO")
            self.assertIsNone(gp_rows[0][3])

            # 3. GCAT -> GP filtered lookup preserves decayed historical object with NULL GP
            hist_rows = run_preql(
                """
                import raw.satellite;
                where jcat = 'S00002'
                select jcat, name, status, gp.object_name, gp.perigee_km;
                """
            )
            self.assertEqual(hist_rows, [("S00002", "1-y ISZ", "R", None, None)])

            # 4. Blended cross-model aggregation across GP orbit regimes & GCAT catalog
            agg = run_preql(
                """
                import raw.satellite;
                where gp.orbit_regime is not null
                select gp.orbit_regime, count(jcat) as gcat_matched, gp.active_tracked_satellites
                order by gp.orbit_regime asc;
                """
            )
            self.assertEqual(agg, [("LEO", 2, 2), ("SSO", 0, 1)])


if __name__ == "__main__":
    unittest.main()
