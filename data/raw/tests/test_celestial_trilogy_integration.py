"""Trilogy integration tests against the materialized GCS Parquet datasources.

Executes real Trilogy queries (with `enable_python_datasources=False` so every
query MUST be served by the published GCS Parquets rather than local ingest
scripts) across:
  - raw/worlds.preql
  - raw/deep_space.preql
  - raw/small_bodies.preql
  - raw/celestial_bodies.preql (cross-model joins)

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

    def test_unified_celestial_bodies_cross_joins(self) -> None:
        # Join GCAT Worlds <-> JPL SBDB via jpl_spk_id -> spkid
        overlap = run_preql(
            """
            import celestial_bodies;
            where world.jpl_spk_id is not null and sbdb.pdes is not null
            select
                world.name,
                world.jpl_spk_id,
                sbdb.pdes,
                sbdb.orbit_class,
                sbdb.diameter_km
            order by sbdb.diameter_km desc
            limit 10;
            """
        )
        overlap_names = {r[0] for r in overlap}
        self.assertGreaterEqual(len(overlap), 5)
        self.assertIn("Ceres", overlap_names)

        # Join GCAT Worlds <-> Landercat for the upcoming Planets view
        world_landers = run_preql(
            """
            import celestial_bodies;
            where world.name is not null and deep_space.lander_jcat is not null
            select
                world.name,
                world.world_type_label,
                count(deep_space.lander_jcat) as lander_count
            order by lander_count desc
            limit 10;
            """
        )
        by_world = {r[0]: r[2] for r in world_landers}
        self.assertGreater(by_world.get("Luna", 0), 100)
        self.assertGreater(by_world.get("Mars", 0), 20)


if __name__ == "__main__":
    unittest.main()
