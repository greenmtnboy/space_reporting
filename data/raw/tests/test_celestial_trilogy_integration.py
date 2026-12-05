"""Trilogy integration tests against the materialized GCS Parquet datasources.

Executes real Trilogy queries (with `enable_python_datasources=False` so every
query MUST be served by the published GCS Parquets rather than local ingest
scripts) across:
  - raw/worlds.preql
  - raw/deep_space.preql
  - raw/small_bodies.preql
  - raw/damit.preql
  - raw/celestial_bodies.preql (unified consumer-facing solar-system model)

Run with:
    python -m unittest data/raw/tests/test_celestial_trilogy_integration.py -v
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from trilogy import Dialects, Environment
from trilogy.dialect.config import DuckDBConfig

RAW_DIR = Path(__file__).resolve().parents[1]
SKIP_LIVE = os.environ.get("SKIP_LIVE_TRILOGY_TESTS") == "1"


def run_preql(query: str) -> list[tuple]:
    env = Environment(working_path=RAW_DIR)
    executor = Dialects.DUCK_DB.default_executor(
        environment=env,
        working_path=RAW_DIR,
        conf=DuckDBConfig(enable_gcs=False, enable_python_datasources=False),
    )
    results = executor.execute_text(query)
    return results[-1].fetchall()


@unittest.skipIf(SKIP_LIVE, "SKIP_LIVE_TRILOGY_TESTS=1")
class TestCelestialTrilogyIntegration(unittest.TestCase):
    def test_worlds_planets_and_crosswalk(self) -> None:
        rows = run_preql(
            """
            import worlds;
            where world_type = 'P'
            select
                id_name,
                name,
                world_type_label,
                radius_km,
                mass_kg,
                jpl_spk_id
            order by name asc;
            """
        )
        names = {r[1] for r in rows}
        expected_planets = {
            "Mercury",
            "Venus",
            "Earth",
            "Mars",
            "Jupiter",
            "Saturn",
            "Uranus",
            "Neptune",
        }
        self.assertEqual(names, expected_planets)
        by_name = {r[1]: r for r in rows}
        self.assertEqual(by_name["Earth"][2], "Planet")
        self.assertAlmostEqual(by_name["Earth"][3], 6378.135, places=1)
        self.assertGreater(by_name["Earth"][4], 5.9e24)
        self.assertEqual(by_name["Earth"][5], 399)
        self.assertEqual(by_name["Mars"][5], 499)

    def test_worlds_ceres_spk_id(self) -> None:
        rows = run_preql(
            """
            import worlds;
            where name = 'Ceres'
            select id_name, name, jpl_spk_id, radius_km;
            """
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][2], 20_000_001)

    def test_deep_space_and_landers(self) -> None:
        deep_rows = run_preql(
            """
            import deep_space;
            select count(deep_jcat) as total_deep;
            """
        )
        self.assertGreaterEqual(deep_rows[0][0], 1_200)

        lander_rows = run_preql(
            """
            import deep_space;
            where world is not null
            select
                world,
                count(lander_jcat) as landings
            order by landings desc
            limit 10;
            """
        )
        by_world = {r[0]: r[1] for r in lander_rows}
        self.assertGreater(by_world.get("Luna", 0), 100)
        self.assertGreater(by_world.get("Mars", 0), 20)
        self.assertGreater(by_world.get("Venus", 0), 10)

        # Verify multi-touchdown missions survive composite grain (lander_jcat, land_datetime)
        philae_rows = run_preql(
            """
            import deep_space;
            where lander_jcat = 'D00828'
            select lander_jcat, land_datetime, landing_site
            order by land_datetime asc;
            """
        )
        self.assertEqual(len(philae_rows), 2)

    def test_small_bodies_aggregates_and_landmarks(self) -> None:
        totals = run_preql(
            """
            import small_bodies;
            select
                kind_label,
                small_body_count
            order by small_body_count desc;
            """
        )
        by_kind = {r[0]: r[1] for r in totals}
        self.assertGreaterEqual(by_kind.get("Asteroid", 0), 1_500_000)
        self.assertGreaterEqual(by_kind.get("Comet", 0), 3_500)

        neo_pha = run_preql(
            """
            import small_bodies;
            where neo = true
            select
                pha,
                small_body_count
            order by small_body_count desc;
            """
        )
        by_pha = {bool(r[0]): r[1] for r in neo_pha}
        self.assertGreater(by_pha.get(False, 0), 35_000)
        self.assertGreater(by_pha.get(True, 0), 2_000)

        ceres = run_preql(
            """
            import small_bodies;
            where spkid = 20000001
            select
                pdes,
                name,
                orbit_class_label,
                diameter_km,
                albedo,
                spec_smass
            limit 5;
            """
        )
        self.assertEqual(len(ceres), 1)
        self.assertEqual(ceres[0][0], "1")
        self.assertEqual(ceres[0][1], "Ceres")
        self.assertEqual(ceres[0][2], "Main Belt Asteroid")
        self.assertAlmostEqual(ceres[0][3], 939.4, places=0)

        halley = run_preql(
            """
            import small_bodies;
            where pdes = '1P'
            select pdes, name, kind_label, orbit_class_label, eccentricity;
            """
        )
        self.assertEqual(len(halley), 1)
        self.assertEqual(halley[0][1], "Halley")
        self.assertEqual(halley[0][2], "Comet")

    def test_damit_models_catalog(self) -> None:
        rows = run_preql(
            """
            import damit;
            select damit_model_count;
            """
        )
        self.assertGreaterEqual(rows[0][0], 450)

        irene = run_preql(
            """
            import damit;
            where spkid = 20000014
            select spkid, asteroid_number, name, nonconvex, spin_period_h, spin_lambda_deg;
            """
        )
        self.assertEqual(len(irene), 1)
        self.assertEqual(irene[0][1], 14)
        self.assertEqual(irene[0][2], "Irene")
        self.assertTrue(irene[0][3])
        self.assertAlmostEqual(irene[0][4], 15.03, places=1)

    def test_unified_celestial_bodies_consumer_model(self) -> None:
        # Unified totals across GCAT Worlds + JPL SBDB + DAMIT in ONE consumer model
        totals = run_preql(
            """
            import celestial_bodies;
            select
                category,
                body_count
            order by body_count desc;
            """
        )
        by_cat = {r[0]: r[1] for r in totals}
        self.assertGreaterEqual(by_cat.get("Asteroid", 0), 1_500_000)
        self.assertGreaterEqual(by_cat.get("Comet", 0), 3_500)
        self.assertEqual(by_cat.get("Planet", 0), 8)
        self.assertEqual(by_cat.get("Star", 0), 1)

        # 14 Irene merges JPL SBDB orbital/physical data + DAMIT 3D shape/spin seamlessly
        irene = run_preql(
            """
            import celestial_bodies;
            where spkid = 20000014
            select
                name,
                category,
                orbit_class_label,
                diameter_km,
                semi_major_axis_au,
                rot_period_hours,
                has_3d_model,
                in_sbdb,
                in_damit,
                nonconvex
            limit 5;
            """
        )
        self.assertEqual(len(irene), 1)
        self.assertEqual(irene[0][0], "14 Irene")
        self.assertEqual(irene[0][1], "Asteroid")
        self.assertEqual(irene[0][2], "Main Belt Asteroid")
        self.assertGreater(irene[0][3], 100)  # ~152 km diameter from JPL SBDB
        self.assertAlmostEqual(irene[0][4], 2.59, places=1)
        self.assertAlmostEqual(irene[0][5], 15.03, places=1)
        self.assertTrue(irene[0][6])
        self.assertTrue(irene[0][7])
        self.assertTrue(irene[0][8])
        self.assertTrue(irene[0][9])

        # Luna's NAIF SPK-ID collision with Sun (10) is normalized to 301
        luna = run_preql(
            """
            import celestial_bodies;
            where name = 'Luna'
            select name, category, spkid, primary_body, lander_count;
            """
        )
        self.assertEqual(len(luna), 1)
        self.assertEqual(luna[0][1], "Moon")
        self.assertEqual(luna[0][2], 301)
        self.assertEqual(luna[0][3], "Earth")
        self.assertGreater(luna[0][4], 100)

        # Join unified celestial_bodies <-> Landercat for planetary landing rollups
        world_landers = run_preql(
            """
            import celestial_bodies;
            where name is not null and deep_space.lander_jcat is not null
            select
                name,
                category,
                count(deep_space.lander_jcat) as landings
            order by landings desc
            limit 10;
            """
        )
        by_world = {r[0]: r[2] for r in world_landers}
        self.assertGreater(by_world.get("Luna", 0), 100)
        self.assertGreater(by_world.get("Mars", 0), 20)
        self.assertGreater(by_world.get("Venus", 0), 10)

    def test_literary_references_and_celestial_join(self) -> None:
        counts = run_preql(
            """
            import literary_references;
            select book_count, total_mentions;
            """
        )
        self.assertGreaterEqual(counts[0][0], 400)
        self.assertGreaterEqual(counts[0][1], 10_000)

        # Verify Phobos literary references join directly onto unified celestial_bodies!
        phobos_books = run_preql(
            """
            import literary_references;
            where body.name = 'Phobos' and relationship = 'featured'
            select
                title,
                author,
                pub_year,
                mention_count,
                body.category,
                body.primary_body
            order by mention_count desc
            limit 10;
            """
        )
        titles = {r[0] for r in phobos_books}
        self.assertGreaterEqual(len(phobos_books), 5)
        self.assertIn("Sands of Mars", titles)
        for row in phobos_books:
            self.assertEqual(row[4], "Moon")
            self.assertEqual(row[5], "Mars")


if __name__ == "__main__":
    unittest.main()
