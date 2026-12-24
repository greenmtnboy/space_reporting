"""Two-phase Science Fiction literary reference pipeline (HathiTrust EF v2.5 + modern SF).

Phase 1 (Discover SF):
  - Fetches the curated 1,206-volume English Science Fiction HathiTrust workset
    (`laurejt/authorless-tms/scifi-metadata.tsv`), deduplicates duplicate editions
    by normalized (title, author), and normalizes display metadata.

Phase 2 (Narrow HathiTrust EF v2.5 scan + disambiguation):
  - Downloads page-level Extracted Features v2.5 `.json.bz2` files (CC BY 4.0)
    from HTRC's `features-2025.04/` tree (`EF_BASES`) with a local disk cache so
    repeat runs finish in seconds. A volume HTRC does not hold is skipped; one
    that cannot be fetched fails the build rather than going missing from it.
  - Matches ~45 off-world Solar System bodies (planets, moons, dwarf planets,
    asteroids, and comets) mapped directly to canonical `celestial_bodies.body_id`s.
  - Disambiguates mythological / geographic / OCR false positives using Penn
    Treebank POS tags (`NNP`/`NNPS`), page-level astronomical cues, parent/sibling
    body cues, and book-level space-context density.

Modern post-2010 bridge:
  - Supplements HathiTrust's pre-2010 digitization cutoff with a small, transparent
    set of landmark post-2010 solar-system SF novels (`source = 'Modern SF Supplement'`,
    `mention_count = NULL` so no quantitative count is ever fabricated).
"""

from __future__ import annotations

import bz2
import concurrent.futures
import csv
import http.client
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pyarrow as pa

HEADERS = {"User-Agent": "compendium.space/1.0 (open solar system atlas; CC BY 4.0 HTRC EF)"}
# HTRC serves the same EF v2.5 tree from both hosts; tried in order.
EF_BASES = (
    "https://data.htrc.illinois.edu/features-2025.04",
    "https://data.analytics.hathitrust.org/features-2025.04",
)
EF_ATTEMPTS = 3
SCIFI_TSV_URL = "https://raw.githubusercontent.com/laurejt/authorless-tms/master/scifi-metadata.tsv"


@dataclass(frozen=True)
class TargetBody:
    body_id: str
    name: str
    category: str
    tokens: tuple[str, ...]
    parent_cues: tuple[str, ...]
    ambiguity: str  # 'low' | 'medium' | 'high' | 'strict_parent'
    title_tokens: tuple[str, ...] = ()
    discovery_year: int | None = None


# ~41 canonical off-world solar system bodies grounded to `celestial_bodies.body_id`
TARGETS: tuple[TargetBody, ...] = (
    # Planets (excluding Earth & Sun to avoid generic noise)
    TargetBody("gcat:001:Mercury", "Mercury", "Planet", ("Mercury",), ("venus", "mars", "sun", "planet", "orbit", "solar", "mercurian"), "high", ("mercury",)),
    TargetBody("gcat:002:Venus", "Venus", "Planet", ("Venus",), ("venusian", "mars", "mercury", "planet", "orbit", "clouds", "atmosphere", "solar"), "medium", ("venus",)),
    TargetBody("gcat:004:Mars", "Mars", "Planet", ("Mars",), ("martian", "phobos", "deimos", "orbit", "planet", "venus", "jupiter", "solar"), "medium", ("mars", "martian")),
    TargetBody("gcat:005:Jupiter", "Jupiter", "Planet", ("Jupiter",), ("jovian", "saturn", "mars", "europa", "ganymede", "io", "callisto", "planet", "orbit", "solar"), "medium", ("jupiter", "jovian")),
    TargetBody("gcat:006:Saturn", "Saturn", "Planet", ("Saturn",), ("saturnian", "titan", "rings", "jupiter", "enceladus", "iapetus", "planet", "orbit", "solar"), "medium", ("saturn",)),
    TargetBody("gcat:007:Uranus", "Uranus", "Planet", ("Uranus",), ("neptune", "saturn", "jupiter", "titania", "oberon", "miranda", "planet", "orbit", "solar"), "low", ("uranus",), 1781),
    TargetBody("gcat:008:Neptune", "Neptune", "Planet", ("Neptune",), ("uranus", "triton", "saturn", "jupiter", "planet", "planets", "orbit", "solar", "telescope"), "medium", ("neptune",), 1846),
    # Earth's Moon (strict astronomical cues to avoid poetic "the moon")
    TargetBody("gcat:301:Luna", "Luna", "Moon", ("Luna", "Moon"), ("lunar", "crater", "craters", "tycho", "mare", "apollo", "orbit", "spaceship", "dome", "airlock", "colony", "tranquility", "selenite", "selenites", "cavorite", "projectile", "telescope"), "strict_parent", ("luna", "moondust", "moon")),
    # Mars moons
    TargetBody("gcat:401:Phobos", "Phobos", "Moon", ("Phobos", "Phobus", "Thuria"), ("mars", "martian", "barsoom", "deimos", "cluros", "moon", "moons", "orbit"), "low", ("phobos", "phobus"), 1877),
    TargetBody("gcat:402:Deimos", "Deimos", "Moon", ("Deimos", "Cluros"), ("mars", "martian", "barsoom", "phobos", "thuria", "moon", "moons", "orbit"), "low", ("deimos",), 1877),
    # Galilean & inner Jovian moons
    TargetBody("gcat:501:Io", "Io", "Moon", ("Io",), ("jupiter", "jovian", "europa", "ganymede", "callisto", "moon", "volcano", "sulfur", "orbit"), "strict_parent", (), 1610),
    TargetBody("gcat:502:Europa", "Europa", "Moon", ("Europa",), ("jupiter", "jovian", "ganymede", "io", "callisto", "moon", "ice", "orbit", "ocean"), "high", ("europa",), 1610),
    TargetBody("gcat:503:Ganymede", "Ganymede", "Moon", ("Ganymede", "Ganymedes"), ("jupiter", "jovian", "europa", "io", "callisto", "moon", "orbit"), "low", ("ganymede",), 1610),
    TargetBody("gcat:504:Callisto", "Callisto", "Moon", ("Callisto", "Calisto"), ("jupiter", "jovian", "europa", "ganymede", "io", "moon", "orbit"), "low", ("callisto", "calisto"), 1610),
    TargetBody("gcat:505:Amalthea", "Amalthea", "Moon", ("Amalthea", "Amaltheia"), ("jupiter", "jovian", "io", "europa", "ganymede", "callisto", "moon", "orbit"), "strict_parent", ("amalthea", "amaltheia"), 1892),
    # Saturn moons
    TargetBody("gcat:606:Titan", "Titan", "Moon", ("Titan",), ("saturn", "saturnian", "enceladus", "iapetus", "japetus", "mimas", "tethys", "dione", "rhea", "hyperion", "methane", "moon", "orbit", "rings"), "high", ("titan",), 1655),
    TargetBody("gcat:602:Enceladus", "Enceladus", "Moon", ("Enceladus",), ("saturn", "saturnian", "titan", "iapetus", "japetus", "mimas", "tethys", "dione", "rhea", "moon", "ice", "orbit"), "low", ("enceladus",), 1789),
    TargetBody("gcat:608:Iapetus", "Iapetus", "Moon", ("Iapetus", "Japetus"), ("saturn", "saturnian", "titan", "enceladus", "mimas", "tethys", "dione", "rhea", "hyperion", "moon", "orbit"), "low", ("iapetus", "japetus"), 1671),
    TargetBody("gcat:605:Rhea", "Rhea", "Moon", ("Rhea",), ("saturn", "saturnian", "titan", "dione", "tethys", "mimas", "enceladus", "hyperion", "iapetus", "japetus", "moon", "orbit"), "strict_parent", (), 1672),
    TargetBody("gcat:604:Dione", "Dione", "Moon", ("Dione",), ("saturn", "saturnian", "titan", "rhea", "tethys", "mimas", "enceladus", "hyperion", "iapetus", "japetus", "moon", "orbit"), "strict_parent", (), 1684),
    TargetBody("gcat:603:Tethys", "Tethys", "Moon", ("Tethys",), ("saturn", "saturnian", "titan", "rhea", "dione", "mimas", "enceladus", "hyperion", "iapetus", "japetus", "moon", "orbit"), "strict_parent", (), 1684),
    TargetBody("gcat:601:Mimas", "Mimas", "Moon", ("Mimas",), ("saturn", "saturnian", "titan", "enceladus", "tethys", "dione", "rhea", "hyperion", "iapetus", "japetus", "moon", "orbit"), "strict_parent", (), 1789),
    TargetBody("gcat:607:Hyperion", "Hyperion", "Moon", ("Hyperion",), ("saturn", "saturnian", "titan", "iapetus", "japetus", "mimas", "enceladus", "tethys", "dione", "rhea", "moon", "orbit"), "strict_parent", (), 1848),
    TargetBody("gcat:609:Phoebe", "Phoebe", "Moon", ("Phoebe", "Phœbe"), ("saturn", "saturnian", "titan", "iapetus", "japetus", "mimas", "enceladus", "tethys", "dione", "rhea", "hyperion", "moon", "orbit"), "strict_parent", (), 1898),
    TargetBody("gcat:610:Janus", "Janus", "Moon", ("Janus",), ("saturn", "saturnian", "titan", "enceladus", "epimetheus", "iapetus", "japetus", "rings", "moon", "orbit"), "strict_parent", ("janus",), 1966),
    # Uranus, Neptune & Pluto moons
    TargetBody("gcat:703:Titania", "Titania", "Moon", ("Titania",), ("uranus", "uranian", "oberon", "miranda", "ariel", "umbriel", "moon", "orbit"), "strict_parent", (), 1787),
    TargetBody("gcat:704:Oberon", "Oberon", "Moon", ("Oberon",), ("uranus", "uranian", "titania", "miranda", "ariel", "umbriel", "moon", "orbit"), "strict_parent", (), 1787),
    TargetBody("gcat:705:Miranda", "Miranda", "Moon", ("Miranda",), ("uranus", "uranian", "titania", "oberon", "ariel", "umbriel", "moon", "orbit"), "strict_parent", (), 1948),
    TargetBody("gcat:701:Ariel", "Ariel", "Moon", ("Ariel",), ("uranus", "uranian", "titania", "oberon", "miranda", "umbriel", "moon", "orbit"), "strict_parent", (), 1851),
    TargetBody("gcat:702:Umbriel", "Umbriel", "Moon", ("Umbriel",), ("uranus", "uranian", "titania", "oberon", "ariel", "miranda", "saturn", "jupiter", "neptune", "titan", "moon", "moons", "orbit"), "strict_parent", (), 1851),
    TargetBody("gcat:801:Triton", "Triton", "Moon", ("Triton",), ("neptune", "neptunian", "pluto", "moon", "orbit"), "high", ("triton",), 1846),
    TargetBody("gcat:901:Charon", "Charon", "Moon", ("Charon",), ("pluto", "plutonian", "kuiper", "orbit"), "strict_parent", ("charon",), 1978),
    # Dwarf planets & major asteroids
    TargetBody("gcat:009:Pluto", "Pluto", "Dwarf Planet / Major World", ("Pluto",), ("neptune", "uranus", "charon", "planet", "orbit", "solar", "kuiper"), "medium", ("pluto",), 1930),
    TargetBody("gcat:(1):Ceres", "Ceres", "Dwarf Planet / Major World", ("Ceres",), ("asteroid", "asteroids", "belt", "vesta", "pallas", "mars", "jupiter", "orbit", "planetoid"), "medium", ("ceres",), 1801),
    TargetBody("gcat:(4):Vesta", "Vesta", "Dwarf Planet / Major World", ("Vesta",), ("asteroid", "asteroids", "belt", "ceres", "pallas", "juno", "orbit", "planetoid"), "high", ("vesta",), 1807),
    TargetBody("gcat:(2):Pallas", "Pallas", "Dwarf Planet / Major World", ("Pallas",), ("asteroid", "asteroids", "belt", "ceres", "vesta", "juno", "orbit", "planetoid"), "strict_parent", (), 1802),
    TargetBody("sbdb:3", "3 Juno", "Asteroid", ("Juno",), ("asteroid", "asteroids", "belt", "ceres", "vesta", "pallas", "planetoid"), "strict_parent", (), 1804),
    TargetBody("gcat:(433):Eros", "Eros", "Asteroid", ("Eros",), ("asteroid", "asteroids", "belt", "orbit", "mars", "planetoid", "spacecraft"), "strict_parent", (), 1898),
    TargetBody("sbdb:1566", "1566 Icarus", "Asteroid", ("Icarus",), ("asteroid", "asteroids", "orbit", "perihelion", "sun", "planetoid"), "strict_parent", (), 1949),
    TargetBody("gcat:(136199):Eris", "Eris", "Dwarf Planet / Major World", ("Eris",), ("pluto", "kuiper", "dwarf", "planet", "orbit", "sedna"), "strict_parent", (), 2005),
    TargetBody("gcat:(90377):Sedna", "Sedna", "Dwarf Planet / Major World", ("Sedna",), ("pluto", "kuiper", "oort", "planetoid", "orbit"), "strict_parent", (), 2003),
    # Famous comets
    TargetBody("gcat:1P/:Halley", "Halley", "Comet", ("Halley",), ("comet", "comets", "tail", "orbit", "perihelion", "solar"), "high", ("halley",), 1705),
    TargetBody("sbdb:2P", "Encke", "Comet", ("Encke",), ("comet", "comets", "orbit", "perihelion"), "strict_parent", (), 1819),
)

# Transparent post-2010 + iconic solar-system SF supplement for works absent from HathiTrust
# digitization. `mention_count` and `page_count` remain NULL so no counts are fabricated.
MODERN_SF_SUPPLEMENT: tuple[dict[str, Any], ...] = (
    {
        "book_id": "modern:the-martian-weir",
        "title": "The Martian",
        "author": "Andy Weir",
        "author_sort": "Weir, Andy",
        "pub_year": 2011,
        "bodies": [
            ("gcat:004:Mars", "featured", True),
            ("gcat:401:Phobos", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:leviathan-wakes-corey",
        "title": "Leviathan Wakes",
        "author": "James S. A. Corey",
        "author_sort": "Corey, James S. A.",
        "pub_year": 2011,
        "bodies": [
            ("gcat:(1):Ceres", "featured", False),
            ("gcat:(433):Eros", "featured", False),
            ("gcat:004:Mars", "featured", False),
            ("gcat:609:Phoebe", "featured", False),
            ("gcat:301:Luna", "mentioned", False),
            ("gcat:503:Ganymede", "mentioned", False),
            ("gcat:006:Saturn", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:calibans-war-corey",
        "title": "Caliban's War",
        "author": "James S. A. Corey",
        "author_sort": "Corey, James S. A.",
        "pub_year": 2012,
        "bodies": [
            ("gcat:503:Ganymede", "featured", False),
            ("gcat:501:Io", "featured", False),
            ("gcat:002:Venus", "featured", False),
            ("gcat:004:Mars", "featured", False),
            ("gcat:301:Luna", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:2312-robinson",
        "title": "2312",
        "author": "Kim Stanley Robinson",
        "author_sort": "Robinson, Kim Stanley",
        "pub_year": 2012,
        "bodies": [
            ("gcat:001:Mercury", "featured", False),
            ("gcat:002:Venus", "featured", False),
            ("gcat:004:Mars", "featured", False),
            ("gcat:606:Titan", "featured", False),
            ("gcat:705:Miranda", "featured", False),
            ("gcat:(1):Ceres", "mentioned", False),
            ("gcat:401:Phobos", "mentioned", False),
            ("gcat:006:Saturn", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:seveneves-stephenson",
        "title": "Seveneves",
        "author": "Neal Stephenson",
        "author_sort": "Stephenson, Neal",
        "pub_year": 2015,
        "bodies": [
            ("gcat:301:Luna", "featured", False),
        ],
    },
    {
        "book_id": "modern:artemis-weir",
        "title": "Artemis",
        "author": "Andy Weir",
        "author_sort": "Weir, Andy",
        "pub_year": 2017,
        "bodies": [
            ("gcat:301:Luna", "featured", False),
        ],
    },
    {
        "book_id": "modern:red-mars-robinson",
        "title": "Red Mars",
        "author": "Kim Stanley Robinson",
        "author_sort": "Robinson, Kim Stanley",
        "pub_year": 1992,
        "bodies": [
            ("gcat:004:Mars", "featured", True),
            ("gcat:401:Phobos", "featured", False),
            ("gcat:402:Deimos", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:green-mars-robinson",
        "title": "Green Mars",
        "author": "Kim Stanley Robinson",
        "author_sort": "Robinson, Kim Stanley",
        "pub_year": 1993,
        "bodies": [
            ("gcat:004:Mars", "featured", True),
            ("gcat:401:Phobos", "mentioned", False),
            ("gcat:402:Deimos", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:blue-mars-robinson",
        "title": "Blue Mars",
        "author": "Kim Stanley Robinson",
        "author_sort": "Robinson, Kim Stanley",
        "pub_year": 1996,
        "bodies": [
            ("gcat:004:Mars", "featured", True),
            ("gcat:001:Mercury", "featured", False),
            ("gcat:002:Venus", "mentioned", False),
            ("gcat:705:Miranda", "featured", False),
            ("gcat:606:Titan", "mentioned", False),
            ("gcat:504:Callisto", "mentioned", False),
            ("gcat:005:Jupiter", "mentioned", False),
            ("gcat:006:Saturn", "mentioned", False),
            ("gcat:703:Titania", "mentioned", False),
            ("gcat:801:Triton", "mentioned", False),
            ("gcat:401:Phobos", "mentioned", False),
            ("gcat:402:Deimos", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:2010-odyssey-two-clarke",
        "title": "2010: Odyssey Two",
        "author": "Arthur C. Clarke",
        "author_sort": "Clarke, Arthur C.",
        "pub_year": 1982,
        "bodies": [
            ("gcat:005:Jupiter", "featured", False),
            ("gcat:502:Europa", "featured", False),
            ("gcat:501:Io", "featured", False),
            ("gcat:503:Ganymede", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:titan-baxter",
        "title": "Titan",
        "author": "Stephen Baxter",
        "author_sort": "Baxter, Stephen",
        "pub_year": 1997,
        "bodies": [
            ("gcat:606:Titan", "featured", True),
            ("gcat:006:Saturn", "featured", False),
        ],
    },
    {
        "book_id": "modern:pushing-ice-reynolds",
        "title": "Pushing Ice",
        "author": "Alastair Reynolds",
        "author_sort": "Reynolds, Alastair",
        "pub_year": 2005,
        "bodies": [
            ("gcat:610:Janus", "featured", False),
            ("gcat:006:Saturn", "featured", False),
            ("gcat:602:Enceladus", "mentioned", False),
            ("gcat:606:Titan", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:the-fated-sky-kowal",
        "title": "The Fated Sky",
        "author": "Mary Robinette Kowal",
        "author_sort": "Kowal, Mary Robinette",
        "pub_year": 2018,
        "bodies": [
            ("gcat:004:Mars", "featured", False),
            ("gcat:301:Luna", "mentioned", False),
        ],
    },
    {
        "book_id": "modern:the-sirens-of-titan-vonnegut",
        "title": "The Sirens of Titan",
        "author": "Kurt Vonnegut",
        "author_sort": "Vonnegut, Kurt",
        "pub_year": 1959,
        "bodies": [
            ("gcat:606:Titan", "featured", True),
            ("gcat:004:Mars", "featured", False),
            ("gcat:001:Mercury", "featured", False),
            ("gcat:006:Saturn", "mentioned", False),
        ],
    },
)

SPACE_CUES = frozenset({
    "orbit", "orbital", "orbits", "orbiting", "planet", "planets", "planetary",
    "moon", "moons", "lunar", "asteroid", "asteroids", "comet", "comets",
    "spacecraft", "spaceship", "rocket", "rockets", "shuttle", "lander",
    "crater", "craters", "gravity", "atmosphere", "vacuum", "airlock", "spacesuit",
    "dome", "domes", "colony", "colonies", "colonists", "astronaut", "astronauts",
    "solar", "sun", "mars", "martian", "jupiter", "jovian", "saturn", "saturnian",
    "venus", "venusian", "mercury", "mercurian", "neptune", "neptunian", "uranus",
    "uranian", "pluto", "plutonian", "telescope", "observatory", "astronomer",
    "astronomy", "trajectory", "satellite", "satellites", "selenite", "selenites",
    "cavorite", "fuel", "thrusters", "propulsion", "kilometers", "km", "surface", "dust",
})

# Explicit astronomical/spaceflight terms that genuinely indicate planetary context
# (excludes ambiguous god names, nautical words, or generic words like "earth"/"surface").
ASTRO_HARD_CUES = frozenset({
    "orbit", "orbital", "orbits", "orbiting", "planet", "planets", "planetary",
    "asteroid", "asteroids", "comet", "comets", "spacecraft", "spaceship",
    "rocket", "rockets", "astronaut", "astronauts", "telescope", "observatory",
    "astronomer", "astronomy", "solar", "satellite", "satellites", "crater", "craters",
    "gravity", "atmosphere", "vacuum", "airlock", "spacesuit", "lunar", "martian",
    "jovian", "saturnian", "venusian", "mercurian", "uranian", "neptunian",
    "plutonian", "kuiper", "perihelion", "planetoid", "selenite", "selenites",
    "cavorite", "moons", "trajectory", "thrusters", "propulsion",
})

MYTH_OR_NONSPACE_CUES = frozenset({
    "zeus", "olympus", "goddess", "gods", "deity", "mythology", "myth",
    "greek", "greeks", "roman", "romans", "temple", "bible",
    "apollo", "athena", "aphrodite", "hera", "hermes", "poseidon", "hades",
    "proteus", "nautilus", "neptuni", "ocean", "sea", "sailor", "mermaid",
    "faerie", "fairy", "shakespeare", "prospero", "midsummer",
    "astrology", "alchemy", "conj", "martis",
    "thermometer", "barometer", "poison", "chemical", "europe", "european",
})

STRICT_PARENT_CORE: dict[str, frozenset[str]] = {
    "gcat:301:Luna": frozenset({"lunar", "crater", "craters", "tycho", "mare", "apollo", "dome", "airlock", "colony", "tranquility", "spacesuit", "spaceship", "rocket", "orbit", "selenite", "selenites", "cavorite", "projectile", "telescope", "observatory"}),
    "gcat:501:Io": frozenset({"jupiter", "jovian", "europa", "ganymede", "callisto"}),
    "gcat:505:Amalthea": frozenset({"jupiter", "jovian", "io", "europa", "ganymede", "callisto"}),
    "gcat:605:Rhea": frozenset({"saturn", "saturnian", "titan", "dione", "tethys", "enceladus"}),
    "gcat:604:Dione": frozenset({"saturn", "saturnian", "titan", "rhea", "tethys", "enceladus"}),
    "gcat:603:Tethys": frozenset({"saturn", "saturnian", "titan", "rhea", "dione", "enceladus"}),
    "gcat:601:Mimas": frozenset({"saturn", "saturnian", "titan", "enceladus", "rings"}),
    "gcat:607:Hyperion": frozenset({"saturn", "saturnian", "titan", "iapetus", "rings"}),
    "gcat:609:Phoebe": frozenset({"saturn", "saturnian", "titan", "iapetus", "japetus", "rings"}),
    "gcat:610:Janus": frozenset({"saturn", "saturnian", "titan", "enceladus", "epimetheus", "iapetus", "rings"}),
    # Uranian moons: require Uranus itself (never let Shakespeare's fairies Titania/Oberon/Ariel/Miranda validate each other!)
    "gcat:703:Titania": frozenset({"uranus", "uranian"}),
    "gcat:704:Oberon": frozenset({"uranus", "uranian"}),
    "gcat:705:Miranda": frozenset({"uranus", "uranian"}),
    "gcat:701:Ariel": frozenset({"uranus", "uranian"}),
    # Umbriel is not a common Shakespearean/human name, but still require outer-planet context (excludes spaceships named Umbriel)
    "gcat:702:Umbriel": frozenset({"uranus", "uranian", "neptune", "saturn", "jupiter", "titan"}),
    # Charon must co-occur with Pluto / Kuiper context (never generic Earth's Moon!)
    "gcat:901:Charon": frozenset({"pluto", "plutonian", "kuiper"}),
    "gcat:(2):Pallas": frozenset({"asteroid", "asteroids", "belt", "ceres", "vesta", "juno", "planetoid"}),
    "sbdb:3": frozenset({"asteroid", "asteroids", "belt", "ceres", "vesta", "pallas", "planetoid"}),
    "gcat:(433):Eros": frozenset({"asteroid", "asteroids", "belt", "planetoid", "orbit", "spacecraft"}),
    "sbdb:1566": frozenset({"asteroid", "asteroids", "perihelion", "orbit", "planetoid"}),
    "gcat:(136199):Eris": frozenset({"pluto", "kuiper", "dwarf", "planet", "sedna"}),
    "gcat:(90377):Sedna": frozenset({"pluto", "kuiper", "oort", "planetoid"}),
    "sbdb:2P": frozenset({"comet", "comets", "perihelion", "orbit"}),
}

TARGET_BY_ID = {t.body_id: t for t in TARGETS}
FIRST_EDITIONS_PATH = Path(__file__).resolve().parent / "literary_first_editions.json"
MANUAL_BOOKS_PATH = Path(__file__).resolve().parent / "literary_manual_books.json"
SUPPLEMENTAL_BOOKS_PATH = Path(__file__).resolve().parent / "literary_supplemental_books.json"
POST45_HT_SF_PATH = Path(__file__).resolve().parent / "literary_post45_hathitrust_sf.tsv"
SF_BASELINE_PATH = Path(__file__).resolve().parent / "literary_sf_baseline.json"


def load_first_editions() -> dict[str, dict[str, Any]]:
    """Load checked-in first-publication year metadata keyed by HathiTrust ID."""
    if not FIRST_EDITIONS_PATH.is_file():
        return {}
    try:
        data = json.loads(FIRST_EDITIONS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_supplemental_books() -> list[dict[str, Any]]:
    """Load verified records first so catalog regeneration cannot replace them."""
    manual = json.loads(MANUAL_BOOKS_PATH.read_text(encoding="utf-8"))
    if not SUPPLEMENTAL_BOOKS_PATH.is_file():
        return manual
    try:
        data = json.loads(SUPPLEMENTAL_BOOKS_PATH.read_text(encoding="utf-8"))
        return manual + data if isinstance(data, list) else manual
    except (OSError, ValueError):
        return manual


def load_post45_hathitrust_sf() -> list[dict[str, Any]]:
    """Load checked-in Post45 x Hathifiles verified Solar System SF volumes."""
    if not POST45_HT_SF_PATH.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with POST45_HT_SF_PATH.open("r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f, delimiter="\t"):
                htid = (r.get("htid") or "").strip()
                title = (r.get("title") or "").strip()
                author_sort = (r.get("author_sort") or "").strip()
                yr_raw = (r.get("pub_year") or "").strip()
                if not htid or not title:
                    continue
                rows.append(
                    {
                        "htid": htid,
                        "work_id": (r.get("work_id") or "").strip() or None,
                        "pub_year": int(yr_raw) if yr_raw.isdigit() else None,
                        "author_sort": author_sort,
                        "title": title,
                    }
                )
    except Exception:
        return []
    return rows


def load_sf_baseline() -> dict[str, Any]:
    """Load checked-in Post45 x Open Library annual English SF publication denominator (1800-2025)."""
    if not SF_BASELINE_PATH.is_file():
        return {}
    try:
        data = json.loads(SF_BASELINE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


PROVENANCE_PATH = Path(__file__).resolve().parent / "literary_provenance.json"


def load_literary_provenance() -> dict[str, Any]:
    """Load the structured provenance ledger documenting verified earliest mentions,
    ruled-out counterexamples, translation caveats, and pipeline audits."""
    if not PROVENANCE_PATH.is_file():
        return {"earliest_mentions": [], "ruled_out_and_caveats": [], "pipeline_audits": []}
    try:
        data = json.loads(PROVENANCE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _cache_dir() -> Path:
    env = os.environ.get("LITERARY_CACHE_DIR") or os.environ.get("GCAT_CACHE_DIR")
    base = Path(env) / "htrc_ef_v25" if env else Path.home() / ".cache" / "space_reporting" / "htrc_ef_v25"
    base.mkdir(parents=True, exist_ok=True)
    return base


def stubby_path(htid: str) -> str:
    prefix, rest = htid.split(".", 1)
    clean = rest.replace(":", "+").replace("/", "=").replace(".", ",")
    sub = clean[::3]
    return f"{prefix}/{sub}/{prefix}.{clean}.json.bz2"


_GEN_SUFFIX_RE = re.compile(r"(?:,\s*|\s+)(Jr|Sr|II|III|IV)\.?$", re.I)


def clean_author_display(raw: str) -> str:
    s = raw.strip()
    s = re.sub(r"(?<!\b[A-Z])\.$", "", s).strip()
    if not s:
        return "Unknown"
    # Handle "Benford, Gregory and David Brin" -> "Gregory Benford & David Brin"
    if " and " in s and "," in s.split(" and ", 1)[0]:
        first, rest = s.split(" and ", 1)
        return f"{clean_author_display(first)} & {clean_author_display(rest)}"
    # Preserve generational suffix ("Jr.", "Sr.", "III") at the end instead of flipping it to the front
    suffix = ""
    m_suf = _GEN_SUFFIX_RE.search(s)
    if m_suf:
        suf_tok = m_suf.group(1)
        suffix = f" {suf_tok}." if suf_tok.lower() in ("jr", "sr") else f" {suf_tok.upper()}"
        s = s[: m_suf.start()].strip()
    # Handle "Clarke, Arthur C." -> "Arthur C. Clarke"
    if "," in s:
        parts = [p.strip() for p in s.split(",", 1)]
        if len(parts) == 2 and parts[0] and parts[1]:
            return f"{parts[1]} {parts[0]}{suffix}".strip()
    return f"{s}{suffix}".strip()


VALID_WORK_TYPES = frozenset({"novel", "short_story", "collection", "didactic_dialogue"})
_COLLECTION_TITLE_RE = re.compile(
    r"\b(stories|tales|anthology|omnibus|collected|short fiction|novellas|"
    r"driftglass|the rest of the robots|women as demons|tales of ten worlds|"
    r"all around the moon|interplanetary hunter|the martian chronicles|i,\s*robot)\b",
    re.I,
)


def classify_work_type(title: str, explicit: str | None = None) -> str:
    """Classify a literary work as novel, short_story, collection, or didactic_dialogue."""
    if explicit and explicit in VALID_WORK_TYPES:
        return explicit
    if _COLLECTION_TITLE_RE.search(title or ""):
        return "collection"
    return "novel"


def clean_title_display(raw: str) -> str:
    s = raw.strip()
    s = re.sub(r"\s+[:;/]\s*$", "", s)
    s = re.sub(r"\.$", "", s)
    return s.strip()


_SURNAME_PARTICLES = frozenset({"van", "von", "le", "la", "de", "del", "di", "du", "da", "st", "saint"})
# Verified pen-name / real-name equivalences where the same novel appears under both names
_AUTHOR_PSEUDONYMS: dict[str, str] = {
    "youd": "christopher",  # Samuel Youd = John Christopher (The Lotus Caves, 1969)
}
# Verified alternate-title equivalences for the exact same novel (normalized title, canonical surname)
_ALT_TITLE_CANONICAL: dict[tuple[str, str], tuple[str, str]] = {
    ("pawns of null a", "vogt"): ("players of null a", "vogt"),  # A. E. van Vogt (1948/1956)
    ("mass effect revelation", "karpyshyn"): ("revelation", "karpyshyn"),  # Drew Karpyshyn (2007)
}


def _extract_author_surnames(author: str) -> tuple[str, ...]:
    """Return sorted canonical author surnames, resilient to 'Last, First', 'First Last, Jr.',
    compound particles ('van Vogt' / 'Vogt, A. E. van', 'Le Guin' / 'Guin, Ursula K. Le'),
    co-author order ('Benford & Brin' vs 'Brin & Benford'), and known pen names."""
    if not author:
        return ("",)
    chunks = re.split(r"\s*(?:&|;|\band\b)\s*", author.strip(), flags=re.I)
    surnames: set[str] = set()
    for chunk in chunks:
        c = chunk.strip()
        if not c:
            continue
        c = _GEN_SUFFIX_RE.sub("", c).strip()
        if "," in c:
            # "Van Vogt, A. E." / "Le Guin, Ursula K." / "Vogt, A. E. van"
            raw_last = c.split(",", 1)[0]
            toks = re.findall(r"[a-z0-9]+", raw_last.lower())
            while len(toks) > 1 and toks[0] in _SURNAME_PARTICLES:
                toks = toks[1:]
            surname = toks[-1] if toks else ""
        else:
            # "Kurt Vonnegut" / "A. E. van Vogt" / "Ursula K. Le Guin"
            toks = re.findall(r"[a-z0-9]+", c.lower())
            surname = toks[-1] if toks else ""
        if surname:
            surname = _AUTHOR_PSEUDONYMS.get(surname, surname)
            surnames.add(surname)
    return tuple(sorted(surnames)) if surnames else ("",)


def _normalize_dedup_title(title: str) -> str:
    base = title.strip()
    # Strip long subtitles after ":" or ";" so identical works with/without subtitles deduplicate,
    # while keeping short prefixes like "2001: a space odyssey" intact.
    for sep in (":", ";"):
        if sep in base:
            prefix = base.split(sep, 1)[0].strip()
            if len(re.sub(r"[^a-z0-9]+", "", prefix.lower())) >= 10:
                base = prefix
                break
    t = re.sub(r"[^a-z0-9]+", " ", base.lower()).strip()
    t = re.sub(r"^(the|a|an)\s+", "", t)
    return t[:48]


def _dedup_keys(title: str, author: str) -> list[tuple[str, str]]:
    """Return all canonical (normalized_title, surname) dedup keys for a work so co-authored
    and alternate-title records match reliably across HTRC, Post45, and Wikidata."""
    full_t = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    full_t = re.sub(r"^(the|a|an)\s+", "", full_t)[:48]
    t = _normalize_dedup_title(title)
    keys: list[tuple[str, str]] = []
    for surname in _extract_author_surnames(author):
        if (full_t, surname) in _ALT_TITLE_CANONICAL:
            k = _ALT_TITLE_CANONICAL[(full_t, surname)]
        else:
            k = _ALT_TITLE_CANONICAL.get((t, surname), (t, surname))
        if k not in keys:
            keys.append(k)
    return keys


def _dedup_key(title: str, author: str) -> tuple[str, str]:
    return _dedup_keys(title, author)[0]


def _parse_pub_year(val: Any) -> int | None:
    if val is None:
        return None
    m = re.search(r"\b(1[789]\d{2}|20[0-2]\d)\b", str(val))
    return int(m.group(1)) if m else None


def _download_ef_volume(htid: str) -> bytes | None:
    """The volume's EF file, or None when HTRC answers that it has none.

    Raises when no host gives an answer: an outage is not a missing volume.
    """
    path = stubby_path(htid)
    errors: list[str] = []
    for attempt in range(EF_ATTEMPTS):
        if attempt:
            time.sleep(2**attempt)
        for base in EF_BASES:
            try:
                req = urllib.request.Request(f"{base}/{path}", headers=HEADERS)
                with urllib.request.urlopen(req, timeout=25) as resp:
                    raw = resp.read()
                bz2.decompress(raw)
                return raw
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    return None
                errors.append(f"{base}: {exc}")
            except (OSError, EOFError, ValueError, http.client.HTTPException) as exc:
                errors.append(f"{base}: {exc!r}")
    raise RuntimeError(
        f"HathiTrust EF volume {htid} could not be fetched; refusing to build the "
        f"literary tables without it. {'; '.join(errors[-len(EF_BASES):])}"
    )


def _fetch_ef_volume_cached(htid: str, cache_dir: Path) -> dict | None:
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", htid) + ".json.bz2"
    cached = cache_dir / safe_name
    if cached.is_file():
        try:
            return json.loads(bz2.decompress(cached.read_bytes()))
        except (OSError, EOFError, ValueError):
            pass  # truncated by an interrupted run: fetch it again
    raw = _download_ef_volume(htid)
    if raw is None:
        return None
    # Both literary ingests fill this cache, possibly at once.
    partial = cached.with_name(f"{cached.name}.{os.getpid()}.partial")
    partial.write_bytes(raw)
    os.replace(partial, cached)
    return json.loads(bz2.decompress(raw))


def _analyze_volume(
    htid: str,
    author_sort: str,
    raw_title: str,
    cache_dir: Path,
    first_editions: dict[str, dict[str, Any]] | None = None,
) -> dict | None:
    doc = _fetch_ef_volume_cached(htid, cache_dir)
    if not doc:
        return None

    meta = doc.get("metadata") or {}
    edition_year = _parse_pub_year(meta.get("pubDate"))
    fe_rec = (first_editions or {}).get(htid) or {}
    raw_first = fe_rec.get("first_pub_year")
    first_pub_year = int(raw_first) if isinstance(raw_first, int) else None
    first_pub_year_source = fe_rec.get("source") if first_pub_year is not None else None
    # Canonical display/timeline year prefers verified original first-publication year over reprint scan year
    pub_year = first_pub_year if first_pub_year is not None else edition_year

    pages = (doc.get("features") or {}).get("pages") or []
    total_pages = len(pages)
    if total_pages == 0:
        return None

    book_space_pages = 0
    page_caches: list[tuple[int, dict[str, dict[str, int]], set[str]]] = []
    for p in pages:
        seq = int(p.get("seq") or 0)
        body = p.get("body") or {}
        tpc = body.get("tokenPosCount") or {}
        if not tpc:
            continue
        lower_words = {tok.lower() for tok in tpc.keys()}
        if len(lower_words & SPACE_CUES) >= 3:
            book_space_pages += 1
        page_caches.append((seq, tpc, lower_words))

    space_ratio = book_space_pages / max(1, total_pages)
    title = clean_title_display(raw_title)
    title_lower = title.lower()
    author_display = clean_author_display(author_sort)

    refs: list[dict[str, Any]] = []
    for target in TARGETS:
        # An astronomical body cannot be referenced before its historical discovery year.
        # (Uses original first_pub_year when known, otherwise edition_year.)
        if target.discovery_year is not None and pub_year is not None and pub_year < target.discovery_year:
            continue

        confident_mentions = 0
        confident_pages: list[int] = []
        parent_cue_pages = 0
        hard_astro_pages = 0
        strong_enum_pages = 0
        confidence_sum = 0.0
        alias_counts: dict[str, int] = {}

        strict_core = STRICT_PARENT_CORE.get(target.body_id)
        parent_set = set(target.parent_cues)
        target_lower = {tok.lower() for tok in target.tokens}

        for seq, tpc, lower_words in page_caches:
            page_nnp = 0
            page_any = 0
            page_tok_counts: dict[str, int] = {}
            for tok in target.tokens:
                pos_map = tpc.get(tok)
                if not pos_map:
                    continue
                c_all = sum(pos_map.values())
                c_nnp = pos_map.get("NNP", 0) + pos_map.get("NNPS", 0)
                # For "Moon" under Luna, require explicit NNP + space-flight book density
                if target.body_id == "gcat:301:Luna" and tok == "Moon":
                    if space_ratio < 0.08 or c_nnp == 0:
                        continue
                    page_nnp += c_nnp
                    page_any += c_nnp
                    page_tok_counts[tok] = page_tok_counts.get(tok, 0) + c_nnp
                else:
                    page_any += c_all
                    page_nnp += c_nnp
                    eff_tok = c_nnp if target.ambiguity in ("high", "strict_parent") else (c_nnp or c_all)
                    if eff_tok > 0:
                        page_tok_counts[tok] = page_tok_counts.get(tok, 0) + eff_tok

            if page_any == 0:
                continue

            if target.ambiguity in ("high", "strict_parent"):
                effective = page_nnp
            else:
                effective = page_nnp or page_any
            if effective == 0:
                continue

            # Exclude the target's own token so a planet's own name never self-boosts space_overlap
            other_words = lower_words - target_lower
            space_overlap = len(other_words & SPACE_CUES)
            hard_astro_overlap = len(other_words & ASTRO_HARD_CUES)
            parent_overlap = len(other_words & parent_set)
            myth_overlap = len(other_words & MYTH_OR_NONSPACE_CUES)

            if strict_core is not None:
                # Must have explicit astronomical parent cue on the page
                if len(other_words & strict_core) == 0:
                    continue
                # For Umbriel without explicit "uranus" on the page, also require astronomical mechanics cue
                if target.body_id == "gcat:702:Umbriel" and not (other_words & {"uranus", "uranian"}):
                    if hard_astro_overlap == 0:
                        continue

            # Even low-ambiguity mythological names (Ganymede, Uranus, Phobos, Iapetus) need at least
            # one space or parent cue on the page so isolated classical/mythic references never leak.
            if target.ambiguity == "low" and space_overlap == 0 and parent_overlap == 0:
                continue

            score = 0.0
            if target.ambiguity == "low":
                score += 0.56
            elif target.ambiguity == "medium":
                score += 0.26
            elif target.ambiguity == "high":
                score += 0.08
            else:  # strict_parent (already passed strict_core check)
                score += 0.22

            score += min(0.35, space_overlap * 0.09)
            score += min(0.40, parent_overlap * 0.22)
            score += min(0.20, space_ratio * 0.50)

            # Penalize mythological / nautical / astrological pages unless strong hard astronomical cues exist
            if myth_overlap >= 2 and hard_astro_overlap < 2:
                score -= 0.45
            elif myth_overlap >= 1 and hard_astro_overlap == 0 and target.ambiguity in ("medium", "high"):
                score -= 0.30

            threshold = (
                0.50
                if target.ambiguity == "low"
                else 0.55
                if target.ambiguity == "medium"
                else 0.62
            )
            if score >= threshold:
                confident_mentions += effective
                confident_pages.append(seq)
                confidence_sum += min(1.0, score)
                for tok_k, tok_v in page_tok_counts.items():
                    alias_counts[tok_k] = alias_counts.get(tok_k, 0) + tok_v
                if parent_overlap > 0:
                    parent_cue_pages += 1
                if hard_astro_overlap > 0:
                    hard_astro_pages += 1
                if (
                    parent_overlap >= 3
                    and hard_astro_overlap >= 1
                    and score >= 0.80
                    and target.body_id != "gcat:301:Luna"
                ):
                    strong_enum_pages += 1

        # Book-level sanity gate for high-ambiguity terms (require at least 1 parent cue
        # across the book so non-space novels like "Titan's Daughter" or "Body of Glass" never leak!)
        if target.ambiguity in ("high", "strict_parent") and parent_cue_pages == 0:
            continue

        # Non-space books (space_ratio < 0.03) must have both an explicit parent cue and a hard
        # astronomical cue (e.g. "orbit", "planet", "telescope") to prevent fantasy/mythology leaks
        # while still preserving genuine astronomical metaphors (e.g. Verne's Uranus/Neptune orbit).
        if space_ratio < 0.03 and (parent_cue_pages == 0 or hard_astro_pages == 0):
            continue

        # Require >=2 mentions for medium/high/strict terms, or >=1 for unambiguous bodies
        # (Phobos, Ganymede, etc.), Umbriel, or a single high-confidence astronomical enumeration
        # page (e.g. Verne listing all 8 Saturnian moons on one page of Off on a Comet!).
        min_mentions = (
            1
            if (
                target.ambiguity == "low"
                or target.body_id == "gcat:702:Umbriel"
                or strong_enum_pages >= 1
            )
            else 2
        )
        if confident_mentions < min_mentions:
            continue

        in_title = any(
            re.search(rf"\b{re.escape(tt)}\b", title_lower) is not None
            for tt in target.title_tokens
        )
        # Do not let generic "moon" in title mark Luna as featured unless lunar mentions are strong
        if target.body_id == "gcat:301:Luna" and in_title and confident_mentions < 10:
            in_title = False

        relationship = (
            "featured"
            if (in_title or (confident_mentions >= 15 and len(confident_pages) >= 6))
            else "mentioned"
        )
        avg_conf = round(min(0.99, confidence_sum / max(1, len(confident_pages))), 3)

        matched_alias = (
            max(alias_counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
            if alias_counts
            else target.name
        )

        refs.append(
            {
                "book_id": f"ht:{htid}",
                "body_id": target.body_id,
                "body_name": target.name,
                "body_category": target.category,
                "relationship": relationship,
                "mention_count": confident_mentions,
                "page_count": len(confident_pages),
                "parent_cue_pages": parent_cue_pages,
                "confidence": avg_conf,
                "in_title": in_title,
                "source": "HathiTrust EF v2.5",
                "matched_alias": matched_alias,
            }
        )

    if not refs:
        return None

    return {
        "book": {
            "book_id": f"ht:{htid}",
            "htid": htid,
            "title": title,
            "author": author_display,
            "author_sort": author_sort.strip(),
            "pub_year": pub_year,
            "first_pub_year": first_pub_year,
            "edition_year": edition_year,
            "first_pub_year_source": first_pub_year_source,
            "work_type": classify_work_type(title),
            "page_count": total_pages,
            "space_page_ratio": round(space_ratio, 3),
            "referenced_body_count": len(refs),
            "total_body_mentions": sum(r["mention_count"] for r in refs),
            "source": "HathiTrust EF v2.5",
            "hathitrust_url": f"https://babel.hathitrust.org/cgi/pt?id={htid}",
        },
        "refs": refs,
    }


def build_literary_tables(max_workers: int = 16) -> tuple[pa.Table, pa.Table]:
    """Run the two-phase SF discovery + HathiTrust EF v2.5 scan and return
    (books_table, references_table)."""
    cache_dir = _cache_dir()
    first_editions = load_first_editions()

    # Phase 1: load & deduplicate curated SF workset
    req = urllib.request.Request(SCIFI_TSV_URL, headers=HEADERS)
    raw_tsv = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    rows = list(csv.DictReader(io.StringIO(raw_tsv), delimiter="\t"))

    candidates: list[tuple[str, str, str]] = []
    seen_htids: set[str] = set()
    seen_works: set[tuple[str, str]] = set()
    for r in rows:
        htid = (r.get("HathiTrust ID") or "").strip()
        author = (r.get("Author") or "").strip()
        title = (r.get("Volume Title") or "").strip()
        if not htid or not title or htid in seen_htids:
            continue
        dks = _dedup_keys(title, author)
        if any(dk in seen_works for dk in dks):
            continue
        seen_htids.add(htid)
        seen_works.update(dks)
        candidates.append((htid, author, title))

    # Phase 1b: append Post45 x Hathifiles verified SF volumes (with exact ISFDB first_pub_year)
    for p45 in load_post45_hathitrust_sf():
        htid = p45["htid"]
        author = p45["author_sort"]
        title = p45["title"]
        if htid in seen_htids:
            continue
        dks = _dedup_keys(title, author)
        if any(dk in seen_works for dk in dks):
            continue
        seen_htids.add(htid)
        seen_works.update(dks)
        if p45["pub_year"] is not None and htid not in first_editions:
            first_editions[htid] = {
                "first_pub_year": p45["pub_year"],
                "source": "Post45 / ISFDB",
            }
        candidates.append((htid, author, title))

    # Phase 2: narrow HathiTrust EF v2.5 parallel scan
    books_list: list[dict[str, Any]] = []
    refs_list: list[dict[str, Any]] = []
    books_by_dk: dict[tuple[str, str], dict[str, Any]] = {}
    ref_keys_by_book: dict[str, set[str]] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_analyze_volume, h, a, t, cache_dir, first_editions) for h, a, t in candidates]
        for fut in concurrent.futures.as_completed(futs):
            try:
                res = fut.result()
            except Exception:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
            if not res:
                continue
            b = res["book"]
            dks = _dedup_keys(b["title"], f"{b['author_sort']} & {b['author']}")
            books_list.append(b)
            refs_list.extend(res["refs"])
            for dk in dks:
                books_by_dk[dk] = b
            ref_keys_by_book[b["book_id"]] = {r["body_id"] for r in res["refs"]}

    # Every volume a 404 means HTRC moved the tree, not that it lost the corpus.
    if candidates and not books_list:
        raise RuntimeError(f"No HathiTrust EF volume was found under {EF_BASES}")

    # Phase 3a: Layer automated Wikipedia / Wikidata / Open Library supplemental works
    # (closes pre-1865 classic, 20th-century non-HTRC, and 2010–2026 modern SF gaps)
    for entry in load_supplemental_books():
        dks = _dedup_keys(entry["title"], f"{entry['author_sort']} & {entry.get('author') or ''}")
        pub_year = entry.get("pub_year")
        src = str(entry.get("source") or "Wikipedia / Wikidata")
        existing_book = next((books_by_dk[dk] for dk in dks if dk in books_by_dk), None)
        if existing_book is not None:
            # Backfill missing first_pub_year on HathiTrust volume if Wikidata/OL has a valid earlier year
            if (
                existing_book.get("first_pub_year") is None
                and isinstance(pub_year, int)
                and (existing_book.get("edition_year") is None or pub_year <= existing_book["edition_year"])
            ):
                existing_book["first_pub_year"] = pub_year
                existing_book["pub_year"] = pub_year
                existing_book["first_pub_year_source"] = src
            # Merge any missing body references from the duplicate record (e.g. The Lathe of Heaven -> Luna + Mars)
            bid_existing = existing_book["book_id"]
            existing_set = ref_keys_by_book.setdefault(bid_existing, set())
            merged = 0
            eff_year = existing_book.get("pub_year") or pub_year
            for b_info in entry.get("bodies") or []:
                body_id = b_info.get("body_id")
                if not body_id or body_id in existing_set:
                    continue
                target = TARGET_BY_ID.get(body_id)
                if not target:
                    continue
                if target.discovery_year is not None and isinstance(eff_year, int) and eff_year < target.discovery_year:
                    continue
                existing_set.add(body_id)
                refs_list.append(
                    {
                        "book_id": bid_existing,
                        "body_id": body_id,
                        "body_name": target.name,
                        "body_category": target.category,
                        "relationship": b_info.get("relationship") or "mentioned",
                        "mention_count": None,
                        "page_count": None,
                        "parent_cue_pages": 0,
                        "confidence": 1.0,
                        "in_title": bool(b_info.get("in_title")),
                        "source": src,
                        "matched_alias": b_info.get("matched_alias"),
                    }
                )
                merged += 1
            if merged:
                existing_book["referenced_body_count"] = len(existing_set)
            for dk in dks:
                books_by_dk.setdefault(dk, existing_book)
            continue

        entry_refs: list[dict[str, Any]] = []
        seen_bids: set[str] = set()
        for b_info in entry.get("bodies") or []:
            body_id = b_info.get("body_id")
            if not body_id or body_id in seen_bids:
                continue
            target = TARGET_BY_ID.get(body_id)
            if not target:
                continue
            if target.discovery_year is not None and isinstance(pub_year, int) and pub_year < target.discovery_year:
                continue
            seen_bids.add(body_id)
            entry_refs.append(
                {
                    "book_id": entry["book_id"],
                    "body_id": body_id,
                    "body_name": target.name,
                    "body_category": target.category,
                    "relationship": b_info.get("relationship") or "featured",
                    "mention_count": None,
                    "page_count": None,
                    "parent_cue_pages": 0,
                    "confidence": 1.0,
                    "in_title": bool(b_info.get("in_title")),
                    "source": src,
                    "matched_alias": b_info.get("matched_alias"),
                }
            )
        if entry_refs:
            book_rec = {
                "book_id": entry["book_id"],
                "htid": None,
                "title": entry["title"],
                "author": entry["author"],
                "author_sort": entry["author_sort"],
                "pub_year": pub_year,
                "first_pub_year": pub_year,
                "edition_year": pub_year,
                "first_pub_year_source": src,
                "work_type": classify_work_type(entry["title"], entry.get("work_type")),
                "page_count": None,
                "space_page_ratio": None,
                "referenced_body_count": len(entry_refs),
                "total_body_mentions": None,
                "source": src,
                "hathitrust_url": None,
            }
            books_list.append(book_rec)
            refs_list.extend(entry_refs)
            for dk in dks:
                books_by_dk[dk] = book_rec
            ref_keys_by_book[book_rec["book_id"]] = seen_bids

    # Phase 3b: Layer curated landmark MODERN_SF_SUPPLEMENT (merging extra multi-world links
    # like Blue Mars -> Miranda or Leviathan Wakes -> Ceres/Eros/Phoebe onto existing entries!)
    for entry in MODERN_SF_SUPPLEMENT:
        dks = _dedup_keys(entry["title"], f"{entry['author_sort']} & {entry.get('author') or ''}")
        existing_book = next((books_by_dk[dk] for dk in dks if dk in books_by_dk), None)
        if existing_book is not None:
            bid_existing = existing_book["book_id"]
            existing_set = ref_keys_by_book.setdefault(bid_existing, set())
            added = 0
            for body_id, rel, in_title in entry["bodies"]:
                if body_id in existing_set:
                    continue
                target = TARGET_BY_ID.get(body_id)
                if not target:
                    continue
                existing_set.add(body_id)
                refs_list.append(
                    {
                        "book_id": bid_existing,
                        "body_id": body_id,
                        "body_name": target.name,
                        "body_category": target.category,
                        "relationship": rel,
                        "mention_count": None,
                        "page_count": None,
                        "parent_cue_pages": 0,
                        "confidence": 1.0,
                        "in_title": in_title,
                        "source": "Modern SF Supplement",
                        "matched_alias": None,
                    }
                )
                added += 1
            if added:
                existing_book["referenced_body_count"] = len(existing_set)
            continue

        entry_refs = []
        seen_bids = set()
        for body_id, rel, in_title in entry["bodies"]:
            target = TARGET_BY_ID.get(body_id)
            if not target or body_id in seen_bids:
                continue
            seen_bids.add(body_id)
            entry_refs.append(
                {
                    "book_id": entry["book_id"],
                    "body_id": body_id,
                    "body_name": target.name,
                    "body_category": target.category,
                    "relationship": rel,
                    "mention_count": None,
                    "page_count": None,
                    "parent_cue_pages": 0,
                    "confidence": 1.0,
                    "in_title": in_title,
                    "source": "Modern SF Supplement",
                    "matched_alias": None,
                }
            )
        if entry_refs:
            book_rec = {
                "book_id": entry["book_id"],
                "htid": None,
                "title": entry["title"],
                "author": entry["author"],
                "author_sort": entry["author_sort"],
                "pub_year": entry["pub_year"],
                "first_pub_year": entry["pub_year"],
                "edition_year": entry["pub_year"],
                "first_pub_year_source": "Modern SF Supplement",
                "work_type": classify_work_type(entry["title"], entry.get("work_type")),
                "page_count": None,
                "space_page_ratio": None,
                "referenced_body_count": len(entry_refs),
                "total_body_mentions": None,
                "source": "Modern SF Supplement",
                "hathitrust_url": None,
            }
            books_list.append(book_rec)
            refs_list.extend(entry_refs)
            for dk in dks:
                books_by_dk[dk] = book_rec
            ref_keys_by_book[book_rec["book_id"]] = seen_bids

    # Sort deterministically for clean diffs & Parquet compression
    books_list.sort(
        key=lambda b: (
            -(b["total_body_mentions"] or 0),
            -(b["referenced_body_count"] or 0),
            b["pub_year"] or 9999,
            b["title"].lower(),
        )
    )
    refs_list.sort(
        key=lambda r: (
            r["body_id"],
            0 if r["relationship"] == "featured" else 1,
            -(r["mention_count"] or 0),
            r["book_id"],
        )
    )

    books_schema = pa.schema(
        [
            ("book_id", pa.string()),
            ("htid", pa.string()),
            ("title", pa.string()),
            ("author", pa.string()),
            ("author_sort", pa.string()),
            ("pub_year", pa.int64()),
            ("first_pub_year", pa.int64()),
            ("edition_year", pa.int64()),
            ("first_pub_year_source", pa.string()),
            ("work_type", pa.string()),
            ("page_count", pa.int64()),
            ("space_page_ratio", pa.float64()),
            ("referenced_body_count", pa.int64()),
            ("total_body_mentions", pa.int64()),
            ("source", pa.string()),
            ("hathitrust_url", pa.string()),
        ]
    )
    refs_schema = pa.schema(
        [
            ("book_id", pa.string()),
            ("body_id", pa.string()),
            ("body_name", pa.string()),
            ("body_category", pa.string()),
            ("relationship", pa.string()),
            ("mention_count", pa.int64()),
            ("page_count", pa.int64()),
            ("parent_cue_pages", pa.int64()),
            ("confidence", pa.float64()),
            ("in_title", pa.bool_()),
            ("source", pa.string()),
            ("matched_alias", pa.string()),
        ]
    )

    def _to_table(records: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
        cols = {field.name: [rec.get(field.name) for rec in records] for field in schema}
        return pa.table(cols, schema=schema)

    return _to_table(books_list, books_schema), _to_table(refs_list, refs_schema)
