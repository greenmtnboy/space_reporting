"""Regression tests for GCAT/SBDB comet unification and visited-world alias matching."""

from __future__ import annotations

from datetime import date, datetime, timezone
import bz2
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

DATA_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DATA_DIR / "raw"))
sys.path.insert(0, str(DATA_DIR / "website"))

from celestial_feeds import (  # noqa: E402
    NOTABLE_SBDB_PDES,
    body_world_keys,
    collect_literary_references,
    collect_planets_and_small_bodies,
    normalize_world_alias,
)
from ingest_celestial_bodies import build_celestial_bodies_table  # noqa: E402
from literary_core import (  # noqa: E402
    MODERN_SF_SUPPLEMENT,
    STRICT_PARENT_CORE,
    TARGETS as LITERARY_TARGETS,
    _analyze_volume,
    _dedup_key,
    _dedup_keys,
    classify_work_type,
    clean_author_display,
    load_first_editions,
    load_literary_provenance,
    load_post45_hathitrust_sf,
    load_sf_baseline,
    load_supplemental_books,
)


def _slugify(raw: str, used: set[str], fallback: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (raw or "").lower()).strip("-") or fallback
    cand = base
    n = 2
    while cand in used:
        cand = f"{base}-{n}"
        n += 1
    used.add(cand)
    return cand


def _write_fixture_parquets(root: Path) -> None:
    worlds = pa.table(
        {
            "id_name": ["399", "301", "67P/", "9P/"],
            "name": ["Earth", "Luna", "Churyumov-Gerasimenko", "Tempel 1"],
            "alt_name": ["Sol III", "Moon", "Sol 67P/", "Sol 9P/"],
            "id_type": ["P", "M", "CP", "CP"],
            "world_type": ["P", "M", "CP", "CP"],
            "primary_body": ["Sol", "Earth", "Sol", "Sol"],
            "radius_km": [6371.0, 1737.4, 2.0, 3.0],
            "polar_radius_km": [6356.8, 1736.0, None, None],
            "mass_kg": [5.972e24, 7.342e22, 9.98e12, 7.2e13],
            "semi_major_axis_km": [149_597_870.7, 384_400.0, None, None],
            "periapsis_km": [147_095_000.0, 362_600.0, None, None],
            "eccentricity": [0.0167, 0.0549, 0.641, 0.517],
            "inclination_deg": [0.0, 5.145, 7.04, 10.53],
            "rot_period_days": [1.0, 27.32, 0.517, 1.7],
            "orb_period_days": [365.25, 27.32, 2351.0, 2015.0],
            "ephemeris": ["DE440", "DE440", None, None],
            "jpl_spk_id": pa.array([399, 10, None, None], type=pa.int64()),
        }
    )
    pq.write_table(worlds, root / "worlds.parquet")

    sbdb = pa.table(
        {
            "spkid": pa.array([1000012, 1000093], type=pa.int64()),
            "pdes": ["67P", "9P"],
            "name": ["Churyumov-Gerasimenko", "Tempel"],
            "full_name": ["67P/Churyumov-Gerasimenko", "9P/Tempel 1"],
            "kind": ["c", "c"],
            "is_numbered": [True, True],
            "orbit_class": ["JFc", "JFc"],
            "neo": [False, False],
            "pha": [False, False],
            "semi_major_axis_au": [3.463, 3.124],
            "eccentricity": [0.641, 0.517],
            "inclination_deg": [7.04, 10.53],
            "perihelion_au": [1.243, 1.506],
            "aphelion_au": [5.683, 4.742],
            "period_years": [6.44, 5.52],
            "h_mag": [11.35, 11.2],
            "diameter_km": [4.0, 6.0],
            "albedo": [0.06, 0.04],
            "rot_period_h": [12.4, 40.7],
            "spec_smass": pa.array([None, None], type=pa.string()),
            "spec_tholen": pa.array([None, None], type=pa.string()),
            "moid_au": [0.05, 0.49],
            "first_obs": ["1969-09-11", "1867-04-03"],
            "last_obs": ["2025-01-01", "2025-01-01"],
            "n_obs_used": pa.array([5000, 4500], type=pa.int64()),
        }
    )
    pq.write_table(sbdb, root / "small_bodies.parquet")

    landercat = pa.table(
        {
            "lander_jcat": ["S00001", "D00828", "D00828", "D00826", "D00838"],
            "land_datetime": [
                "1969-07-20",
                "2014-11-12",
                "2014-11-12",
                "2016-09-30",
                "2005-07-04",
            ],
            "lander_name": ["Eagle", "Philae", "Philae", "Rosetta", "DI Impactor"],
            "lander_owner": ["NASA", "ESA", "ESA", "ESA", "NASA"],
            "lander_state": ["US", "I-ESA", "I-ESA", "I-ESA", "US"],
            "world": ["Luna", "67P/", "67P/", "67P/", "9P/Tempel 1"],
            "longitude": [23.47, 0.0, 0.0, 0.0, 0.0],
            "latitude": [0.67, 0.0, 0.0, 0.0, 0.0],
            "lander_type": ["L", "LI", "LI", "LO", "I"],
            "lander_status": ["R", "D", "D", "D", "D"],
            "lander_launch_date": [
                date(1969, 7, 16),
                date(2004, 3, 2),
                date(2004, 3, 2),
                date(2004, 3, 2),
                date(2005, 1, 12),
            ],
            "land_date": [
                date(1969, 7, 20),
                date(2014, 11, 12),
                date(2014, 11, 12),
                date(2016, 9, 30),
                date(2005, 7, 4),
            ],
            "off_date": [None, None, None, None, None],
            "duration_days": [0.9, 2.5, 2.5, 0.0, 0.0],
            "landing_site": ["Mare Tranquillitatis", "Agilkia", "Abydos", "Ma'at", None],
            "comment": [
                "Apollo 11",
                "Landed on comet 67P, bounced",
                "Landed on comet 67P",
                "Descent to 67P at end of mission",
                "Comet impact experiment",
            ],
        }
    )
    pq.write_table(landercat, root / "landercat.parquet")

    deepcat = pa.table(
        {
            "deep_jcat": pa.array(["D00826"], type=pa.string()),
            "name": pa.array(["Rosetta"], type=pa.string()),
            "launch_date": pa.array([date(2004, 3, 2)]),
            "primary_body": pa.array(["Sun"], type=pa.string()),
            "dest": pa.array(["67P/"], type=pa.string()),
            "status": pa.array(["D"], type=pa.string()),
            "owner": pa.array(["ESA"], type=pa.string()),
            "state": pa.array(["I-ESA"], type=pa.string()),
            "mass": pa.array([2900.0], type=pa.float64()),
            "op_orbit": pa.array(["HCO"], type=pa.string()),
            "type": pa.array(["P"], type=pa.string()),
        }
    )
    pq.write_table(deepcat, root / "deepcat.parquet")


def _empty_damit() -> pa.Table:
    return pa.table(
        {
            "spkid": pa.array([], type=pa.int64()),
            "asteroid_number": pa.array([], type=pa.int64()),
            "name": pa.array([], type=pa.string()),
            "designation": pa.array([], type=pa.string()),
            "damit_asteroid_id": pa.array([], type=pa.int64()),
            "damit_model_id": pa.array([], type=pa.int64()),
            "nonconvex": pa.array([], type=pa.bool_()),
            "axis_b_ratio": pa.array([], type=pa.float64()),
            "axis_c_ratio": pa.array([], type=pa.float64()),
            "spin_lambda_deg": pa.array([], type=pa.float64()),
            "spin_beta_deg": pa.array([], type=pa.float64()),
            "spin_period_h": pa.array([], type=pa.float64()),
            "glb_url": pa.array([], type=pa.string()),
            "plate_url": pa.array([], type=pa.string()),
            "shape_references": pa.array([], type=pa.string()),
        }
    )


def _empty_planet_meshes() -> pa.Table:
    return pa.table(
        {
            "name_lower": pa.array([], type=pa.string()),
            "planet_glb_url": pa.array([], type=pa.string()),
            "planet_plate_url": pa.array([], type=pa.string()),
            "planet_shape_source": pa.array([], type=pa.string()),
            "has_rings": pa.array([], type=pa.bool_()),
        }
    )


class VisitedCometAliasRegressionTest(unittest.TestCase):
    def test_normalize_world_alias_handles_gcat_comet_forms(self):
        self.assertEqual(normalize_world_alias("67P/"), "cp:67P")
        self.assertEqual(normalize_world_alias("67P/Churyumov-Gerasimenko"), "cp:67P")
        self.assertEqual(normalize_world_alias("67P"), "cp:67P")
        self.assertEqual(normalize_world_alias("9P/Tempel 1"), "cp:9P")
        self.assertEqual(normalize_world_alias("9P/"), "cp:9P")
        self.assertEqual(normalize_world_alias("Luna"), "name:luna")
        self.assertEqual(normalize_world_alias("Ryugu"), "name:ryugu")
        self.assertIsNone(normalize_world_alias("-"))
        self.assertIsNone(normalize_world_alias(None))

        keys = body_world_keys(
            "Churyumov-Gerasimenko",
            gcat_id="67P/",
            pdes="67P",
            full_name="67P/Churyumov-Gerasimenko",
        )
        self.assertEqual(keys, ["name:churyumov-gerasimenko", "cp:67P"])

    def test_67p_and_tempel_1_unify_and_recover_all_landers(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_fixture_parquets(root)

            cb_table = build_celestial_bodies_table(
                parquet_base=root.as_posix(),
                damit_table=_empty_damit(),
                planet_meshes_table=_empty_planet_meshes(),
            )
            cb_table = cb_table.append_column(
                "celestial_updated_through",
                pa.array(
                    [datetime(2026, 12, 5, tzinfo=timezone.utc)] * cb_table.num_rows,
                    type=pa.timestamp("us", tz="UTC"),
                ),
            )

            # Both periodic comets must unify 1-to-1 (no duplicate sbdb:67P / sbdb:9P rows)
            rows_by_pdes = {
                row["pdes"]: row
                for row in cb_table.to_pylist()
                if row["pdes"] is not None
            }
            self.assertEqual(cb_table.num_rows, 4)
            self.assertEqual(rows_by_pdes["67P"]["body_id"], "gcat:67P/:Churyumov-Gerasimenko")
            self.assertTrue(rows_by_pdes["67P"]["in_gcat"])
            self.assertTrue(rows_by_pdes["67P"]["in_sbdb"])
            self.assertEqual(rows_by_pdes["67P"]["lander_count"], 3)
            self.assertEqual(rows_by_pdes["67P"]["deep_space_count"], 1)

            self.assertEqual(rows_by_pdes["9P"]["body_id"], "gcat:9P/:Tempel 1")
            self.assertEqual(rows_by_pdes["9P"]["name"], "Tempel 1")
            self.assertTrue(rows_by_pdes["9P"]["in_gcat"])
            self.assertTrue(rows_by_pdes["9P"]["in_sbdb"])
            self.assertEqual(rows_by_pdes["9P"]["lander_count"], 1)

            # Run the website feed publisher over the unified table + Landercat + Deepcat
            con = duckdb.connect()
            con.register("celestial_bodies", cb_table)
            con.execute(f"CREATE VIEW landercat AS SELECT * FROM read_parquet('{(root / 'landercat.parquet').as_posix()}')")
            con.execute(f"CREATE VIEW deepcat AS SELECT * FROM read_parquet('{(root / 'deepcat.parquet').as_posix()}')")

            planets, summary = collect_planets_and_small_bodies(
                con,
                slugify=_slugify,
                org_meta={"ESA": {"short_name": "ESA"}, "NASA": {"short_name": "NASA"}},
                org_slug_by_code={"ESA": "esa", "NASA": "nasa"},
                earth_object_stats={"total_objects": 0, "objects_in_orbit": 0, "active_payloads": 0},
            )

            by_slug = {p["slug"]: p for p in planets}
            self.assertIn("67p-churyumov-gerasimenko", by_slug)
            self.assertIn("9p-tempel-1", by_slug)

            comet_67p = by_slug["67p-churyumov-gerasimenko"]
            self.assertTrue(comet_67p["in_gcat"])
            self.assertEqual(comet_67p["lander_count"], 3)
            self.assertEqual(
                [l["name"] for l in comet_67p["landers"]],
                ["Philae", "Philae", "Rosetta"],
            )
            self.assertEqual(comet_67p["deep_space_count"], 1)

            comet_9p = by_slug["9p-tempel-1"]
            self.assertTrue(comet_9p["in_gcat"])
            self.assertEqual(comet_9p["name"], "Tempel 1")
            self.assertEqual(comet_9p["lander_count"], 1)
            self.assertEqual([l["name"] for l in comet_9p["landers"]], ["DI Impactor"])

            # Total landers across planets equals all 5 Landercat rows (1 Luna + 3 67P + 1 9P)
            self.assertEqual(sum(p["lander_count"] for p in planets), summary["total_landers"])

    def test_unmerged_legacy_celestial_bodies_still_recovers_comets_without_duplicates(self):
        """Even before celestial_bodies.parquet refreshes, alias resolution recovers 67P & 9P."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_fixture_parquets(root)

            # Build a legacy-style unmerged celestial_bodies table where gcat:67P/ and sbdb:67P
            # are separate rows with stale lander_count=0.
            con = duckdb.connect()
            con.execute(f"CREATE VIEW landercat AS SELECT * FROM read_parquet('{(root / 'landercat.parquet').as_posix()}')")
            con.execute(f"CREATE VIEW deepcat AS SELECT * FROM read_parquet('{(root / 'deepcat.parquet').as_posix()}')")
            cb_table = build_celestial_bodies_table(
                parquet_base=root.as_posix(),
                damit_table=_empty_damit(),
                planet_meshes_table=_empty_planet_meshes(),
            )
            ts = datetime(2026, 12, 5, tzinfo=timezone.utc)
            base_rows = cb_table.to_pylist()
            legacy_rows = []
            for r in base_rows:
                r["celestial_updated_through"] = ts
                if r["pdes"] in ("67P", "9P"):
                    gcat_only = dict(r)
                    gcat_only.update(
                        spkid=None,
                        pdes=None,
                        in_gcat=True,
                        in_sbdb=False,
                        lander_count=0,
                        deep_space_count=0,
                    )
                    sbdb_only = dict(r)
                    sbdb_only.update(
                        body_id=f"sbdb:{r['pdes']}",
                        gcat_id=None,
                        in_gcat=False,
                        in_sbdb=True,
                        lander_count=0,
                        deep_space_count=0,
                    )
                    legacy_rows.extend([gcat_only, sbdb_only])
                else:
                    legacy_rows.append(r)

            schema = cb_table.schema.append(pa.field("celestial_updated_through", pa.timestamp("us", tz="UTC")))
            con.register("celestial_bodies", pa.Table.from_pylist(legacy_rows, schema=schema))

            planets, _ = collect_planets_and_small_bodies(
                con,
                slugify=_slugify,
                org_meta={},
                org_slug_by_code={},
                earth_object_stats={"total_objects": 0, "objects_in_orbit": 0, "active_payloads": 0},
            )
            comet_slugs = [p["slug"] for p in planets if p["category"] == "Comet"]
            self.assertEqual(len(comet_slugs), 2)
            by_slug = {p["slug"]: p for p in planets}
            self.assertEqual(by_slug["67p-churyumov-gerasimenko"]["lander_count"], 3)
            self.assertEqual(by_slug["9p-tempel-1"]["lander_count"], 1)

    def test_literary_targets_match_unified_halley_id_and_include_icarus_page(self):
        target_ids = {t.body_id for t in LITERARY_TARGETS}
        self.assertIn("gcat:1P/:Halley", target_ids)
        self.assertNotIn("sbdb:1P", target_ids)
        for book in MODERN_SF_SUPPLEMENT:
            for bid, _, _ in book["bodies"]:
                self.assertIn(bid, target_ids)
        self.assertIn("1566", NOTABLE_SBDB_PDES)

    def test_literary_disambiguation_guardrails_and_first_editions(self):
        by_id = {t.body_id: t for t in LITERARY_TARGETS}

        # Pre-discovery guards on key post-antiquity worlds
        self.assertEqual(by_id["gcat:901:Charon"].discovery_year, 1978)
        self.assertEqual(by_id["gcat:901:Charon"].ambiguity, "strict_parent")
        self.assertIn("pluto", STRICT_PARENT_CORE["gcat:901:Charon"])
        self.assertNotIn("moon", by_id["gcat:901:Charon"].parent_cues)
        self.assertEqual(by_id["gcat:505:Amalthea"].discovery_year, 1892)
        self.assertEqual(by_id["gcat:505:Amalthea"].ambiguity, "strict_parent")
        self.assertIn("jupiter", STRICT_PARENT_CORE["gcat:505:Amalthea"])
        self.assertEqual(by_id["gcat:610:Janus"].discovery_year, 1966)
        self.assertEqual(by_id["gcat:610:Janus"].ambiguity, "strict_parent")
        self.assertIn("saturn", STRICT_PARENT_CORE["gcat:610:Janus"])
        # Historical spelling/OCR/fictional aliases must be matched under canonical moons
        self.assertIn("Japetus", by_id["gcat:608:Iapetus"].tokens)
        self.assertIn("Calisto", by_id["gcat:504:Callisto"].tokens)
        self.assertIn("Phobus", by_id["gcat:401:Phobos"].tokens)
        self.assertIn("Thuria", by_id["gcat:401:Phobos"].tokens)
        self.assertIn("Cluros", by_id["gcat:402:Deimos"].tokens)
        self.assertIn("Amaltheia", by_id["gcat:505:Amalthea"].tokens)
        self.assertIn("Ganymedes", by_id["gcat:503:Ganymede"].tokens)
        self.assertIn("Phœbe", by_id["gcat:609:Phoebe"].tokens)
        # Work type classifier distinguishes novels, collections, short stories, and didactic dialogues
        self.assertEqual(classify_work_type("2001: A Space Odyssey"), "novel")
        self.assertEqual(classify_work_type("Tales of Ten Worlds"), "collection")
        self.assertEqual(classify_work_type("The Rest of the Robots"), "collection")
        self.assertEqual(classify_work_type("Itinerarium Exstaticum", "didactic_dialogue"), "didactic_dialogue")

        # Uranian Shakespearean moons must require Uranus, not mutual fairy names
        for uranian_id in ("gcat:701:Ariel", "gcat:703:Titania", "gcat:704:Oberon", "gcat:705:Miranda"):
            core = STRICT_PARENT_CORE[uranian_id]
            self.assertEqual(core, frozenset({"uranus", "uranian"}))

        # Neptune should not use Pluto as a parent cue (Neptune & Pluto co-occur as Roman gods)
        self.assertNotIn("pluto", by_id["gcat:008:Neptune"].parent_cues)

        # Subtitle-aware deduplication merges identical books while keeping short numeric titles distinct
        self.assertEqual(
            _dedup_key("The man who sold the moon.", "Heinlein, Robert A."),
            _dedup_key("The man who sold the moon; Harriman and the escape from Earth to the Moon!", "Heinlein, Robert A."),
        )
        self.assertNotEqual(
            _dedup_key("2001: a space odyssey", "Clarke, Arthur C."),
            _dedup_key("2010: odyssey two", "Clarke, Arthur C."),
        )
        # Compound surnames, Jr. suffixes, co-author order, pen names, and alternate titles deduplicate cleanly
        self.assertEqual(_dedup_key("Slan", "Van Vogt, A. E."), _dedup_key("Slan", "Vogt, A. E. van"))
        self.assertEqual(
            _dedup_key("The lathe of heaven", "Le Guin, Ursula K."),
            _dedup_key("The Lathe of Heaven", "Guin, Ursula K. Le"),
        )
        self.assertEqual(
            _dedup_key("The sirens of Titan", "Vonnegut, Kurt"),
            _dedup_key("The Sirens of Titan", "Kurt Vonnegut, Jr."),
        )
        self.assertEqual(
            _dedup_key("Back to the Moon", "Homer H. Hickam, Jr."),
            _dedup_key("Back to the Moon", "Hickam, Homer"),
        )
        self.assertEqual(
            _dedup_key("Heart of the comet", "Benford, Gregory and David Brin"),
            _dedup_key("Heart of the Comet", "Brin, David & Benford, Gregory"),
        )
        self.assertTrue(
            set(_dedup_keys("Moon Ahead", "Greener, Leslie"))
            & set(_dedup_keys("Moon Ahead", "Hutchinson, John & Greener, Leslie"))
        )
        self.assertEqual(
            _dedup_key("The lotus caves", "Christopher, John"),
            _dedup_key("The Lotus Caves", "Youd, Samuel"),
        )
        self.assertEqual(
            _dedup_key("The players of Null-A", "Van Vogt, A. E."),
            _dedup_key("The Pawns of Null-A", "Vogt, A. E. van"),
        )
        self.assertEqual(
            _dedup_key("Mass Effect: Revelation", "Karpyshyn, Drew"),
            _dedup_key("Revelation", "Karpyshyn, Drew"),
        )
        # Distinct authors sharing a title must NOT collide
        self.assertNotEqual(
            _dedup_key("Breaking Strain", "Preuss, Paul"),
            _dedup_key("Breaking Strain", "Clarke, Arthur C."),
        )
        self.assertEqual(clean_author_display("Homer H. Hickam, Jr."), "Homer H. Hickam Jr.")
        self.assertEqual(clean_author_display("Campbell, John W., Jr."), "John W. Campbell Jr.")
        self.assertEqual(clean_author_display("Kurt Vonnegut, Jr."), "Kurt Vonnegut Jr.")

        # Checked-in first-edition lookup table integrity
        fe = load_first_editions()
        self.assertGreaterEqual(len(fe), 400)
        for htid, rec in fe.items():
            fpy = rec.get("first_pub_year")
            ey = rec.get("edition_year")
            self.assertIsInstance(fpy, int, f"{htid} missing int first_pub_year")
            self.assertGreaterEqual(fpy, 1700, f"{htid} implausibly early year {fpy}")
            if ey is not None:
                self.assertLessEqual(fpy, ey, f"{htid} first_pub_year {fpy} > edition_year {ey}")
        # Key verified landmarks & corrected Open Library catalog typos
        self.assertEqual(fe["uc1.b3186573"]["first_pub_year"], 1865)
        self.assertEqual(fe["coo.31924006462125"]["first_pub_year"], 1877)
        self.assertEqual(fe["osu.32435059734038"]["first_pub_year"], 1953)
        self.assertEqual(fe["mdp.39015003449090"]["first_pub_year"], 1976)
        # Campbell's Fall 1930 Amazing Stories Quarterly printing of The Black Star Passes
        # had an 8-planet Solar System ending at Neptune; Pluto was retroconned in the 1953
        # Fantasy Press book revision, so 1953 is the historically accurate Pluto year.
        self.assertEqual(fe["osu.32435053307864"]["first_pub_year"], 1953)

    def test_collect_literary_references_emits_first_and_edition_years(self):
        con = duckdb.connect(":memory:")
        con.execute("""
            CREATE TABLE literary_books AS
            SELECT
                'ht:coo.31924006462125' AS book_id,
                'coo.31924006462125' AS htid,
                'Off on a comet!' AS title,
                'Jules Verne' AS author,
                'Verne, Jules' AS author_sort,
                1877::BIGINT AS pub_year,
                1877::BIGINT AS first_pub_year,
                1976::BIGINT AS edition_year,
                'Verified Bibliographic Override' AS first_pub_year_source,
                320::BIGINT AS page_count,
                0.243::DOUBLE AS space_page_ratio,
                1::BIGINT AS referenced_body_count,
                18::BIGINT AS total_body_mentions,
                'HathiTrust EF v2.5' AS book_source,
                'https://babel.hathitrust.org/cgi/pt?id=coo.31924006462125' AS hathitrust_url
        """)
        con.execute("""
            CREATE TABLE literary_body_references AS
            SELECT
                'ht:coo.31924006462125' AS book_id,
                'gcat:006:Saturn' AS body_id,
                'Saturn' AS body_name,
                'Planet' AS body_category,
                'featured' AS relationship,
                18::BIGINT AS mention_count,
                11::BIGINT AS ref_page_count,
                11::BIGINT AS parent_cue_pages,
                0.95::DOUBLE AS confidence,
                false AS in_title,
                'HathiTrust EF v2.5' AS ref_source
        """)
        planets = [{"body_id": "gcat:006:Saturn", "slug": "saturn", "name": "Saturn", "category": "Planet"}]
        books, stats = collect_literary_references(con, _slugify, planets)
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]["pub_year"], 1877)
        self.assertEqual(books[0]["first_pub_year"], 1877)
        self.assertEqual(books[0]["edition_year"], 1976)
        self.assertEqual(books[0]["first_pub_year_source"], "Verified Bibliographic Override")
        self.assertEqual(planets[0]["literary_references"]["earliest_year"], 1877)
        self.assertEqual(planets[0]["literary_references"]["books"][0]["first_pub_year"], 1877)
        self.assertEqual(planets[0]["literary_references"]["books"][0]["edition_year"], 1976)
        self.assertEqual(stats["earliest_year"], 1877)

    def test_supplemental_books_integrity_and_coverage(self):
        supp = load_supplemental_books()
        self.assertGreaterEqual(len(supp), 700)
        by_id = {t.body_id: t for t in LITERARY_TARGETS}
        titles_lower = {b["title"].lower() for b in supp}

        # Must cover pre-1865 classics, 1930s pulp, and 2020s modern SF (Wiki + Post45 OL + Post45 Google Books)
        self.assertIn("somnium", titles_lower)
        self.assertIn("micromégas", titles_lower)
        self.assertIn("the whisperer in darkness", titles_lower)
        self.assertIn("flight on titan", titles_lower)
        self.assertIn("sea of tranquility", titles_lower)
        self.assertIn("light bringer", titles_lower)
        self.assertIn("bear head", titles_lower)
        self.assertIn("leviathan falls", titles_lower)
        self.assertIn("the house of styx", titles_lower)
        self.assertIn("the mars house", titles_lower)
        self.assertIn("europa deep", titles_lower)
        self.assertIn("the martian contingency", titles_lower)
        self.assertIn("a rebel's history of mars", titles_lower)

        # Must exclude non-fiction treatises, myth/character-name leaks, and ungrounded pulp reprints
        for forbidden in (
            "selenographia, sive lunae descriptio",
            "systema saturnium",
            "les amours de mirtil",
            "turning dust to gold",
            "the unexplainable disappearance of mars patel",
            "conspiracy on callisto",
            "an earthman on venus",
        ):
            self.assertNotIn(forbidden, titles_lower)

        # Author-bio / comp-title praise leaks ("fans of The Martian") must never link Mars
        by_title_lower = {b["title"].lower(): b for b in supp}
        self.assertEqual([r["body_id"] for r in by_title_lower["project hail mary"]["bodies"]], ["gcat:002:Venus"])
        self.assertEqual([r["body_id"] for r in by_title_lower["the apollo murders"]["bodies"]], ["gcat:301:Luna"])

        # Audited planet-link recoveries (e.g. character origin "orbital ring of Neptune" -> mentioned, not featured)
        fon_by_id = {r["body_id"]: r for r in by_title_lower["freelancers of neptune"]["bodies"]}
        self.assertIn("gcat:008:Neptune", fon_by_id)
        self.assertEqual(fon_by_id["gcat:008:Neptune"]["relationship"], "mentioned")
        self.assertTrue(fon_by_id["gcat:008:Neptune"]["in_title"])
        self.assertIn("gcat:005:Jupiter", fon_by_id)
        self.assertIn("gcat:005:Jupiter", {r["body_id"] for r in by_title_lower["outpost of jupiter"]["bodies"]})
        self.assertIn("gcat:004:Mars", {r["body_id"] for r in by_title_lower["john carter of mars"]["bodies"]})
        self.assertIn("gcat:503:Ganymede", {r["body_id"] for r in by_title_lower["the ganymede club"]["bodies"]})
        self.assertIn("gcat:505:Amalthea", {r["body_id"] for r in by_title_lower["jupiter five"]["bodies"]})
        self.assertIn("gcat:505:Amalthea", {r["body_id"] for r in by_title_lower["the way to amalthea"]["bodies"]})
        self.assertIn("gcat:505:Amalthea", {r["body_id"] for r in by_title_lower["breaking strain"]["bodies"]})

        # Into Plutonian Depths first appeared in Spring 1931 Wonder Stories Quarterly
        # (verified 50 Pluto / 79 Plutonian occurrences), predating the 1950 Avon paperback.
        ipd = by_title_lower["into plutonian depths"]
        self.assertEqual(ipd["pub_year"], 1931)
        self.assertEqual(ipd["bodies"][0]["body_id"], "gcat:009:Pluto")
        self.assertEqual(ipd["bodies"][0]["relationship"], "featured")
        self.assertTrue(ipd["bodies"][0]["in_title"])

        # Early Pluto destination mention (Wonder Stories, April 1931, p. 1217) — mentioned, not setting
        eos = by_title_lower["the emperor of the stars"]
        self.assertEqual(eos["pub_year"], 1931)
        self.assertEqual(eos["bodies"][0]["body_id"], "gcat:009:Pluto")
        self.assertEqual(eos["bodies"][0]["relationship"], "mentioned")

        # Vanguard to Neptune first appeared in Spring 1932 Wonder Stories Quarterly (not 1953 book)
        vtn = by_title_lower["vanguard to neptune"]
        self.assertEqual(vtn["pub_year"], 1932)
        self.assertIn("gcat:008:Neptune", {r["body_id"] for r in vtn["bodies"]})

        # Micromégas (1752, Ch. III): Saturn + year on Jupiter + pass Mars (no unnamed Phobos/Deimos!)
        mic_ids = {r["body_id"] for r in by_title_lower["micromégas"]["bodies"]}
        self.assertEqual(mic_ids, {"gcat:006:Saturn", "gcat:005:Jupiter", "gcat:004:Mars"})

        # Work classifications & verified early landmarks (Kircher cleanly filterable as didactic_dialogue)
        kircher = by_title_lower["itinerarium exstaticum"]
        self.assertEqual(kircher["pub_year"], 1656)
        self.assertEqual(kircher["work_type"], "didactic_dialogue")
        self.assertEqual(by_title_lower["relation du monde de mercure"]["pub_year"], 1750)
        self.assertEqual(by_title_lower["voyage à vénus"]["pub_year"], 1865)
        self.assertEqual(by_title_lower["the universe wreckers"]["pub_year"], 1930)
        self.assertIn("gcat:801:Triton", {r["body_id"] for r in by_title_lower["the universe wreckers"]["bodies"]})
        self.assertEqual(by_title_lower["the caves of steel"]["pub_year"], 1953)
        self.assertIn("gcat:702:Umbriel", {r["body_id"] for r in by_title_lower["the caves of steel"]["bodies"]})
        self.assertEqual(by_title_lower["saturn rising"]["pub_year"], 1961)
        self.assertEqual(by_title_lower["saturn rising"]["work_type"], "short_story")
        self.assertIn("gcat:609:Phoebe", {r["body_id"] for r in by_title_lower["saturn rising"]["bodies"]})

        # Every body link must be canonical and satisfy the discovery-year floor
        post_2010 = 0
        post_2020 = 0
        for b in supp:
            yr = b.get("pub_year")
            self.assertIsInstance(yr, int)
            self.assertGreaterEqual(yr, 1600)
            self.assertLessEqual(yr, 2026)
            if yr >= 2010:
                post_2010 += 1
            if yr >= 2020:
                post_2020 += 1
            self.assertTrue(b.get("bodies"), f"{b['book_id']} has no body links")
            for ref in b["bodies"]:
                bid = ref["body_id"]
                self.assertIn(bid, by_id, f"Unknown body_id {bid} in {b['book_id']}")
                dy = by_id[bid].discovery_year
                if dy is not None:
                    self.assertGreaterEqual(yr, dy, f"Pre-discovery leak: {b['title']} ({yr}) -> {bid} ({dy})")
        self.assertGreaterEqual(post_2010, 200)
        self.assertGreaterEqual(post_2020, 60)

    def test_post45_hathitrust_and_sf_baseline_integrity(self):
        p45_ht = load_post45_hathitrust_sf()
        self.assertGreaterEqual(len(p45_ht), 150)
        seen_htids: set[str] = set()
        titles_lower: set[str] = set()
        for row in p45_ht:
            self.assertNotIn(row["htid"], seen_htids)
            seen_htids.add(row["htid"])
            self.assertIsInstance(row["pub_year"], int)
            self.assertGreaterEqual(row["pub_year"], 1800)
            self.assertLessEqual(row["pub_year"], 2025)
            titles_lower.add(row["title"].lower())
        # Key Post45 HathiTrust classics recovered
        self.assertIn("a plunge into space", titles_lower)
        self.assertIn("two planets", titles_lower)
        self.assertIn("a honeymoon in space", titles_lower)
        # Audited occult/non-SF/duplicate exclusions must stay out
        for forbidden in ("moonchild: a prologue", "the night life of the gods", "ægypt", "dæmonomania", "sunshine"):
            self.assertNotIn(forbidden, titles_lower)

        baseline = load_sf_baseline()
        years = baseline.get("years") or []
        self.assertGreaterEqual(len(years), 200)
        by_y = {r["year"]: r for r in years}
        self.assertGreater(by_y[2015]["sf_classified"], 400)
        self.assertGreater(by_y[2020]["post45_speculative"], 3000)

    def test_enumeration_pages_recover_all_saturn_and_uranus_moons_without_false_positives(self):
        with TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)

            def write_vol(htid: str, pub_year: int, pages: list[dict[str, dict[str, int]]]) -> None:
                doc = {
                    "htid": htid,
                    "metadata": {"pubDate": str(pub_year)},
                    "features": {
                        "pages": [
                            {"seq": f"{i + 1:08d}", "body": {"tokenPosCount": tpc}}
                            for i, tpc in enumerate(pages)
                        ]
                    },
                }
                fname = htid.replace("/", "+").replace(":", "=") + ".json.bz2"
                (cache_dir / fname).write_bytes(bz2.compress(json.dumps(doc).encode("utf-8")))

            # 1. Verne (1877) 8-Saturnian-moon enumeration sentence on a single page
            verne_page = {
                "Saturn": {"NNP": 2},
                "Mimas": {"NNP": 1},
                "Enceladus": {"NNP": 1},
                "Tethys": {"NNP": 1},
                "Dione": {"NNP": 1},
                "Rhea": {"NNP": 1},
                "Titan": {"NNP": 1},
                "Hyperion": {"NNP": 1},
                "Japetus": {"NNP": 1},
                "satellites": {"NNS": 1},
                "planet": {"NN": 1},
                "orbit": {"NN": 1},
                "moons": {"NNS": 1},
            }
            write_vol("test.verne1877", 1877, [verne_page])
            res_verne = _analyze_volume("test.verne1877", "Verne, Jules", "Off on a Comet!", cache_dir)
            self.assertIsNotNone(res_verne)
            verne_by_id = {r["body_id"]: r for r in res_verne["refs"]}
            for sat_moon in (
                "gcat:601:Mimas",
                "gcat:602:Enceladus",
                "gcat:603:Tethys",
                "gcat:604:Dione",
                "gcat:605:Rhea",
                "gcat:606:Titan",
                "gcat:607:Hyperion",
                "gcat:608:Iapetus",
            ):
                self.assertIn(sat_moon, verne_by_id, f"Verne 1877 enumeration missed {sat_moon}")
            self.assertEqual(verne_by_id["gcat:608:Iapetus"]["matched_alias"], "Japetus")

            # 2. Munro (1897) A Trip to Venus Ch. IV recovers both Ariel and Oberon
            munro_page = {
                "Uranus": {"NNP": 1},
                "Ariel": {"NNP": 1},
                "Oberon": {"NNP": 1},
                "moons": {"NNS": 1},
                "satellites": {"NNS": 1},
                "orbit": {"NN": 1},
                "planet": {"NN": 1},
                "telescope": {"NN": 1},
            }
            write_vol("test.munro1897", 1897, [munro_page])
            res_munro = _analyze_volume("test.munro1897", "Munro, John", "A Trip to Venus", cache_dir)
            self.assertIsNotNone(res_munro)
            munro_ids = {r["body_id"] for r in res_munro["refs"]}
            self.assertIn("gcat:701:Ariel", munro_ids)
            self.assertIn("gcat:704:Oberon", munro_ids)

            # 3. Shakespearean fairy page without Uranus/Uranian must NOT match Uranian moons
            fairy_page = {
                "Ariel": {"NNP": 2},
                "Oberon": {"NNP": 2},
                "Titania": {"NNP": 2},
                "Miranda": {"NNP": 2},
                "Prospero": {"NNP": 2},
                "queen": {"NN": 1},
                "magic": {"NN": 1},
                "orbit": {"NN": 1},
                "moon": {"NN": 1},
            }
            write_vol("test.fairy1950", 1950, [fairy_page])
            res_fairy = _analyze_volume("test.fairy1950", "Author, Test", "Fairy Tale", cache_dir)
            fairy_ids = {r["body_id"] for r in res_fairy["refs"]} if res_fairy else set()
            for uranian_moon in ("gcat:701:Ariel", "gcat:703:Titania", "gcat:704:Oberon", "gcat:705:Miranda"):
                self.assertNotIn(uranian_moon, fairy_ids)

    def test_uranian_moon_mentions_without_generated_catalog(self):
        import literary_core

        # Exercise both ingest tables with no remote workset or generated supplement.
        with (
            TemporaryDirectory() as tmp,
            patch.object(literary_core, "SUPPLEMENTAL_BOOKS_PATH", Path(tmp) / "missing.json"),
            patch.object(literary_core, "_cache_dir", return_value=Path(tmp)),
            patch.object(literary_core, "load_post45_hathitrust_sf", return_value=[]),
            patch("urllib.request.urlopen") as workset,
        ):
            workset.return_value.read.return_value = b""
            books, refs = literary_core.build_literary_tables()

        key = "hist:planetes-geantes-le-faure-graffigny-1891"
        self.assertEqual([b["pub_year"] for b in books.to_pylist() if b["book_id"] == key], [1891])
        expected = {
            "gcat:701:Ariel": "Ariel",
            "gcat:702:Umbriel": "Umbriel",
            "gcat:703:Titania": "Titania",
            "gcat:704:Oberon": "Obéron",
        }
        rows = [r for r in refs.to_pylist() if r["book_id"] == key]
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["body_id"]: r["matched_alias"] for r in rows}, expected)
        self.assertTrue(all(r["relationship"] == "mentioned" for r in rows))
        ledger = load_literary_provenance()["earliest_mentions"]
        self.assertEqual(
            {r["body_id"]: r["year"] for r in ledger if r["book_id"] == key},
            dict.fromkeys(expected, 1891),
        )

    def test_charon_earliest_mention_reaches_the_feed(self):
        import literary_core

        with (
            TemporaryDirectory() as tmp,
            patch.object(literary_core, "_cache_dir", return_value=Path(tmp)),
            patch.object(literary_core, "load_post45_hathitrust_sf", return_value=[]),
            patch("urllib.request.urlopen") as workset,
        ):
            workset.return_value.read.return_value = b""
            books, refs = literary_core.build_literary_tables()

        # The published models rename these two columns.
        books = books.rename_columns(["book_source" if c == "source" else c for c in books.column_names])
        refs = refs.rename_columns(
            [{"source": "ref_source", "page_count": "ref_page_count"}.get(c, c) for c in refs.column_names]
        )
        con = duckdb.connect(":memory:")
        con.register("literary_books", books)
        con.register("literary_body_references", refs)
        charon = {"body_id": "gcat:901:Charon", "slug": "charon", "name": "Charon", "category": "Moon"}
        works, _ = collect_literary_references(con, _slugify, [charon])

        naming_charon = [w for w in works if any(r["body_id"] == "gcat:901:Charon" for r in w["bodies"])]
        first = min(naming_charon, key=lambda w: w["first_pub_year"])
        ledger = {r["body_id"]: r for r in load_literary_provenance()["earliest_mentions"]}["gcat:901:Charon"]
        self.assertEqual((first["book_id"], first["first_pub_year"]), ("wd:Q131461557", 1980))
        self.assertEqual((ledger["book_id"], ledger["year"]), ("wd:Q131461557", 1980))
        # The novella and the 1984 novel that reworks it stay separate works.
        self.assertEqual([w["first_pub_year"] for w in works if w["book_id"] == "wd:Q3233818"], [1984])

    def test_ef_fetch_falls_back_to_second_host_and_caches(self):
        import literary_core

        payload = bz2.compress(json.dumps({"features": {}}).encode())
        ok = MagicMock()
        ok.__enter__.return_value.read.return_value = payload
        with (
            TemporaryDirectory() as tmp,
            patch("urllib.request.urlopen", side_effect=[ConnectionResetError(), ok]) as urlopen,
        ):
            for _ in range(2):
                doc = literary_core._fetch_ef_volume_cached("mdp.390150", Path(tmp))
                self.assertEqual(doc, {"features": {}})
        hosts = [call.args[0].full_url.rsplit("/", 3)[0] for call in urlopen.call_args_list]
        self.assertEqual(hosts, list(literary_core.EF_BASES))

    def test_ef_missing_volume_is_skipped_but_outage_raises(self):
        import literary_core

        missing = urllib.error.HTTPError("u", 404, "Not Found", None, None)
        with TemporaryDirectory() as tmp, patch.object(literary_core.time, "sleep"):
            with patch("urllib.request.urlopen", side_effect=missing):
                self.assertIsNone(literary_core._fetch_ef_volume_cached("mdp.390150", Path(tmp)))
            with patch("urllib.request.urlopen", side_effect=ConnectionResetError()):
                with self.assertRaisesRegex(RuntimeError, "could not be fetched"):
                    literary_core._fetch_ef_volume_cached("mdp.390150", Path(tmp))

    def test_literary_provenance_ledger_integrity(self):
        prov = load_literary_provenance()
        by_id = {t.body_id: t for t in LITERARY_TARGETS}
        supp_ids = {b["book_id"] for b in load_supplemental_books()} | {b["book_id"] for b in MODERN_SF_SUPPLEMENT}

        earliest = prov.get("earliest_mentions") or []
        self.assertGreaterEqual(len(earliest), 33)
        seen_bodies: set[str] = set()
        for rec in earliest:
            bid = rec["body_id"]
            self.assertIn(bid, by_id, f"Unknown body_id {bid} in literary_provenance.json")
            self.assertNotIn(bid, seen_bodies, f"Duplicate earliest_mentions entry for {bid}")
            seen_bodies.add(bid)
            book_id = rec["book_id"]
            self.assertTrue(
                book_id.startswith("ht:") or book_id in supp_ids,
                f"Provenance book_id {book_id} not grounded in corpus",
            )
            yr = rec["year"]
            self.assertIsInstance(yr, int)
            dy = by_id[bid].discovery_year
            if dy is not None:
                self.assertGreaterEqual(yr, dy, f"Pre-discovery provenance leak: {bid} {yr} < {dy}")

        ruled_out = prov.get("ruled_out_and_caveats") or []
        self.assertGreaterEqual(len(ruled_out), 8)
        for item in ruled_out:
            self.assertTrue(item.get("body_ids"))
            for bid in item["body_ids"]:
                self.assertIn(bid, by_id, f"Unknown body_id {bid} in ruled_out_and_caveats")
        ruled_ids = {r["id"] for r in ruled_out}
        self.assertIn("pluto-campbell-1930-retrocon", ruled_ids)
        self.assertIn("kircher-1656-didactic-dialogue", ruled_ids)


if __name__ == "__main__":
    unittest.main()
