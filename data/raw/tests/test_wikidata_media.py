"""Offline unit tests for Wikidata Media (books, films, TV) & rocket associations."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

import duckdb

RAW_DIR = Path(__file__).resolve().parents[1]
WEBSITE_DIR = RAW_DIR.parent / "website"
for p in (RAW_DIR, WEBSITE_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import celestial_feeds
import wikidata_media_core


def _slugify(text: str, used: set[str], fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or fallback
    cand = s
    n = 2
    while cand in used:
        cand = f"{s}-{n}"
        n += 1
    used.add(cand)
    return cand


class TestWikidataMediaPipeline(unittest.TestCase):
    def test_build_wikidata_media_tables_integrity(self) -> None:
        works, body_refs, rocket_refs = wikidata_media_core.build_wikidata_media_tables()
        self.assertGreaterEqual(works.num_rows, 500)
        self.assertGreaterEqual(body_refs.num_rows, 500)
        self.assertGreaterEqual(rocket_refs.num_rows, 50)

        work_rows = works.to_pylist()
        qids = [r["wikidata_qid"] for r in work_rows]
        self.assertEqual(len(qids), len(set(qids)), "duplicate wikidata_qid in works")

        types = {r["media_type"] for r in work_rows}
        self.assertEqual(types, {"book", "film", "tv"})

        # Iconic films, TV, and books must be present with real Wikidata labels
        by_qid = {r["wikidata_qid"]: r for r in work_rows}
        self.assertIn("Q106428", by_qid)  # Apollo 13
        self.assertEqual(by_qid["Q106428"]["title"], "Apollo 13")
        self.assertEqual(by_qid["Q106428"]["media_type"], "film")

        rocket_names = {r["rocket_name"] for r in rocket_refs.to_pylist()}
        for expected in ("Saturn V", "Space Shuttle", "Falcon 9", "Atlas D", "Soyuz-FG"):
            self.assertIn(expected, rocket_names)

        # Composite grain uniqueness
        body_keys = [(r["wikidata_qid"], r["body_id"]) for r in body_refs.to_pylist()]
        self.assertEqual(len(body_keys), len(set(body_keys)))
        rocket_keys = [(r["wikidata_qid"], r["rocket_name"]) for r in rocket_refs.to_pylist()]
        self.assertEqual(len(rocket_keys), len(set(rocket_keys)))

    def test_collect_literary_references_merges_wikidata_and_rockets(self) -> None:
        works, body_refs, rocket_refs = wikidata_media_core.build_wikidata_media_tables()
        con = duckdb.connect()
        # Synthetic HathiTrust / Modern SF book that overlaps Wikidata's "The Martian"
        con.execute("""
            CREATE TABLE literary_books AS
            SELECT * FROM (VALUES
                ('modern:the-martian-weir', NULL, 'The Martian', 'Andy Weir', 'Weir, Andy',
                 2011, 2011, 2011, 'Modern SF Supplement', 'novel', NULL, NULL, 2, NULL,
                 'Modern SF Supplement', NULL),
                ('ht:test1', 'mdp.123', 'The Sands of Mars', 'Arthur C. Clarke', 'Clarke, Arthur C.',
                 1951, 1951, 1952, 'Open Library', 'novel', 220, 0.85, 2, 140,
                 'HathiTrust EF v2.5', 'https://catalog.hathitrust.org/Record/123')
            ) AS t(book_id, htid, title, author, author_sort, pub_year, first_pub_year, edition_year,
                   first_pub_year_source, work_type, page_count, space_page_ratio,
                   referenced_body_count, total_body_mentions, book_source, hathitrust_url)
        """)
        con.execute("""
            CREATE TABLE literary_body_references AS
            SELECT * FROM (VALUES
                ('modern:the-martian-weir', 'gcat:004:Mars', 'Mars', 'Planet', 'featured',
                 NULL, NULL, 0, 1.0, TRUE, 'Modern SF Supplement', NULL),
                ('ht:test1', 'gcat:004:Mars', 'Mars', 'Planet', 'featured',
                 120, 90, 40, 0.99, TRUE, 'HathiTrust EF v2.5', 'Mars'),
                ('ht:test1', 'gcat:401:Phobos', 'Phobos', 'Moon', 'featured',
                 20, 15, 10, 0.98, FALSE, 'HathiTrust EF v2.5', 'Phobos')
            ) AS t(book_id, body_id, body_name, body_category, relationship,
                   mention_count, ref_page_count, parent_cue_pages, confidence,
                   in_title, ref_source, matched_alias)
        """)
        con.register("wikidata_media_works_tbl", works)
        con.register("wikidata_media_body_tbl", body_refs)
        con.register("wikidata_media_rocket_tbl", rocket_refs)
        con.execute("""
            CREATE VIEW wikidata_media_works AS
            SELECT wikidata_qid, media_type, title, creator, pub_year, description,
                   wikidata_url, wikipedia_url, imdb_id, open_library_id, sitelinks,
                   source AS work_source
            FROM wikidata_media_works_tbl
        """)
        con.execute("""
            CREATE VIEW wikidata_media_body_references AS
            SELECT wikidata_qid, body_id, body_name, body_category,
                   relationship AS body_relationship, in_title AS body_in_title,
                   link_basis AS body_link_basis, source AS body_ref_source
            FROM wikidata_media_body_tbl
        """)
        con.execute("""
            CREATE VIEW wikidata_media_rocket_references AS
            SELECT wikidata_qid, rocket_name, relationship AS rocket_relationship,
                   depiction_note, link_basis AS rocket_link_basis, source AS rocket_ref_source
            FROM wikidata_media_rocket_tbl
        """)

        planets = [
            {"body_id": "gcat:004:Mars", "slug": "mars", "name": "Mars", "category": "Planet"},
            {"body_id": "gcat:301:Luna", "slug": "luna", "name": "Luna", "category": "Moon"},
            {"body_id": "gcat:401:Phobos", "slug": "phobos", "name": "Phobos", "category": "Moon"},
        ]
        rockets = [
            {"name": "Saturn V", "slug": "saturn-v", "family": "Saturn"},
            {"name": "Space Shuttle", "slug": "space-shuttle", "family": "Shuttle"},
            {"name": "Atlas V 401", "slug": "atlas-v-401", "family": "Atlas"},
            {"name": "Chang Zheng 5", "slug": "chang-zheng-5", "family": "Chang Zheng"},
        ]

        media, stats = celestial_feeds.collect_literary_references(con, _slugify, planets, rockets=rockets)
        self.assertGreater(stats["total_films"], 200)
        self.assertGreater(stats["total_tv"], 30)
        self.assertGreater(stats["total_books"], 350)
        self.assertGreater(stats["total_rocket_references"], 50)

        # Deduplication: The Martian (book) appears ONCE and inherits Wikidata QID + rockets!
        martian_books = [m for m in media if m["media_type"] == "book" and m["title"] == "The Martian" and "Weir" in m["creator"]]
        self.assertEqual(len(martian_books), 1)
        self.assertIsNotNone(martian_books[0]["wikidata_qid"])
        self.assertIn("Atlas V 401", {r["name"] for r in martian_books[0]["rockets"]})

        # The Martian (film) ALSO exists separately as media_type='film'
        martian_films = [m for m in media if m["media_type"] == "film" and m["title"] == "The Martian"]
        self.assertEqual(len(martian_films), 1)

        # Planet enrichment includes books, films, and TV
        mars = planets[0]
        self.assertGreater(mars["literary_references"]["film_count"], 20)
        self.assertGreater(mars["literary_references"]["tv_count"], 5)

        # Rocket enrichment attaches Apollo 13 / First Man / For All Mankind to Saturn V
        saturn_v = rockets[0]
        self.assertGreaterEqual(saturn_v["media_count"], 15)
        sv_titles = {x["title"] for x in saturn_v["media_references"]["items"]}
        self.assertIn("Apollo 13", sv_titles)
        self.assertIn("For All Mankind", sv_titles)


if __name__ == "__main__":
    unittest.main()
