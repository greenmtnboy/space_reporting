#!/usr/bin/env python3
"""Fetch supplemental Solar System SF works from Wikipedia, Wikidata, and Open Library.

Closes the three coverage gaps of the core HathiTrust EF v2.5 corpus:
  1. Pre-1865 classic Solar System fiction (Kepler 1634, Kircher 1656, Voltaire 1752, etc.)
  2. Notable 20th-century novels & short stories absent from the 1,206-volume HTRC SF TSV
  3. Post-2010 modern Solar System SF through 2026

Sources (all open, structured, and machine-readable):
  - Wikipedia `Category:Fiction_about_the_Solar_System` + per-body fiction categories,
    resolved to Wikidata QIDs and filtered strictly by `P31` (literary fiction only —
    zero films, video games, TV shows, or comics) with `P50` author & `P577` first pub year.
  - Wikidata SPARQL direct `P840` (narrative location) / `P921` (main subject) links to
    all 41 canonical Solar System bodies in `literary_core.TARGETS`.
  - Open Library Search API (CC0) strictly for 2010–2026 SF works using librarian-curated
    Library of Congress Subject Headings (LCSH) + disambiguated SF subjects.

Outputs deterministic, reviewable JSON to `data/raw/literary_supplemental_books.json`.
"""

from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import literary_core as lc  # noqa: E402

HEADERS = {
    "User-Agent": "compendium.space/1.0 (open solar system atlas; https://compendium.space)"
}
OUT_PATH = SCRIPT_DIR / "literary_supplemental_books.json"

# Canonical Wikidata QID -> literary_core body_id mapping across all 41 TARGETS
QID_TO_BODY_ID: dict[str, str] = {
    "Q308": "gcat:001:Mercury",
    "Q313": "gcat:002:Venus",
    "Q111": "gcat:004:Mars",
    "Q319": "gcat:005:Jupiter",
    "Q193": "gcat:006:Saturn",
    "Q324": "gcat:007:Uranus",
    "Q332": "gcat:008:Neptune",
    "Q405": "gcat:301:Luna",
    "Q7547": "gcat:401:Phobos",
    "Q7548": "gcat:402:Deimos",
    "Q3123": "gcat:501:Io",
    "Q3143": "gcat:502:Europa",
    "Q3169": "gcat:503:Ganymede",
    "Q3134": "gcat:504:Callisto",
    "Q2565": "gcat:606:Titan",
    "Q3303": "gcat:602:Enceladus",
    "Q17958": "gcat:608:Iapetus",
    "Q15050": "gcat:605:Rhea",
    "Q15040": "gcat:604:Dione",
    "Q15047": "gcat:603:Tethys",
    "Q15034": "gcat:601:Mimas",
    "Q15037": "gcat:607:Hyperion",
    "Q17975": "gcat:609:Phoebe",
    "Q3322": "gcat:703:Titania",
    "Q3332": "gcat:704:Oberon",
    "Q3352": "gcat:705:Miranda",
    "Q3343": "gcat:701:Ariel",
    "Q3338": "gcat:702:Umbriel",
    "Q3359": "gcat:801:Triton",
    "Q6604": "gcat:901:Charon",
    "Q339": "gcat:009:Pluto",
    "Q596": "gcat:(1):Ceres",
    "Q3030": "gcat:(4):Vesta",
    "Q3002": "gcat:(2):Pallas",
    "Q103547": "sbdb:3",
    "Q16711": "gcat:(433):Eros",
    "Q140844": "sbdb:1566",
    "Q611": "gcat:(136199):Eris",
    "Q15609": "gcat:(90377):Sedna",
    "Q23054": "gcat:1P/:Halley",
    "Q11917": "sbdb:2P",
}

# Wikipedia category -> canonical body_id (every member is further filtered by Wikidata P31!)
WIKI_CATEGORY_MAP: tuple[tuple[str, str], ...] = (
    ("Category:Novels set on Mercury (planet)", "gcat:001:Mercury"),
    ("Category:Fiction set on Mercury (planet)", "gcat:001:Mercury"),
    ("Category:Novels set on Venus", "gcat:002:Venus"),
    ("Category:Short stories set on Venus", "gcat:002:Venus"),
    ("Category:Novels set on Mars", "gcat:004:Mars"),
    ("Category:Short stories set on Mars", "gcat:004:Mars"),
    ("Category:Novels set on Jupiter", "gcat:005:Jupiter"),
    ("Category:Short stories set on Jupiter", "gcat:005:Jupiter"),
    ("Category:Fiction set on Jupiter", "gcat:005:Jupiter"),
    ("Category:Novels set on Saturn", "gcat:006:Saturn"),
    ("Category:Fiction set on Saturn", "gcat:006:Saturn"),
    ("Category:Novels set on Uranus", "gcat:007:Uranus"),
    ("Category:Fiction set on Uranus", "gcat:007:Uranus"),
    ("Category:Novels set on Neptune", "gcat:008:Neptune"),
    ("Category:Fiction set on Neptune", "gcat:008:Neptune"),
    ("Category:Novels set on the Moon", "gcat:301:Luna"),
    ("Category:Short stories set on the Moon", "gcat:301:Luna"),
    ("Category:Fiction set on Phobos (moon)", "gcat:401:Phobos"),
    ("Category:Fiction set on Deimos (moon)", "gcat:402:Deimos"),
    ("Category:Fiction set on Io (moon)", "gcat:501:Io"),
    ("Category:Fiction set on Europa (moon)", "gcat:502:Europa"),
    ("Category:Fiction set on Ganymede (moon)", "gcat:503:Ganymede"),
    ("Category:Fiction set on Callisto (moon)", "gcat:504:Callisto"),
    ("Category:Fiction set on Titan (moon)", "gcat:606:Titan"),
    ("Category:Fiction set on Triton (moon)", "gcat:801:Triton"),
    ("Category:Fiction set on Pluto", "gcat:009:Pluto"),
    ("Category:Novels set on Ceres (dwarf planet)", "gcat:(1):Ceres"),
    ("Category:Fiction set on Ceres (dwarf planet)", "gcat:(1):Ceres"),
    ("Category:Fiction about Halley's Comet", "gcat:1P/:Halley"),
)

# Strict Wikidata P31 allow-list for Wikipedia-curated fiction categories
WIKI_LITERARY_P31: frozenset[str] = frozenset({
    "Q8261",      # novel
    "Q12132683",  # science fiction novel
    "Q49084",     # short story
    "Q149537",    # novella
    "Q25372",     # novelette
    "Q7725634",   # literary work
    "Q47461344",  # written work
    "Q277759",    # book series
    "Q1667921",   # novel series
    "Q1279564",   # short story collection
    "Q105420",    # anthology
})

# Stricter P31 allow-list for direct Wikidata SPARQL (paired exclusively with P840
# narrative location — never P921 main subject — so astronomy treatises never leak)
DIRECT_FICTION_P31: frozenset[str] = frozenset({
    "Q8261",      # novel
    "Q12132683",  # science fiction novel
    "Q49084",     # short story
    "Q149537",    # novella
    "Q25372",     # novelette
    "Q7725634",   # literary work
    "Q1667921",   # novel series
    "Q1279564",   # short story collection
})

# Strict Wikidata P31 block-list (exclude all non-book visual/audio/interactive/non-fiction media)
NON_BOOK_P31: frozenset[str] = frozenset({
    "Q11424",     # film
    "Q202866",    # animated film
    "Q24862",     # short film
    "Q506240",    # television film
    "Q7889",      # video game
    "Q5398426",   # television series
    "Q21191270",  # television series episode
    "Q1983062",   # episode
    "Q1004",      # comics
    "Q8274",      # manga
    "Q21198342",  # manga series
    "Q1107",      # anime
    "Q14406742",  # comic book series
    "Q1760610",   # comic book
    "Q725377",    # graphic novel
    "Q482994",    # album
    "Q7366",      # song
    "Q131436",    # board game
    "Q1643932",   # tabletop role-playing game
    "Q13442814",  # scholarly article
    "Q213051",    # non-fiction
    "Q3331189",   # version, edition or translation (avoid duplicate editions)
    "Q13417250",  # media franchise
    "Q196600",    # media franchise
    "Q15632617",  # fictional human
    "Q95074",     # fictional character
    "Q4167836",   # Wikimedia category
    "Q13406463",  # Wikimedia list article
    "Q5185279",   # poem (excludes romantic/classical poems mentioning Venus/Jupiter)
    "Q482",       # poetry
    "Q20540385",  # non-fiction book
    "Q3331189",   # edition
    "Q11826511",  # scientific work
    "Q591041",    # scientific publication
    "Q8275050",   # children's book
    "Q131539",    # children's novel (handled via title/genre filter below when humorous)
})

# Open Library LCSH post-2010 queries (curated Library of Congress astronomical fiction subjects)
OL_MODERN_QUERIES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("gcat:004:Mars", 'subject:"Mars (Planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:301:Luna", 'subject:"Moon--Fiction" AND subject:"Science fiction" AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:002:Venus", 'subject:"Venus (Planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:005:Jupiter", 'subject:"Jupiter (Planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:006:Saturn", 'subject:"Saturn (Planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:009:Pluto", 'subject:"Pluto (Dwarf planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:606:Titan", 'subject:"Titan (Satellite)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:502:Europa", 'subject:"Europa (Satellite)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:001:Mercury", 'subject:"Mercury (Planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:007:Uranus", 'subject:"Uranus (Planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    ("gcat:008:Neptune", 'subject:"Neptune (Planet)" AND subject:Fiction AND first_publish_year:[2010 TO 2026]', ()),
    # High-precision outer-world SF keyword queries (require explicit space/parent cue in OL subjects!)
    ("gcat:502:Europa", 'subject:"science fiction" AND "Europa" AND first_publish_year:[2010 TO 2026]', ("jupiter", "jovian", "europa (satellite)", "solar system", "outer space", "interplanetary", "space flight")),
    ("gcat:602:Enceladus", 'subject:"science fiction" AND "Enceladus" AND first_publish_year:[2010 TO 2026]', ("saturn", "enceladus", "solar system", "outer space", "interplanetary", "space flight")),
    ("gcat:(1):Ceres", 'subject:"science fiction" AND "Ceres" AND first_publish_year:[2010 TO 2026]', ("asteroid", "ceres", "dwarf planet", "solar system", "outer space", "interplanetary")),
    ("gcat:503:Ganymede", 'subject:"science fiction" AND "Ganymede" AND first_publish_year:[2010 TO 2026]', ("jupiter", "jovian", "ganymede", "solar system", "outer space", "interplanetary")),
    ("gcat:504:Callisto", 'subject:"science fiction" AND "Callisto" AND first_publish_year:[2010 TO 2026]', ("jupiter", "jovian", "callisto", "solar system", "outer space", "interplanetary")),
)

OL_BLOCKED_SUBJECT_PATTERNS = (
    "juvenile", "children", "picture book", "coloring", "board book", "easy reader", "readers",
    "comic", "manga", "graphic novel", "cartoon", "attack on titan", "sailor moon",
    "captain underpants", "study guide", "encyclopedia", "textbook", "nonfiction", "non-fiction",
    "history and criticism", "bibliography", "biography", "poetry", "drama",
    "role-playing", "video game", "film adaptation", "screenplay",
    "aerospace engineering", "astronautics", "space engineering",
)

OL_BLOCKED_TITLES = frozenset({
    "short fiction", "complete short fiction", "collected stories", "complete stories",
})

# Classic 20th-century authors whose post-2010 Open Library "first_publish_year" entries are
# posthumous ebook/compilation reprints rather than new 2010-2026 novels.
VINTAGE_AUTHORS_NO_MODERN_OL = frozenset({
    "ray bradbury", "poul anderson", "leigh brackett", "robert sheckley", "mack reynolds",
    "ruthven campbell todd", "isaac asimov", "robert a. heinlein", "arthur c. clarke",
    "philip k. dick", "edgar rice burroughs", "jules verne", "h. g. wells",
    "l. ron hubbard",
})

# Speculative/science-fiction Wikidata P136 genres used to validate non-Wikipedia-category P840 items
SF_GENRE_P136: frozenset[str] = frozenset({
    "Q24925",     # science fiction
    "Q1065742",   # hard science fiction
    "Q468478",    # space opera
    "Q2125597",   # planetary romance
    "Q132311",    # fantasy
    "Q193606",    # speculative fiction
    "Q159719",    # science fantasy
    "Q188473",    # action fiction
    "Q6585139",   # mystery fiction
})


def _http_json(url: str, extra_headers: dict[str, str] | None = None, timeout: int = 25) -> dict[str, Any]:
    hdrs = dict(HEADERS)
    if extra_headers:
        hdrs.update(extra_headers)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception:
            if attempt == 2:
                raise
            time.sleep(0.8 * (attempt + 1))
    return {}


def _to_author_sort(display: str) -> str:
    s = display.strip()
    if "," in s:
        return s
    parts = s.split()
    if len(parts) >= 2:
        return f"{parts[-1]}, {' '.join(parts[:-1])}"
    return s


def _clean_wiki_title(title: str) -> str:
    # Strip Wikipedia disambiguation suffixes like " (novel)", " (short story)", " (book)"
    return re.sub(r"\s+\((?:novel|short story|novella|book|story|series|anthology|collection|poem|1[6-9]\d{2}|20[0-2]\d)[^)]*\)$", "", title.strip(), flags=re.I).strip()


def _parse_wikidata_year(claims: dict[str, Any]) -> int | None:
    years: list[int] = []
    for cl in claims.get("P577") or []:
        dv = ((cl.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(dv, dict) and isinstance(dv.get("time"), str):
            m = re.match(r"^\+?(\d{4})-", dv["time"])
            if m:
                yr = int(m.group(1))
                if 1500 <= yr <= 2026:
                    years.append(yr)
    return min(years) if years else None


def _extract_qids(claims: dict[str, Any], prop: str) -> list[str]:
    out: list[str] = []
    for cl in claims.get(prop) or []:
        dv = ((cl.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        if isinstance(dv, dict) and isinstance(dv.get("id"), str):
            out.append(dv["id"])
    return out


def fetch_wiki_categories_and_qids() -> dict[str, set[str]]:
    """Walk curated Wikipedia Solar System fiction categories and map QID -> set[body_id]."""
    page_to_bodies: dict[str, set[str]] = defaultdict(set)
    for cat, body_id in WIKI_CATEGORY_MAP:
        cmcontinue = None
        while True:
            params: dict[str, Any] = {
                "action": "query",
                "list": "categorymembers",
                "cmtitle": cat,
                "cmtype": "page",
                "cmlimit": 500,
                "format": "json",
            }
            if cmcontinue:
                params["cmcontinue"] = cmcontinue
            data = _http_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params))
            for m in (data.get("query") or {}).get("categorymembers") or []:
                t = m.get("title") or ""
                if not t or t.startswith(("List of ", "Category:", "Template:", "Portal:")):
                    continue
                if t.endswith(" in fiction") or t.endswith(" in science fiction"):
                    continue
                page_to_bodies[t].add(body_id)
            cmcontinue = (data.get("continue") or {}).get("cmcontinue")
            if not cmcontinue:
                break

    print(f"Wikipedia categories yielded {len(page_to_bodies)} unique article titles; resolving QIDs...")
    qid_to_bodies: dict[str, set[str]] = defaultdict(set)
    titles = sorted(page_to_bodies.keys())
    for i in range(0, len(titles), 50):
        batch = titles[i : i + 50]
        params = {
            "action": "query",
            "prop": "pageprops",
            "ppprop": "wikibase_item",
            "titles": "|".join(batch),
            "redirects": 1,
            "format": "json",
        }
        data = _http_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params))
        redir_rev: dict[str, list[str]] = defaultdict(list)
        for r in (data.get("query") or {}).get("redirects") or []:
            redir_rev[r["to"]].append(r["from"])
        for pg in ((data.get("query") or {}).get("pages") or {}).values():
            qid = (pg.get("pageprops") or {}).get("wikibase_item")
            t = pg.get("title")
            if not qid or not t:
                continue
            bset = set(page_to_bodies.get(t, set()))
            for orig in redir_rev.get(t, []):
                bset |= page_to_bodies.get(orig, set())
            qid_to_bodies[qid] |= bset
    print(f"Resolved {len(qid_to_bodies)} Wikipedia pages to Wikidata QIDs.")
    return qid_to_bodies


def fetch_wikidata_direct_qids() -> dict[str, set[str]]:
    """Query Wikidata SPARQL directly for items with P840 (narrative location) on our 41 bodies.

    Avoids joining P31 inside SPARQL (which makes Blazegraph scan millions of Q7725634 triples);
    strict P31 literary-fiction filtering happens immediately afterward via batch `wbgetentities`.
    """
    values_bodies = " ".join(f"wd:{q}" for q in QID_TO_BODY_ID.keys())
    sparql = f"""
    SELECT DISTINCT ?work ?body WHERE {{
      VALUES ?body {{ {values_bodies} }}
      ?work wdt:P840 ?body .
    }}
    """
    url = "https://query.wikidata.org/sparql?" + urllib.parse.urlencode({"query": sparql, "format": "json"})
    data = _http_json(url, extra_headers={"Accept": "application/sparql-results+json"}, timeout=35)
    qid_to_bodies: dict[str, set[str]] = defaultdict(set)
    for row in (data.get("results") or {}).get("bindings") or []:
        wq = row["work"]["value"].rsplit("/", 1)[-1]
        bq = row["body"]["value"].rsplit("/", 1)[-1]
        bid = QID_TO_BODY_ID.get(bq)
        if wq.startswith("Q") and bid:
            qid_to_bodies[wq].add(bid)
    print(f"Wikidata direct SPARQL (P840 narrative location) yielded {len(qid_to_bodies)} candidate QIDs.")
    return qid_to_bodies


def resolve_wikidata_entities(
    qid_to_bodies: dict[str, set[str]],
    wiki_qids: set[str],
    fallback_year_by_qid: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Batch-fetch Wikidata entities, filter strictly to literary fiction, and resolve author labels."""
    qids = sorted(qid_to_bodies.keys())
    entities: dict[str, dict[str, Any]] = {}
    for i in range(0, len(qids), 50):
        batch = qids[i : i + 50]
        params = {
            "action": "wbgetentities",
            "ids": "|".join(batch),
            "props": "labels|claims|sitelinks",
            "languages": "en",
            "format": "json",
        }
        data = _http_json("https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(params))
        for q, ent in (data.get("entities") or {}).items():
            if isinstance(ent, dict) and "missing" not in ent:
                entities[q] = ent

    # Collect author QIDs to batch-resolve names
    author_qids: set[str] = set()
    kept_entities: list[tuple[str, dict[str, Any], set[str], int | None, list[str]]] = []

    for qid, ent in entities.items():
        claims = ent.get("claims") or {}
        p31 = set(_extract_qids(claims, "P31"))
        if p31 & NON_BOOK_P31:
            continue
        allowed_p31 = WIKI_LITERARY_P31 if qid in wiki_qids else DIRECT_FICTION_P31
        if not (p31 & allowed_p31):
            continue

        # Direct Wikidata-only P840 items (not from an English Wikipedia Solar System Fiction
        # category) must have either an English Wikipedia page or a speculative/SF genre P136
        # (prevents 18th-century mythological romances like "Les amours de Mirtil" leaking via Q313 Venus).
        if qid not in wiki_qids:
            has_enwiki = bool(((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title"))
            genres = set(_extract_qids(claims, "P136"))
            if not has_enwiki and not (genres & SF_GENRE_P136):
                continue

        authors = _extract_qids(claims, "P50")
        pub_year = _parse_wikidata_year(claims)
        if pub_year is None and fallback_year_by_qid:
            pub_year = fallback_year_by_qid.get(qid)
        # Require an author AND a valid publication year so entries are clean & chronological
        if not authors or pub_year is None:
            continue

        # Also harvest any additional P840 narrative-location Solar System body links directly from claims
        bset = set(qid_to_bodies.get(qid, set()))
        for bq in _extract_qids(claims, "P840"):
            if bq in QID_TO_BODY_ID:
                bset.add(QID_TO_BODY_ID[bq])

        # Enforce discovery-year floor
        valid_bodies = {
            bid for bid in bset
            if bid in lc.TARGET_BY_ID
            and (lc.TARGET_BY_ID[bid].discovery_year is None or pub_year >= lc.TARGET_BY_ID[bid].discovery_year)
        }
        if not valid_bodies:
            continue

        author_qids.update(authors[:2])
        kept_entities.append((qid, ent, valid_bodies, pub_year, authors[:2]))

    # Batch-resolve author labels
    author_labels: dict[str, str] = {}
    aq_list = sorted(author_qids)
    for i in range(0, len(aq_list), 50):
        batch = aq_list[i : i + 50]
        params = {
            "action": "wbgetentities",
            "ids": "|".join(batch),
            "props": "labels",
            "languages": "en|fr|de|pl|ru|es|it",
            "format": "json",
        }
        data = _http_json("https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(params))
        for q, ent in (data.get("entities") or {}).items():
            lbls = ent.get("labels") or {}
            for lang in ("en", "fr", "de", "pl", "ru", "es", "it"):
                if lang in lbls and lbls[lang].get("value"):
                    author_labels[q] = lbls[lang]["value"]
                    break

    records: list[dict[str, Any]] = []
    for qid, ent, valid_bodies, pub_year, authors in kept_entities:
        en_lbl = ((ent.get("labels") or {}).get("en") or {}).get("value")
        enwiki = ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title")
        raw_title = en_lbl or (enwiki and _clean_wiki_title(enwiki))
        if not raw_title:
            continue
        title = _clean_wiki_title(raw_title)
        title_lower = title.lower()
        if any(bad in title_lower for bad in ("captain underpants",)):
            continue

        names = [author_labels[a] for a in authors if a in author_labels]
        if not names:
            continue
        author_display = " & ".join(names)
        author_sort = _to_author_sort(names[0])

        bodies_list = []
        for bid in sorted(valid_bodies):
            target = lc.TARGET_BY_ID[bid]
            in_title = any(re.search(rf"\b{re.escape(tt)}\b", title_lower) is not None for tt in target.title_tokens)
            # Works explicitly categorized/located on a body in Wikipedia/Wikidata are featured on that world
            bodies_list.append({
                "body_id": bid,
                "relationship": "featured",
                "in_title": in_title,
            })

        source = "Wikipedia / Wikidata" if qid in wiki_qids else "Wikidata"
        wiki_url = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(enwiki.replace(' ', '_'))}" if enwiki else f"https://www.wikidata.org/wiki/{qid}"
        records.append({
            "book_id": f"wd:{qid}",
            "title": title,
            "author": author_display,
            "author_sort": author_sort,
            "pub_year": pub_year,
            "source": source,
            "external_url": wiki_url,
            "bodies": bodies_list,
        })

    print(f"Filtered Wikidata/Wikipedia entities -> {len(records)} verified literary fiction works.")
    return records


def fetch_openlibrary_modern() -> list[dict[str, Any]]:
    """Fetch librarian-curated 2010–2026 Solar System SF works from Open Library (CC0)."""
    by_work: dict[str, dict[str, Any]] = {}

    for body_id, query, required_cues in OL_MODERN_QUERIES:
        target = lc.TARGET_BY_ID.get(body_id)
        if not target:
            continue
        params = {
            "q": query,
            "fields": "key,title,author_name,first_publish_year,subject,language,edition_count,readinglog_count",
            "limit": 100,
        }
        try:
            data = _http_json("https://openlibrary.org/search.json?" + urllib.parse.urlencode(params), timeout=20)
        except Exception as e:
            print(f"  OL query warning ({body_id}): {e}")
            continue

        for doc in data.get("docs") or []:
            key = doc.get("key")
            title = str(doc.get("title") or "").strip()
            authors = doc.get("author_name") or []
            fpy = doc.get("first_publish_year")
            if not key or not title or not authors or not isinstance(fpy, int):
                continue
            if fpy < 2010 or fpy > 2026:
                continue
            if target.discovery_year and fpy < target.discovery_year:
                continue

            # Prefer English works (or untagged language with ASCII Latin title)
            langs = set(doc.get("language") or [])
            if langs and "eng" not in langs:
                continue
            if len(title) < 2 or len(title) > 120:
                continue
            if title.lower().strip() in OL_BLOCKED_TITLES:
                continue
            if any(str(a).strip().lower() in VINTAGE_AUTHORS_NO_MODERN_OL or "ebook" in str(a).lower() for a in authors):
                continue

            subjects = [str(s).lower() for s in (doc.get("subject") or [])]
            subj_only = " | ".join(subjects)
            subj_blob = subj_only + " | " + title.lower()
            if any(bad in subj_blob for bad in OL_BLOCKED_SUBJECT_PATTERNS):
                continue
            # Must explicitly have science-fiction / fiction subjects (not engineering non-fiction)
            if "science fiction" not in subj_only:
                continue
            # If this came from a broad keyword query, require an astronomical/parent cue in OL subjects
            if required_cues and not any(cue in subj_only for cue in required_cues):
                continue

            # Filter out 1-off self-published noise by requiring multiple editions or real reader logs
            ed_count = int(doc.get("edition_count") or 0)
            rl_count = int(doc.get("readinglog_count") or 0)
            if required_cues:
                if ed_count < 2:
                    continue
            elif ed_count < 2 and rl_count < 2:
                continue

            work_id = key.rsplit("/", 1)[-1]
            rec = by_work.get(work_id)
            if rec is None:
                author_display = " & ".join(str(a).strip() for a in authors[:2] if str(a).strip())
                if not author_display:
                    continue
                rec = {
                    "book_id": f"ol:{work_id}",
                    "title": lc.clean_title_display(title),
                    "author": author_display,
                    "author_sort": _to_author_sort(str(authors[0]).strip()),
                    "pub_year": fpy,
                    "source": "Open Library",
                    "external_url": f"https://openlibrary.org{key}",
                    "bodies_map": {},
                }
                by_work[work_id] = rec

            in_title = any(re.search(rf"\b{re.escape(tt)}\b", title.lower()) is not None for tt in target.title_tokens)
            rec["bodies_map"][body_id] = {
                "body_id": body_id,
                "relationship": "featured" if (in_title or not required_cues) else "mentioned",
                "in_title": in_title,
            }
        time.sleep(0.15)

    out: list[dict[str, Any]] = []
    for rec in by_work.values():
        bodies = [rec["bodies_map"][k] for k in sorted(rec["bodies_map"].keys())]
        if not bodies:
            continue
        out.append({
            "book_id": rec["book_id"],
            "title": rec["title"],
            "author": rec["author"],
            "author_sort": rec["author_sort"],
            "pub_year": rec["pub_year"],
            "source": rec["source"],
            "external_url": rec["external_url"],
            "bodies": bodies,
        })
    print(f"Open Library 2010-2026 LCSH/SF yielded {len(out)} verified modern works.")
    return out


WIKI_PLOT_TARGET_LINKS: dict[str, str] = {
    "mercury (planet)": "gcat:001:Mercury",
    "venus": "gcat:002:Venus",
    "mars": "gcat:004:Mars",
    "jupiter": "gcat:005:Jupiter",
    "saturn": "gcat:006:Saturn",
    "uranus": "gcat:007:Uranus",
    "neptune": "gcat:008:Neptune",
    "moon": "gcat:301:Luna",
    "the moon": "gcat:301:Luna",
    "phobos (moon)": "gcat:401:Phobos",
    "deimos (moon)": "gcat:402:Deimos",
    "io (moon)": "gcat:501:Io",
    "europa (moon)": "gcat:502:Europa",
    "ganymede (moon)": "gcat:503:Ganymede",
    "callisto (moon)": "gcat:504:Callisto",
    "titan (moon)": "gcat:606:Titan",
    "enceladus": "gcat:602:Enceladus",
    "iapetus (moon)": "gcat:608:Iapetus",
    "rhea (moon)": "gcat:605:Rhea",
    "dione (moon)": "gcat:604:Dione",
    "tethys (moon)": "gcat:603:Tethys",
    "mimas (moon)": "gcat:601:Mimas",
    "hyperion (moon)": "gcat:607:Hyperion",
    "phoebe (moon)": "gcat:609:Phoebe",
    "titania (moon)": "gcat:703:Titania",
    "oberon (moon)": "gcat:704:Oberon",
    "miranda (moon)": "gcat:705:Miranda",
    "ariel (moon)": "gcat:701:Ariel",
    "umbriel": "gcat:702:Umbriel",
    "umbriel (moon)": "gcat:702:Umbriel",
    "triton (moon)": "gcat:801:Triton",
    "charon (moon)": "gcat:901:Charon",
    "pluto": "gcat:009:Pluto",
    "ceres (dwarf planet)": "gcat:(1):Ceres",
    "4 vesta": "gcat:(4):Vesta",
    "2 pallas": "gcat:(2):Pallas",
    "3 juno": "sbdb:3",
    "433 eros": "gcat:(433):Eros",
    "1566 icarus": "sbdb:1566",
    "eris (dwarf planet)": "gcat:(136199):Eris",
    "90377 sedna": "gcat:(90377):Sedna",
    "halley's comet": "gcat:1P/:Halley",
    "comet encke": "sbdb:2P",
}

WIKI_PLOT_EXPLICIT_PATTERNS: tuple[tuple[str, str], ...] = (
    ("gcat:004:Mars", r"\b(?:on Mars|to Mars|of Mars|planet Mars|Martian colony|Martian surface)\b"),
    ("gcat:301:Luna", r"\b(?:on the Moon|to the Moon|lunar colony|lunar base|lunar surface|Earth's Moon)\b"),
    ("gcat:002:Venus", r"\b(?:on Venus|to Venus|planet Venus|Venusian)\b"),
    ("gcat:001:Mercury", r"\b(?:on Mercury|to Mercury|planet Mercury|Mercurian)\b"),
    ("gcat:005:Jupiter", r"\b(?:on Jupiter|to Jupiter|orbiting Jupiter|planet Jupiter|Jovian)\b"),
    ("gcat:006:Saturn", r"\b(?:on Saturn|to Saturn|orbiting Saturn|planet Saturn|Saturnian)\b"),
    ("gcat:007:Uranus", r"\b(?:on Uranus|to Uranus|orbiting Uranus|planet Uranus|Uranian)\b"),
    ("gcat:008:Neptune", r"\b(?:on Neptune|to Neptune|orbiting Neptune|planet Neptune|Neptunian)\b"),
    ("gcat:009:Pluto", r"\b(?:on Pluto|to Pluto|dwarf planet Pluto|Plutonian)\b"),
    ("gcat:502:Europa", r"\b(?:Jupiter's moon Europa|Jovian moon Europa|on Europa|moon Europa)\b"),
    ("gcat:606:Titan", r"\b(?:Saturn's moon Titan|Saturnian moon Titan|moon Titan)\b"),
    ("gcat:602:Enceladus", r"\bEnceladus\b"),
    ("gcat:(1):Ceres", r"\b(?:dwarf planet Ceres|asteroid Ceres|Ceres Station)\b"),
    ("gcat:503:Ganymede", r"\bGanymede\b"),
    ("gcat:504:Callisto", r"\b(?:Jupiter's moon Callisto|moon Callisto)\b"),
    ("gcat:501:Io", r"\b(?:Jupiter's moon Io|Jovian moon Io)\b"),
    ("gcat:401:Phobos", r"\bPhobos\b"),
    ("gcat:402:Deimos", r"\bDeimos\b"),
    ("gcat:801:Triton", r"\b(?:Neptune's moon Triton|moon Triton)\b"),
    ("gcat:901:Charon", r"\b(?:Pluto's moon Charon|moon Charon)\b"),
)


def fetch_wiki_modern_sf_plots() -> tuple[dict[str, set[str]], dict[str, int]]:
    """Scan Lead + Plot/Premise sections of Wikipedia's 2010–2026 SF novel, Hard SF,
    and Space Opera novel categories for human-disambiguated Solar System wikilinks
    and explicit planetary/lunar plot mentions."""
    cats: list[tuple[str, int | None]] = [(f"Category:{yr} science fiction novels", yr) for yr in range(2010, 2027)] + [
        ("Category:2010s science fiction novels", None),
        ("Category:Hard science fiction novels", None),
        ("Category:Space opera novels", None),
    ]
    novel_titles: set[str] = set()
    title_year: dict[str, int] = {}
    for cat, cat_yr in cats:
        cmcontinue = None
        while True:
            params: dict[str, Any] = {
                "action": "query",
                "list": "categorymembers",
                "cmtitle": cat,
                "cmtype": "page",
                "cmlimit": 500,
                "format": "json",
            }
            if cmcontinue:
                params["cmcontinue"] = cmcontinue
            data = _http_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params))
            for m in (data.get("query") or {}).get("categorymembers") or []:
                t = m.get("title") or ""
                if t and not t.startswith(("List of ", "Category:", "Template:")):
                    novel_titles.add(t)
                    if cat_yr is not None and t not in title_year:
                        title_year[t] = cat_yr
            cmcontinue = (data.get("continue") or {}).get("cmcontinue")
            if not cmcontinue:
                break

    print(f"Scanning Lead/Plot of {len(novel_titles)} modern/hard/space-opera Wikipedia SF novels...")
    qid_to_bodies: dict[str, set[str]] = defaultdict(set)
    qid_year: dict[str, int] = {}
    titles_sorted = sorted(novel_titles)

    for i in range(0, len(titles_sorted), 50):
        batch = titles_sorted[i : i + 50]
        params = {
            "action": "query",
            "prop": "revisions|pageprops",
            "rvprop": "content",
            "rvslots": "main",
            "ppprop": "wikibase_item",
            "titles": "|".join(batch),
            "redirects": 1,
            "format": "json",
        }
        data = _http_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(params), timeout=30)
        for pg in ((data.get("query") or {}).get("pages") or {}).values():
            revs = pg.get("revisions") or []
            qid = (pg.get("pageprops") or {}).get("wikibase_item")
            pg_title = pg.get("title") or ""
            if not revs or not qid:
                continue
            wt = revs[0]["slots"]["main"]["*"]

            # Restrict scan to Lead + Plot / Premise / Synopsis / Setting / Background sections
            # (never Awards, Reception, References, or navboxes)
            sections = re.split(r"\n(==\s*[^=]+==)\n", wt)
            chunks = [sections[0]]
            for idx in range(1, len(sections) - 1, 2):
                heading = sections[idx].strip("= ").lower()
                if any(k in heading for k in ("plot", "premise", "synopsis", "summary", "setting", "background", "story", "world")):
                    chunks.append(sections[idx + 1])
            text = "\n".join(chunks)
            text = re.sub(r"<ref[^>]*>.*?</ref>", " ", text, flags=re.S)
            text = re.sub(r"<ref[^>]*/>", " ", text)

            found: set[str] = set()
            # 1. Human-disambiguated wikilinks
            for link in re.findall(r"\[\[([^|\]]+)(?:\|[^\]]+)?\]\]", text):
                lk = link.split("#", 1)[0].strip().lower()
                if lk in WIKI_PLOT_TARGET_LINKS:
                    found.add(WIKI_PLOT_TARGET_LINKS[lk])

            # 2. Explicit Solar System phrases in cleaned plot prose
            plain = re.sub(r"\{\{[^}]+\}\}", " ", text)
            plain = re.sub(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]", r"\1", plain)
            for bid, pat in WIKI_PLOT_EXPLICIT_PATTERNS:
                if re.search(pat, plain):
                    found.add(bid)

            if found:
                qid_to_bodies[qid] |= found
                if pg_title in title_year and qid not in qid_year:
                    qid_year[qid] = title_year[pg_title]

    print(f"Wikipedia 2010-2026/Hard-SF/Space-Opera plot scanner matched {len(qid_to_bodies)} novel QIDs.")
    return qid_to_bodies, qid_year


def main() -> None:
    wiki_q2b = fetch_wiki_categories_and_qids()
    plot_q2b, plot_qid_year = fetch_wiki_modern_sf_plots()
    wd_q2b = fetch_wikidata_direct_qids()

    merged_q2b: dict[str, set[str]] = defaultdict(set)
    for src_map in (wiki_q2b, plot_q2b, wd_q2b):
        for q, bs in src_map.items():
            merged_q2b[q] |= bs

    wiki_backed_qids = set(wiki_q2b.keys()) | set(plot_q2b.keys())
    wd_records = resolve_wikidata_entities(merged_q2b, wiki_backed_qids, fallback_year_by_qid=plot_qid_year)
    ol_records = fetch_openlibrary_modern()

    # Deduplicate by normalized (title, author), preferring Wikipedia/Wikidata over Open Library
    # and merging body lists if the same work appears in both!
    by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in wd_records + ol_records:
        dk = lc._dedup_key(rec["title"], rec["author_sort"])
        if dk not in by_key:
            by_key[dk] = dict(rec)
            by_key[dk]["_bmap"] = {b["body_id"]: b for b in rec["bodies"]}
        else:
            existing = by_key[dk]
            # Keep earliest verified publication year if close (within 5y)
            if rec["pub_year"] and existing["pub_year"] and rec["pub_year"] < existing["pub_year"]:
                existing["pub_year"] = rec["pub_year"]
            for b in rec["bodies"]:
                bid = b["body_id"]
                if bid not in existing["_bmap"]:
                    existing["_bmap"][bid] = b
                elif b["relationship"] == "featured":
                    existing["_bmap"][bid]["relationship"] = "featured"
                    existing["_bmap"][bid]["in_title"] = existing["_bmap"][bid]["in_title"] or b["in_title"]

    final_books: list[dict[str, Any]] = []
    for rec in by_key.values():
        bmap = rec.pop("_bmap")
        rec["bodies"] = [bmap[k] for k in sorted(bmap.keys())]
        final_books.append(rec)

    final_books.sort(key=lambda b: (b["pub_year"] or 9999, b["title"].lower(), b["book_id"]))
    OUT_PATH.write_text(json.dumps(final_books, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Summary stats
    by_src: dict[str, int] = defaultdict(int)
    post_2010 = 0
    post_2020 = 0
    pre_1865 = 0
    for b in final_books:
        by_src[b["source"]] += 1
        y = b.get("pub_year") or 0
        if y >= 2010:
            post_2010 += 1
        if y >= 2020:
            post_2020 += 1
        if 0 < y < 1865:
            pre_1865 += 1
    print(f"\nWrote {len(final_books)} deduplicated supplemental books to {OUT_PATH}")
    print(f"  By source: {dict(by_src)}")
    print(f"  Pre-1865: {pre_1865} | >=2010: {post_2010} | >=2020: {post_2020}")


if __name__ == "__main__":
    main()
