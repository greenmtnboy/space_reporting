"""Unit tests for GCAT Worlds, Lander/Deep Space, and NASA JPL SBDB ingestors."""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

RAW_DIR = Path(__file__).resolve().parents[1]
if str(RAW_DIR) not in sys.path:
    sys.path.insert(0, str(RAW_DIR))

import pyarrow as pa

import ingest_satcat
import ingest_sbdb
import ingest_worlds


class TestSatcatIngest(unittest.TestCase):
    def test_reserved_catalog_numbers_are_dropped(self) -> None:
        table = pa.table(
            {
                "JCAT": ["S00001", "S69475", "S69476"],
                "Launch_Tag": ["1957 ALP", "-", "-"],
                "Name": ["Sputnik", "-", "Unidentified"],
                "Mass": [7790.0, None, None],
            }
        )
        kept = ingest_satcat.drop_reserved_rows(table)
        self.assertEqual(kept.column("JCAT").to_pylist(), ["S00001", "S69476"])


class TestWorldsIngest(unittest.TestCase):
    def test_parse_gcat_scaled(self) -> None:
        self.assertIsNone(ingest_worlds.parse_gcat_scaled("-"))
        self.assertIsNone(ingest_worlds.parse_gcat_scaled("?"))
        self.assertAlmostEqual(ingest_worlds.parse_gcat_scaled("5972.1684M"), 5972.1684e6)
        self.assertAlmostEqual(ingest_worlds.parse_gcat_scaled("149.5979M"), 149.5979e6)
        self.assertAlmostEqual(ingest_worlds.parse_gcat_scaled("11.8576yr", allow_yr=True), 11.8576 * 365.25)
        self.assertAlmostEqual(ingest_worlds.parse_gcat_scaled("740?"), 740.0)

    def test_extract_jpl_spk_id(self) -> None:
        self.assertEqual(ingest_worlds.extract_jpl_spk_id("010", "JPL 0"), 10)
        self.assertEqual(ingest_worlds.extract_jpl_spk_id("399", "JPL 13"), 399)
        self.assertEqual(ingest_worlds.extract_jpl_spk_id("004", "JPL 499"), 499)
        self.assertEqual(ingest_worlds.extract_jpl_spk_id("(1)", "-"), 20_000_001)
        self.assertEqual(ingest_worlds.extract_jpl_spk_id("(101955)", "-"), 20_101_955)
        self.assertIsNone(ingest_worlds.extract_jpl_spk_id("SEL1", "-"))

    def test_parse_worlds_tsv_rows(self) -> None:
        sample = "\n".join(
            [
                "#IDT\tIDName\tName\tAltName\tRadius\tPolarRadius\tMass\tSemiMajorAxis\tPeriapsis\tEcc\tInc\tNode\tPeri\tM\tEpoch\tRotPeriod\tOrbPeriod\tEphemeris\tWType\tPrimary",
                "P\t399\tEarth\tSol III\t6378.135\t6356.752\t5972.1684M\t149.5979M\t147.0996M\t0.0167\t0.0\t-\t-\t-\t-\t0.9973\t365.25\tJPL 13\tP\tEMB",
                "P\t004\tMars\tSol IV\t3397.52\t3376.2\t641.6909M\t227.939M\t206.6413M\t0.0934\t1.85\t-\t-\t-\t-\t1.0260\t686.962\tJPL 499\tP\t-",
            ]
        ).encode("utf-8")
        table = ingest_worlds.parse_worlds_tsv(io.BytesIO(sample))
        self.assertEqual(table.num_rows, 2)
        rows = table.to_pylist()
        self.assertEqual(rows[0]["Name"], "Earth")
        self.assertAlmostEqual(rows[0]["MassKg"], 5.9721684e24, places=15)
        self.assertEqual(rows[0]["JplSpkId"], 399)
        self.assertEqual(rows[1]["JplSpkId"], 499)

    def test_parse_worlds_tsv_includes_supplemental_amalthea_without_duplicates(self) -> None:
        sample = "\n".join(
            [
                "#IDT\tIDName\tName\tAltName\tRadius\tPolarRadius\tMass\tSemiMajorAxis\tPeriapsis\tEcc\tInc\tNode\tPeri\tM\tEpoch\tRotPeriod\tOrbPeriod\tEphemeris\tWType\tPrimary",
                "P\t501\tIo\tJupiter I\t1830\t1815\t89.213M\t422000\t420312\t0.004\t0.04\t-\t-\t-\t-\t1.7691\t1.7691\tJPL 501\tW\tJupiter",
            ]
        ).encode("utf-8")
        table = ingest_worlds.parse_worlds_tsv(io.BytesIO(sample), include_supplemental=True)
        rows_by_id = {r["IDName"]: r for r in table.to_pylist()}
        for expected_id in ("505", "506", "507", "508", "509", "510", "511", "512", "513", "514", "515", "516"):
            self.assertIn(expected_id, rows_by_id)
            self.assertEqual(rows_by_id[expected_id]["Primary"], "Jupiter")
            self.assertEqual(rows_by_id[expected_id]["WType"], "M")
        amalthea = rows_by_id["505"]
        self.assertEqual(amalthea["Name"], "Amalthea")
        self.assertEqual(amalthea["AltName"], "Jupiter V")
        self.assertEqual(amalthea["JplSpkId"], 505)
        self.assertAlmostEqual(amalthea["RadiusKm"], 83.5)
        self.assertEqual(rows_by_id["506"]["Name"], "Himalia")
        self.assertEqual(rows_by_id["514"]["Name"], "Thebe")
        self.assertEqual(rows_by_id["516"]["Name"], "Metis")

        # If upstream worlds.tsv already includes 505 Amalthea, do not duplicate it
        sample_with_505 = (
            sample.decode("utf-8")
            + "\nP\t505\tAmalthea\tJupiter V\t83.5\t64.0\t2466\t181400\t180856\t0.003\t0.4\t-\t-\t-\t-\t0.4982\t0.4982\tJPL 505\tM\tJupiter"
        ).encode("utf-8")
        dedup_table = ingest_worlds.parse_worlds_tsv(io.BytesIO(sample_with_505), include_supplemental=True)
        self.assertEqual(sum(1 for r in dedup_table.to_pylist() if r["IDName"] == "505"), 1)


class TestSbdbIngest(unittest.TestCase):
    def test_classify_asteroid_orbit(self) -> None:
        # Ceres (MBA)
        self.assertEqual(ingest_sbdb.classify_asteroid_orbit(2.766, 0.0797, 2.545, 2.986), "MBA")
        # Apophis-like Aten (a < 1, ad > 0.983)
        self.assertEqual(ingest_sbdb.classify_asteroid_orbit(0.922, 0.191, 0.746, 1.098), "ATE")
        # Apollo (a >= 1, q < 1.017)
        self.assertEqual(ingest_sbdb.classify_asteroid_orbit(1.126, 0.204, 0.896, 1.356), "APO")
        # Amor (1.017 <= q <= 1.3)
        self.assertEqual(ingest_sbdb.classify_asteroid_orbit(1.458, 0.223, 1.133, 1.783), "AMO")
        # Jupiter Trojan
        self.assertEqual(ingest_sbdb.classify_asteroid_orbit(5.20, 0.08, 4.78, 5.62), "TJN")
        # Trans-Neptunian Object
        self.assertEqual(ingest_sbdb.classify_asteroid_orbit(39.48, 0.249, 29.65, 49.31), "TNO")

    def test_parse_numbered_and_enrichment(self) -> None:
        lines = [
            " Num   Name              Epoch      a          e        i         w        Node        M         H     G   Ref",
            "------ ----------------- ----- ---------- ---------- --------- --------- --------- ----------- ----- ----- ----------",
            "     1 Ceres             61200  2.7655526 0.07969230  10.58803  73.29421  80.24863 274.4193464  3.34  0.12 JPL 48",
        ]
        recs = ingest_sbdb.parse_numbered_lines(lines)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["spkid"], 20_000_001)
        self.assertEqual(recs[0]["pdes"], "1")
        self.assertEqual(recs[0]["orbit_class"], "MBA")
        self.assertFalse(recs[0]["neo"])

        fields = [
            "spkid", "pdes", "full_name", "name", "neo", "pha", "H", "diameter", "albedo",
            "rot_per", "spec_B", "spec_T", "class", "moid", "first_obs", "last_obs",
            "n_obs_used", "condition_code",
        ]
        api_rows = [
            [20000001, "1", "1 Ceres (A801 AA)", "Ceres", "N", "N", "3.34", "939.4", "0.090",
             "9.074170", "C", "G", "MBA", "1.58", "1995-01-05", "2021-01-28", 1075, "0"]
        ]
        ingest_sbdb.apply_asteroid_enrichment(recs, fields, api_rows)
        self.assertAlmostEqual(recs[0]["diameter_km"], 939.4)
        self.assertEqual(recs[0]["spec_smass"], "C")
        self.assertEqual(recs[0]["spec_tholen"], "G")

        table = ingest_sbdb.records_to_table(recs)
        self.assertEqual(table.num_rows, 1)
        self.assertEqual(table.schema, ingest_sbdb.SBDB_SCHEMA)

    def test_parse_unnumbered(self) -> None:
        lines = [
            "Designation   Epoch      a           e        i         w        Node        M         H    G   Ref",
            "------------- ----- ----------- ---------- --------- --------- --------- ----------- ----- ---- ----------",
            "  1927 LA     25051   3.3440715 0.33361825  17.63150 341.10952 191.71742  45.7201688 11.00 0.15 JPL 11",
        ]
        recs = ingest_sbdb.parse_unnumbered_lines(lines)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["pdes"], "1927 LA")
        self.assertFalse(recs[0]["is_numbered"])
        self.assertEqual(recs[0]["orbit_class"], "OMB")


if __name__ == "__main__":
    unittest.main()
