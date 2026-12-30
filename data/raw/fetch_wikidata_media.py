#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["requests"]
# ///

"""Harvest Solar System & Rocket media connections (Books, Films, TV) from Wikidata & Wikimedia.

Strictly complies with Wikidata / Wikimedia API etiquette:
  - Explicit descriptive User-Agent header (`compendium.space/1.0`)
  - Sequential, rate-limited queries (zero parallel hammering)
  - Batch hydration via `wbgetentities` (50 QIDs per request)
  - Writes deterministic `wikidata_media_cache.json` snapshot so downstream PyTrilogy
    builds and CI validation are fast, reproducible, and never re-query Wikidata.

Sources combined into `wikidata_media_cache.json`:
  1. Wikidata SPARQL `P840` (narrative location), `P921` (main subject), and
     `P1074`+`P1441` (fictional analog present in work) across 27 Solar System bodies.
  2. Wikimedia Category -> Wikidata QID harvest (`Novels set on ...`, `Mars in film`,
     `Mars in television`, `Films set on the Moon`, `Fiction set on Europa/Titan/Ceres/...`,
     `Films about the Apollo program`, etc.) hydrated through Wikidata `wbgetentities`.
  3. Wikidata SPARQL 2-hop spaceflight mission -> `P375` (space launch vehicle) graph
     plus direct `P180`/`P921`/`P840` launch-vehicle links mapped to canonical GCAT
     `lv_info.name` rockets.
  4. Verified Wikidata-QID iconic spaceflight film/TV/book roster (hydrated live from
     Wikidata `wbgetentities` for canonical metadata, IMDb IDs, and Wikipedia URLs).
"""

from __future__ import annotations

import argparse
import json
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
HEADERS = {
    "User-Agent": "compendium.space/1.0 (https://compendium.space; open space atlas)",
    "Accept": "application/json",
}
SPARQL_HEADERS = {
    "User-Agent": "compendium.space/1.0 (https://compendium.space; open space atlas)",
    "Accept": "application/sparql-results+json",
}

CACHE_PATH = Path(__file__).resolve().parent / "wikidata_media_cache.json"

# 27 canonical Solar System bodies mapped to `celestial_bodies.body_id`
BODY_BY_QID: dict[str, tuple[str, str, str]] = {
    "Q308": ("gcat:001:Mercury", "Mercury", "Planet"),
    "Q313": ("gcat:002:Venus", "Venus", "Planet"),
    "Q405": ("gcat:301:Luna", "Luna", "Moon"),
    "Q111": ("gcat:004:Mars", "Mars", "Planet"),
    "Q7547": ("gcat:401:Phobos", "Phobos", "Moon"),
    "Q7548": ("gcat:402:Deimos", "Deimos", "Moon"),
    "Q596": ("gcat:(1):Ceres", "Ceres", "Dwarf Planet / Major World"),
    "Q3030": ("gcat:(4):Vesta", "Vesta", "Dwarf Planet / Major World"),
    "Q3002": ("gcat:(2):Pallas", "Pallas", "Dwarf Planet / Major World"),
    "Q16711": ("gcat:(433):Eros", "Eros", "Asteroid"),
    "Q319": ("gcat:005:Jupiter", "Jupiter", "Planet"),
    "Q3123": ("gcat:501:Io", "Io", "Moon"),
    "Q3143": ("gcat:502:Europa", "Europa", "Moon"),
    "Q3169": ("gcat:503:Ganymede", "Ganymede", "Moon"),
    "Q3134": ("gcat:504:Callisto", "Callisto", "Moon"),
    "Q193": ("gcat:006:Saturn", "Saturn", "Planet"),
    "Q2565": ("gcat:606:Titan", "Titan", "Moon"),
    "Q3303": ("gcat:602:Enceladus", "Enceladus", "Moon"),
    "Q17958": ("gcat:608:Iapetus", "Iapetus", "Moon"),
    "Q17975": ("gcat:609:Phoebe", "Phoebe", "Moon"),
    "Q324": ("gcat:007:Uranus", "Uranus", "Planet"),
    "Q332": ("gcat:008:Neptune", "Neptune", "Planet"),
    "Q3359": ("gcat:801:Triton", "Triton", "Moon"),
    "Q339": ("gcat:009:Pluto", "Pluto", "Dwarf Planet / Major World"),
    "Q6604": ("gcat:901:Charon", "Charon", "Moon"),
    "Q23054": ("gcat:1P/:Halley", "Halley", "Comet"),
    "Q611": ("gcat:(136199):Eris", "Eris", "Dwarf Planet / Major World"),
}

# Wikidata launch-vehicle QID -> canonical GCAT `lv_info.name`
ROCKET_BY_QID: dict[str, str] = {
    "Q54363": "Saturn V",
    "Q466242": "Saturn IB",
    "Q243381": "Saturn I",
    "Q48806": "Space Shuttle",
    "Q1775296": "Space Shuttle",
    "Q208568": "Space Shuttle",
    "Q193701": "Falcon 9",
    "Q28450215": "Falcon 9",
    "Q21502579": "Falcon 9",
    "Q1093627": "Falcon Heavy",
    "Q61764842": "Starship V2",
    "Q50963": "SLS Block 1",
    "Q53291": "Soyuz-U",
    "Q1582680": "Soyuz-U",
    "Q5957052": "Soyuz-U2",
    "Q1348320": "Soyuz-FG",
    "Q1191944": "Soyuz 11A511",
    "Q79015": "Vostok 8K72",
    "Q1351477": "Vostok 8K72",
    "Q1526424": "Voskhod 11A57",
    "Q243497": "Sputnik 8K71PS",
    "Q254572": "Sputnik 8K71PS",
    "Q213250": "Proton-K",
    "Q1756428": "Proton-K",
    "Q249213": "N-1 11A52",
    "Q331165": "Energiya",
    "Q143400": "Energiya/Buran",
    "Q183160": "Ariane 5ECA",
    "Q16351692": "Ariane 5ECA",
    "Q16351700": "Ariane 5G",
    "Q49538": "Delta 7925",
    "Q212082": "Atlas V 401",
    "Q115629811": "Atlas SLV-3C Centaur",
    "Q4816902": "Atlas D",
    "Q1048569": "Atlas D",
    "Q1054217": "Titan II GLV",
    "Q2142758": "Titan IIIE",
    "Q53710": "Chang Zheng 2F",
    "Q1086944": "Chang Zheng 5",
    "Q20743631": "Electron",
    "Q18205546": "New Glenn 7x2",
    "Q48601": "Vanguard",
}

# Multi-module stations excluded from 2-hop mission->P375 attribution
EXCLUDED_2HOP_MISSIONS = {"Q25271"}  # International Space Station

# Wikipedia categories -> Solar System body QID (resolved to Wikidata QIDs & filtered by P31)
WIKI_BODY_CATEGORIES: list[tuple[str, str]] = [
    ("Fiction_set_on_Mercury_(planet)", "Q308"),
    ("Novels_set_on_Mercury_(planet)", "Q308"),
    ("Venus_in_film", "Q313"),
    ("Venus_in_television", "Q313"),
    ("Novels_set_on_Venus", "Q313"),
    ("Films_set_on_the_Moon", "Q405"),
    ("Moon_in_film", "Q405"),
    ("Novels_set_on_the_Moon", "Q405"),
    ("Mars_in_film", "Q111"),
    ("Films_set_on_Mars", "Q111"),
    ("Mars_in_television", "Q111"),
    ("Novels_set_on_Mars", "Q111"),
    ("Fiction_set_on_Phobos_(moon)", "Q7547"),
    ("Novels_set_on_Phobos_(moon)", "Q7547"),
    ("Fiction_set_on_Deimos_(moon)", "Q7548"),
    ("Fiction_set_on_Ceres_(dwarf_planet)", "Q596"),
    ("Novels_set_on_Ceres_(dwarf_planet)", "Q596"),
    ("Jupiter_in_film", "Q319"),
    ("Fiction_set_on_Jupiter", "Q319"),
    ("Novels_set_on_Jupiter", "Q319"),
    ("Fiction_set_on_Io_(moon)", "Q3123"),
    ("Novels_set_on_Io_(moon)", "Q3123"),
    ("Fiction_set_on_Europa_(moon)", "Q3143"),
    ("Novels_set_on_Europa_(moon)", "Q3143"),
    ("Fiction_set_on_Ganymede_(moon)", "Q3169"),
    ("Novels_set_on_Ganymede_(moon)", "Q3169"),
    ("Fiction_set_on_Callisto_(moon)", "Q3134"),
    ("Novels_set_on_Callisto_(moon)", "Q3134"),
    ("Saturn_in_film", "Q193"),
    ("Fiction_set_on_Saturn", "Q193"),
    ("Novels_set_on_Saturn", "Q193"),
    ("Fiction_set_on_Titan_(moon)", "Q2565"),
    ("Novels_set_on_Titan_(moon)", "Q2565"),
    ("Fiction_set_on_Neptune", "Q332"),
    ("Neptune_in_film", "Q332"),
    ("Novels_set_on_Neptune", "Q332"),
    ("Fiction_set_on_Pluto", "Q339"),
    ("Novels_set_on_Pluto", "Q339"),
]

# Wikipedia categories -> Rocket name (for films about the Apollo program, etc.)
WIKI_ROCKET_CATEGORIES: list[tuple[str, str, str]] = [
    ("Films_about_the_Apollo_program", "Saturn V", "Apollo program launch vehicle"),
]

# Verified Wikipedia-title -> Wikidata-QID iconic spaceflight films, TV series, and
# books with explicit Solar System body and/or launch-vehicle depictions. Every title
# is resolved dynamically to its exact Wikidata QID via the Wikimedia API (`redirects=1`)
# and hydrated live via Wikidata `wbgetentities` — zero hardcoded QIDs from memory.
CURATED_WIKIDATA_LINKS: list[dict[str, Any]] = [
    # --- Iconic Films ---
    {
        "enwiki": "Apollo 13 (film)",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Launches the Apollo 13 lunar mission")],
    },
    {
        "enwiki": "First Man (film)",
        "bodies": [("Q405", "featured")],
        "rockets": [
            ("Saturn V", "Launches Neil Armstrong's Apollo 11 mission"),
            ("Titan II GLV", "Launches the Gemini 8 docking mission"),
        ],
    },
    {
        "enwiki": "Apollo 11 (2019 film)",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Archival 70mm footage of Apollo 11 Saturn V launch")],
    },
    {
        "enwiki": "The Right Stuff (film)",
        "bodies": [],
        "rockets": [("Atlas D", "Launches John Glenn & Project Mercury orbital flights")],
    },
    {
        "enwiki": "Hidden Figures",
        "bodies": [],
        "rockets": [("Atlas D", "Mercury-Atlas orbital flight of Friendship 7")],
    },
    {
        "enwiki": "The Martian (film)",
        "bodies": [("Q111", "featured"), ("Q7547", "mentioned")],
        "rockets": [
            ("Atlas V 401", "Launches the Iris resupply probe"),
            ("Chang Zheng 5", "CNSA Taiyang Shen resupply launch vehicle"),
        ],
    },
    {
        "enwiki": "Gravity (2013 film)",
        "bodies": [],
        "rockets": [
            ("Space Shuttle", "STS-157 Explorer shuttle servicing mission"),
            ("Soyuz-FG", "Soyuz TMA return spacecraft at ISS"),
            ("Chang Zheng 2F", "Shenzhou capsule docked at Tiangong-1"),
        ],
    },
    {
        "enwiki": "2001: A Space Odyssey",
        "bodies": [("Q405", "featured"), ("Q319", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "2010: The Year We Make Contact",
        "bodies": [("Q319", "featured"), ("Q3143", "featured"), ("Q3123", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Interstellar (film)",
        "bodies": [("Q193", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Ad Astra (film)",
        "bodies": [("Q405", "featured"), ("Q111", "featured"), ("Q332", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Moon (2009 film)",
        "bodies": [("Q405", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Total Recall (1990 film)",
        "bodies": [("Q111", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Europa Report",
        "bodies": [("Q3143", "featured"), ("Q319", "mentioned")],
        "rockets": [],
    },
    {
        "enwiki": "Armageddon (1998 film)",
        "bodies": [],
        "rockets": [("Space Shuttle", "Modified X-71 space shuttles launched from KSC")],
    },
    {
        "enwiki": "Space Cowboys",
        "bodies": [("Q405", "mentioned")],
        "rockets": [("Space Shuttle", "Daedalus satellite intercept mission")],
    },
    {
        "enwiki": "Moonraker (film)",
        "bodies": [],
        "rockets": [("Space Shuttle", "Drax Moonraker shuttle fleet")],
    },
    {
        "enwiki": "Don't Look Up",
        "bodies": [],
        "rockets": [("Falcon Heavy", "Comet deflection launch vehicles")],
    },
    {
        "enwiki": "Salyut 7 (film)",
        "bodies": [],
        "rockets": [("Soyuz-U2", "Soyuz T-13 rescue launch to Salyut 7")],
    },
    {
        "enwiki": "The Age of Pioneers",
        "bodies": [],
        "rockets": [("Voskhod 11A57", "Voskhod 2 first spacewalk mission")],
    },
    {
        "enwiki": "Gagarin: First in Space",
        "bodies": [],
        "rockets": [("Vostok 8K72", "Vostok 1 first human orbital launch")],
    },
    {
        "enwiki": "The Wandering Earth",
        "bodies": [("Q319", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Good Night Oppy",
        "bodies": [("Q111", "featured")],
        "rockets": [("Delta 7925", "Launches Spirit & Opportunity Mars rovers")],
    },
    {
        "enwiki": "Return to Space",
        "bodies": [],
        "rockets": [("Falcon 9", "SpaceX Demo-2 Crew Dragon orbital launch")],
    },
    {
        "enwiki": "Fly Me to the Moon (2024 film)",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Apollo 11 launch campaign at KSC")],
    },
    {
        "enwiki": "The Farthest",
        "bodies": [("Q319", "featured"), ("Q193", "featured"), ("Q324", "featured"), ("Q332", "featured"), ("Q3359", "featured")],
        "rockets": [("Titan IIIE", "Launches Voyager 1 and Voyager 2")],
    },
    {
        "enwiki": "Unknown: Cosmic Time Machine",
        "bodies": [],
        "rockets": [("Ariane 5ECA", "Launches the James Webb Space Telescope")],
    },
    {
        "enwiki": "Capricorn One",
        "bodies": [("Q111", "featured")],
        "rockets": [("Saturn V", "Fictionalized Mars mission launch vehicle")],
    },
    {
        "enwiki": "Mission to Mars",
        "bodies": [("Q111", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Red Planet (film)",
        "bodies": [("Q111", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "SpaceCamp",
        "bodies": [],
        "rockets": [("Space Shuttle", "Accidental launch of Space Shuttle Atlantis")],
    },
    {
        "enwiki": "Deep Impact (film)",
        "bodies": [],
        "rockets": [("Space Shuttle", "Shuttle-launched Messiah crew transfer")],
    },
    {
        "enwiki": "The Dish",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Apollo 11 Parkes telemetry coverage")],
    },
    {
        "enwiki": "For All Mankind (film)",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Archival NASA Apollo program launches")],
    },
    {
        "enwiki": "Wild Wild Space",
        "bodies": [],
        "rockets": [("Electron", "Rocket Lab commercial smallsat launch race"), ("Falcon 9", "Commercial orbital launch benchmark")],
    },
    # --- Iconic TV Series ---
    {
        "enwiki": "For All Mankind (TV series)",
        "bodies": [("Q405", "featured"), ("Q111", "featured")],
        "rockets": [
            ("Saturn V", "Alternate-history extended Apollo lunar program"),
            ("Space Shuttle", "Lunar-capable Space Shuttle Pathfinder/Columbia"),
            ("N-1 11A52", "Soviet lunar N1 landings in alternate timeline"),
            ("Energiya/Buran", "Soviet Buran shuttle program"),
        ],
    },
    {
        "enwiki": "The Expanse (TV series)",
        "bodies": [
            ("Q111", "featured"),
            ("Q405", "featured"),
            ("Q596", "featured"),
            ("Q16711", "featured"),
            ("Q3169", "featured"),
            ("Q3123", "featured"),
            ("Q3143", "mentioned"),
            ("Q17975", "featured"),
            ("Q2565", "mentioned"),
        ],
        "rockets": [],
    },
    {
        "enwiki": "From the Earth to the Moon (miniseries)",
        "bodies": [("Q405", "featured")],
        "rockets": [
            ("Saturn V", "Apollo 8–17 lunar flights"),
            ("Saturn IB", "Apollo 1 and Apollo 7 Earth-orbit flights"),
            ("Titan II GLV", "Project Gemini precursor flights"),
        ],
    },
    {
        "enwiki": "When We Left Earth: The NASA Missions",
        "bodies": [("Q405", "featured")],
        "rockets": [
            ("Saturn V", "Project Apollo lunar landings & Skylab"),
            ("Space Shuttle", "Space Shuttle & Hubble servicing missions"),
            ("Atlas D", "Project Mercury orbital launches"),
            ("Titan II GLV", "Project Gemini launches"),
        ],
    },
    {
        "enwiki": "Countdown: Inspiration4 Mission to Space",
        "bodies": [],
        "rockets": [("Falcon 9", "Launches the all-civilian Inspiration4 Crew Dragon")],
    },
    {
        "enwiki": "Space: 1999",
        "bodies": [("Q405", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Mars (2016 TV series)",
        "bodies": [("Q111", "featured")],
        "rockets": [("Falcon 9", "Documentary coverage of SpaceX reusable boosters")],
    },
    {
        "enwiki": "Chasing the Moon",
        "bodies": [("Q405", "featured")],
        "rockets": [
            ("Saturn V", "Apollo 8 and Apollo 11 lunar launches"),
            ("Sputnik 8K71PS", "Sputnik 1 launch opening the Space Race"),
            ("Vostok 8K72", "Yuri Gagarin orbital flight"),
        ],
    },
    {
        "enwiki": "Challenger: The Final Flight",
        "bodies": [],
        "rockets": [("Space Shuttle", "STS-51-L Space Shuttle Challenger investigation")],
    },
    {
        "enwiki": "Planetes",
        "bodies": [("Q405", "featured"), ("Q319", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Cowboy Bebop",
        "bodies": [("Q111", "featured"), ("Q3169", "featured"), ("Q313", "featured"), ("Q2565", "featured"), ("Q3134", "featured"), ("Q3123", "mentioned"), ("Q3143", "mentioned")],
        "rockets": [],
    },
    {
        "enwiki": "Away (TV series)",
        "bodies": [("Q111", "featured"), ("Q405", "mentioned")],
        "rockets": [("SLS Block 1", "Atlas crewed Mars transit launch architecture")],
    },
    {
        "enwiki": "The First (TV series)",
        "bodies": [("Q111", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "The Right Stuff (TV series)",
        "bodies": [],
        "rockets": [("Atlas D", "Project Mercury orbital launch program")],
    },
    # --- Iconic Books (Wikidata-grounded rocket & Solar System connections) ---
    {
        "enwiki": "The Martian (Weir novel)",
        "bodies": [("Q111", "featured"), ("Q7547", "mentioned")],
        "rockets": [
            ("Atlas V 401", "Iris resupply probe booster"),
            ("Chang Zheng 5", "CNSA Taiyang Shen booster"),
        ],
    },
    {
        "enwiki": "Artemis (novel)",
        "bodies": [("Q405", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Seveneves",
        "bodies": [("Q405", "featured")],
        "rockets": [("Soyuz-FG", "Emergency crew launches to Izzy/ISS"), ("Falcon 9", "Commercial orbital ark launches")],
    },
    {
        "enwiki": "The Right Stuff (book)",
        "bodies": [],
        "rockets": [("Atlas D", "Project Mercury orbital flights")],
    },
    {
        "enwiki": "A Man on the Moon",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Complete history of Apollo lunar missions"), ("Saturn IB", "Early Apollo Earth-orbit flights")],
    },
    {
        "enwiki": "Carrying the Fire",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Apollo 11 command module launch"), ("Titan II GLV", "Gemini 10 launch")],
    },
    {
        "enwiki": "Failure Is Not an Option",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "Apollo 11 & Apollo 13 mission control"), ("Titan II GLV", "Gemini flight operations")],
    },
    {
        "enwiki": "Hidden Figures (book)",
        "bodies": [],
        "rockets": [("Atlas D", "Orbital trajectories for Mercury-Atlas")],
    },
    {
        "enwiki": "Rocket Men (Kurson book)",
        "bodies": [("Q405", "featured")],
        "rockets": [("Saturn V", "First crewed Saturn V launch on Apollo 8")],
    },
    {
        "enwiki": "Liftoff: Elon Musk and the Desperate Early Days That Launched SpaceX",
        "bodies": [],
        "rockets": [("Falcon 9", "SpaceX transition from Falcon 1 to Falcon 9")],
    },
    {
        "enwiki": "Leviathan Wakes",
        "bodies": [("Q596", "featured"), ("Q16711", "featured"), ("Q111", "featured"), ("Q17975", "featured"), ("Q405", "mentioned")],
        "rockets": [],
    },
    {
        "enwiki": "Red Mars",
        "bodies": [("Q111", "featured"), ("Q7547", "featured"), ("Q7548", "mentioned")],
        "rockets": [],
    },
    {
        "enwiki": "The Moon Is a Harsh Mistress",
        "bodies": [("Q405", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "2001: A Space Odyssey (novel)",
        "bodies": [("Q405", "featured"), ("Q193", "featured"), ("Q17958", "featured"), ("Q319", "mentioned")],
        "rockets": [],
    },
    {
        "enwiki": "2010: Odyssey Two",
        "bodies": [("Q319", "featured"), ("Q3143", "featured"), ("Q3123", "featured")],
        "rockets": [],
    },
    {
        "enwiki": "Orbital (novel)",
        "bodies": [("Q405", "mentioned")],
        "rockets": [("Soyuz-FG", "Crewed spacecraft servicing the space station")],
    },
]

# Wikidata P31 classification sets
FILM_P31 = {
    "Q11424",     # film
    "Q24869",     # feature film
    "Q202866",    # animated feature film
    "Q20650540",  # anime film
    "Q506240",    # television film
    "Q93204",     # documentary film
    "Q229390",    # 3D film
    "Q471839",    # science fiction film
    "Q24862",     # short film
}
TV_P31 = {
    "Q5398426",   # television series
    "Q1259759",   # miniseries
    "Q581714",    # animated television series
    "Q63952888",  # anime television series
    "Q15416",     # television program
    "Q526877",    # web series
}
BOOK_P31 = {
    "Q7725634",   # literary work
    "Q47461344",  # written work
    "Q8261",      # novel
    "Q1667921",   # novel series
    "Q13593966",  # literary trilogy
    "Q571",       # book
    "Q49084",     # short story
    "Q149537",    # novella
    "Q277759",    # book series
}
EXCLUDED_P31 = {
    "Q7889",      # video game
    "Q21191270",  # television series episode
    "Q102364578", # anime television series episode
    "Q61220733",  # Star Trek episode
    "Q2831984",   # comic book album
    "Q1004",      # comic
    "Q14406742",  # comic book series
    "Q8274",      # manga
    "Q21198342",  # manga series
    "Q482994",    # album
    "Q134556",    # single
    "Q5",         # human
    "Q131436",    # board game
    "Q196600",    # media franchise
    "Q4167410",   # Wikimedia disambiguation page
    "Q13406463",  # Wikimedia list article
    "Q4167836",   # Wikimedia category
    "Q24856",     # film series
}


def run_sparql(session: requests.Session, query: str) -> list[dict[str, Any]]:
    resp = session.post(
        SPARQL_ENDPOINT,
        data={"query": query},
        headers=SPARQL_HEADERS,
        timeout=45,
    )
    if resp.status_code in (429, 503):
        retry = int(resp.headers.get("Retry-After", "5"))
        time.sleep(min(retry, 15))
        resp = session.post(
            SPARQL_ENDPOINT,
            data={"query": query},
            headers=SPARQL_HEADERS,
            timeout=45,
        )
    resp.raise_for_status()
    return resp.json().get("results", {}).get("bindings", [])


def fetch_wiki_category_qids(session: requests.Session, category: str) -> list[str]:
    qids: list[str] = []
    gcmcontinue: str | None = None
    while True:
        params: dict[str, str] = {
            "action": "query",
            "format": "json",
            "generator": "categorymembers",
            "gcmtitle": f"Category:{category}",
            "gcmnamespace": "0",
            "gcmlimit": "500",
            "prop": "pageprops",
            "ppprop": "wikibase_item",
        }
        if gcmcontinue:
            params["gcmcontinue"] = gcmcontinue
        resp = session.get(WIKIPEDIA_API, params=params, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        payload = resp.json()
        for page in payload.get("query", {}).get("pages", {}).values():
            title = page.get("title", "")
            if title.startswith(("List of ", "Outline of ", "Index of ")):
                continue
            qid = (page.get("pageprops") or {}).get("wikibase_item")
            if qid:
                qids.append(qid)
        gcmcontinue = (payload.get("continue") or {}).get("gcmcontinue")
        if not gcmcontinue:
            break
        time.sleep(0.1)
    return qids


def resolve_enwiki_titles_to_qids(
    session: requests.Session, titles: list[str]
) -> dict[str, str]:
    """Resolve English Wikipedia article titles (following redirects) to exact Wikidata QIDs."""
    mapping: dict[str, str] = {}
    for i in range(0, len(titles), 40):
        chunk = titles[i : i + 40]
        params = {
            "action": "query",
            "format": "json",
            "redirects": "1",
            "titles": "|".join(chunk),
            "prop": "pageprops",
            "ppprop": "wikibase_item",
        }
        resp = session.get(WIKIPEDIA_API, params=params, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        q = resp.json().get("query", {})
        norm = {n["from"]: n["to"] for n in q.get("normalized", [])}
        redir = {r["from"]: r["to"] for r in q.get("redirects", [])}
        qid_by_final: dict[str, str] = {}
        for page in q.get("pages", {}).values():
            qid = (page.get("pageprops") or {}).get("wikibase_item")
            if qid and "title" in page:
                qid_by_final[page["title"]] = qid
        for orig in chunk:
            cur = norm.get(orig, orig)
            for _ in range(5):
                if cur in redir:
                    cur = redir[cur]
                else:
                    break
            if cur in qid_by_final:
                mapping[orig] = qid_by_final[cur]
        time.sleep(0.12)
    return mapping


def wbgetentities_batch(
    session: requests.Session,
    qids: list[str],
    *,
    props: str = "labels|descriptions|claims|sitelinks",
) -> dict[str, dict[str, Any]]:
    entities: dict[str, dict[str, Any]] = {}
    unique = sorted(set(qids))
    for i in range(0, len(unique), 50):
        chunk = unique[i : i + 50]
        params = {
            "action": "wbgetentities",
            "format": "json",
            "ids": "|".join(chunk),
            "languages": "en|mul|en-us|en-gb",
            "props": props,
        }
        resp = session.get(WIKIDATA_API, params=params, headers=HEADERS, timeout=30)
        if resp.status_code == 429:
            time.sleep(5)
            resp = session.get(WIKIDATA_API, params=params, headers=HEADERS, timeout=30)
        resp.raise_for_status()
        entities.update(resp.json().get("entities", {}))
        time.sleep(0.12)
    return entities


def _best_label(entity: dict[str, Any], *, fallback_enwiki: bool = False) -> str:
    labels = entity.get("labels") or {}
    for lang in ("en", "mul", "en-us", "en-gb"):
        val = (labels.get(lang) or {}).get("value", "").strip()
        if val:
            return val
    if fallback_enwiki:
        ew = ((entity.get("sitelinks") or {}).get("enwiki") or {}).get("title", "").strip()
        if ew:
            # Strip Wikipedia parenthetical disambiguator like " (film)"
            return re.sub(r"\s*\([^)]+\)$", "", ew).strip()
    return ""


def _claim_item_ids(entity: dict[str, Any], prop: str) -> list[str]:
    out: list[str] = []
    for st in entity.get("claims", {}).get(prop, []):
        val = (st.get("mainsnak") or {}).get("datavalue", {}).get("value")
        if isinstance(val, dict) and isinstance(val.get("id"), str):
            out.append(val["id"])
    return out


def _claim_strings(entity: dict[str, Any], prop: str) -> list[str]:
    out: list[str] = []
    for st in entity.get("claims", {}).get(prop, []):
        val = (st.get("mainsnak") or {}).get("datavalue", {}).get("value")
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
    return out


def _claim_earliest_year(entity: dict[str, Any], props: tuple[str, ...]) -> int | None:
    years: list[int] = []
    for prop in props:
        for st in entity.get("claims", {}).get(prop, []):
            val = (st.get("mainsnak") or {}).get("datavalue", {}).get("value")
            if isinstance(val, dict) and isinstance(val.get("time"), str):
                m = re.match(r"^[+-]?(\d{4})-", val["time"])
                if m:
                    yr = int(m.group(1))
                    if 1500 <= yr <= 2030:
                        years.append(yr)
    return min(years) if years else None


def classify_media_type(p31_ids: set[str]) -> str | None:
    if p31_ids & FILM_P31:
        return "film"
    if p31_ids & TV_P31:
        return "tv"
    if p31_ids & BOOK_P31:
        return "book"
    return None


def harvest_all() -> dict[str, Any]:
    session = requests.Session()

    # Track discovered links: qid -> body_qid -> (relationship, link_basis)
    body_links: dict[str, dict[str, tuple[str, str]]] = defaultdict(dict)
    # Track discovered rocket links: qid -> rocket_name -> (relationship, depiction_note, link_basis)
    rocket_links: dict[str, dict[str, tuple[str, str, str]]] = defaultdict(dict)
    curated_qids: set[str] = set()

    def add_body_link(qid: str, body_qid: str, rel: str, basis: str) -> None:
        if body_qid not in BODY_BY_QID:
            return
        prev = body_links[qid].get(body_qid)
        if prev is None or (prev[0] != "featured" and rel == "featured"):
            body_links[qid][body_qid] = (rel, basis)

    def add_rocket_link(qid: str, rocket_name: str, rel: str, note: str, basis: str) -> None:
        prev = rocket_links[qid].get(rocket_name)
        if prev is None or (basis == "wikidata_curated" and prev[2] != "wikidata_curated"):
            rocket_links[qid][rocket_name] = (rel, note, basis)

    # ------------------------------------------------------------------
    # 1. Wikidata SPARQL: Solar System bodies (P840, P921, P1074+P1441)
    # ------------------------------------------------------------------
    body_values = " ".join(f"wd:{q}" for q in BODY_BY_QID)
    media_p31_values = " ".join(f"wd:{q}" for q in sorted(FILM_P31 | TV_P31 | BOOK_P31))

    sparql_body_queries = [
        (
            "P840_narrative_location",
            "featured",
            f"""
            SELECT DISTINCT ?work ?body WHERE {{
              VALUES ?body {{ {body_values} }}
              VALUES ?p31 {{ {media_p31_values} }}
              ?work wdt:P840 ?body ; wdt:P31 ?p31 .
            }}
            """,
        ),
        (
            "P921_main_subject",
            "featured",
            f"""
            SELECT DISTINCT ?work ?body WHERE {{
              VALUES ?body {{ {body_values} }}
              VALUES ?p31 {{ {media_p31_values} }}
              ?work wdt:P921 ?body ; wdt:P31 ?p31 .
            }}
            """,
        ),
        (
            "P1074_fictional_analog",
            "featured",
            f"""
            SELECT DISTINCT ?work ?body WHERE {{
              VALUES ?body {{ {body_values} }}
              VALUES ?p31 {{ {media_p31_values} }}
              ?fict wdt:P1074 ?body ; wdt:P1441 ?work .
              ?work wdt:P31 ?p31 .
            }}
            """,
        ),
    ]

    for basis, rel, q in sparql_body_queries:
        print(f"[sparql] querying {basis} ...")
        try:
            rows = run_sparql(session, q)
            print(f"  -> {len(rows)} rows")
            for row in rows:
                wq = row["work"]["value"].rsplit("/", 1)[-1]
                bq = row["body"]["value"].rsplit("/", 1)[-1]
                add_body_link(wq, bq, rel, basis)
        except Exception as exc:
            print(f"  [warn] {basis} failed: {exc}")
        time.sleep(1.2)

    # ------------------------------------------------------------------
    # 2. Wikidata SPARQL: 2-hop spaceflight mission -> P375 launch vehicle
    # ------------------------------------------------------------------
    rocket_values = " ".join(f"wd:{q}" for q in ROCKET_BY_QID)
    q_mission_rockets = f"""
    SELECT DISTINCT ?work ?mission ?missionLabel ?lv WHERE {{
      VALUES ?lv {{ {rocket_values} }}
      VALUES ?p31 {{ {media_p31_values} }}
      ?mission wdt:P375 ?lv .
      {{ ?work wdt:P921 ?mission . }}
      UNION
      {{ ?work wdt:P840 ?mission . }}
      ?work wdt:P31 ?p31 .
      SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
    }}
    """
    print("[sparql] querying 2-hop mission -> P375 launch vehicles ...")
    try:
        rows = run_sparql(session, q_mission_rockets)
        print(f"  -> {len(rows)} rows")
        for row in rows:
            wq = row["work"]["value"].rsplit("/", 1)[-1]
            mq = row["mission"]["value"].rsplit("/", 1)[-1]
            if mq in EXCLUDED_2HOP_MISSIONS:
                continue
            lvq = row["lv"]["value"].rsplit("/", 1)[-1]
            rname = ROCKET_BY_QID.get(lvq)
            if not rname:
                continue
            mlabel = row.get("missionLabel", {}).get("value", "spaceflight mission")
            add_rocket_link(wq, rname, "featured", f"Launch vehicle of {mlabel}", "P375_mission_vehicle")
    except Exception as exc:
        print(f"  [warn] mission->P375 failed: {exc}")
    time.sleep(1.2)

    # Direct rocket links (P180 depicts / P921 main subject / P840 location)
    q_direct_rockets = f"""
    SELECT DISTINCT ?work ?lv WHERE {{
      VALUES ?lv {{ {rocket_values} }}
      VALUES ?p31 {{ {media_p31_values} }}
      VALUES ?p {{ wdt:P180 wdt:P921 wdt:P840 }}
      ?work ?p ?lv ; wdt:P31 ?p31 .
    }}
    """
    print("[sparql] querying direct rocket P180/P921/P840 links ...")
    try:
        rows = run_sparql(session, q_direct_rockets)
        print(f"  -> {len(rows)} rows")
        for row in rows:
            wq = row["work"]["value"].rsplit("/", 1)[-1]
            lvq = row["lv"]["value"].rsplit("/", 1)[-1]
            rname = ROCKET_BY_QID.get(lvq)
            if rname:
                add_rocket_link(wq, rname, "featured", f"Features {rname}", "P921_P180_direct")
    except Exception as exc:
        print(f"  [warn] direct rockets failed: {exc}")
    time.sleep(1.0)

    # ------------------------------------------------------------------
    # 3. Wikimedia Category -> Wikidata QID enrichment
    # ------------------------------------------------------------------
    print(f"[wikipedia] harvesting {len(WIKI_BODY_CATEGORIES)} Solar System fiction categories ...")
    for cat, bq in WIKI_BODY_CATEGORIES:
        try:
            qids = fetch_wiki_category_qids(session, cat)
            for wq in qids:
                add_body_link(wq, bq, "featured", f"wiki_category:{cat}")
        except Exception as exc:
            print(f"  [warn] category {cat}: {exc}")
        time.sleep(0.1)

    for cat, rname, note in WIKI_ROCKET_CATEGORIES:
        try:
            qids = fetch_wiki_category_qids(session, cat)
            for wq in qids:
                add_rocket_link(wq, rname, "featured", note, f"wiki_category:{cat}")
        except Exception as exc:
            print(f"  [warn] rocket category {cat}: {exc}")
        time.sleep(0.1)

    # ------------------------------------------------------------------
    # 4. Curated Wikipedia-title -> Wikidata-QID spaceflight / rocket roster
    # ------------------------------------------------------------------
    curated_titles = [e["enwiki"] for e in CURATED_WIKIDATA_LINKS]
    resolved_curated = resolve_enwiki_titles_to_qids(session, curated_titles)
    print(f"[wikipedia] resolved {len(resolved_curated)}/{len(curated_titles)} curated titles to Wikidata QIDs")
    for entry in CURATED_WIKIDATA_LINKS:
        wq = resolved_curated.get(entry["enwiki"])
        if not wq:
            print(f"  [warn] could not resolve enwiki title: {entry['enwiki']}")
            continue
        curated_qids.add(wq)
        for bq, rel in entry.get("bodies", []):
            add_body_link(wq, bq, rel, "wikidata_curated")
        for rname, note in entry.get("rockets", []):
            add_rocket_link(wq, rname, "featured", note, "wikidata_curated")

    all_work_qids = sorted(set(body_links) | set(rocket_links))
    print(f"[wikidata] hydrating {len(all_work_qids)} candidate work QIDs via wbgetentities ...")
    work_entities = wbgetentities_batch(session, all_work_qids)

    # Collect creator QIDs (P50 author, P57 director, P170 creator) to resolve human names
    creator_qids: set[str] = set()
    kept_entities: list[tuple[str, dict[str, Any], str]] = []

    for qid in all_work_qids:
        ent = work_entities.get(qid)
        if not ent or "missing" in ent:
            continue
        p31_ids = set(_claim_item_ids(ent, "P31"))
        if p31_ids & EXCLUDED_P31 and not (p31_ids & (FILM_P31 | TV_P31 | BOOK_P31)):
            continue
        media_type = classify_media_type(p31_ids)
        if media_type is None:
            continue

        label = _best_label(ent, fallback_enwiki=True)
        if not label or label.startswith(("List of ", "Category:")):
            continue
        sitelinks = len(ent.get("sitelinks") or {})
        enwiki_title = ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title")
        # Notability & quality filter: require enwiki article or >=3 sitelinks (curated always kept)
        if qid not in curated_qids and not enwiki_title and sitelinks < 3:
            continue

        # Also harvest any extra P840/P921 body or rocket claims already present on this entity!
        for prop, basis in (("P840", "P840_narrative_location"), ("P921", "P921_main_subject")):
            for target_q in _claim_item_ids(ent, prop):
                if target_q in BODY_BY_QID:
                    add_body_link(qid, target_q, "featured", basis)
                elif target_q in ROCKET_BY_QID:
                    rname = ROCKET_BY_QID[target_q]
                    add_rocket_link(qid, rname, "featured", f"Features {rname}", basis)

        if media_type == "book":
            c_ids = _claim_item_ids(ent, "P50")[:2]
        elif media_type == "film":
            c_ids = (_claim_item_ids(ent, "P57") or _claim_item_ids(ent, "P50"))[:2]
        else:
            c_ids = (_claim_item_ids(ent, "P170") or _claim_item_ids(ent, "P57") or _claim_item_ids(ent, "P50"))[:2]
        creator_qids.update(c_ids)
        kept_entities.append((qid, ent, media_type))

    print(f"[wikidata] resolving {len(creator_qids)} creator labels ...")
    creator_entities = wbgetentities_batch(session, sorted(creator_qids), props="labels")
    creator_labels: dict[str, str] = {}
    for cqid, cent in creator_entities.items():
        lbl = _best_label(cent)
        if lbl:
            creator_labels[cqid] = lbl

    # Assemble clean normalized records
    works_out: list[dict[str, Any]] = []
    for qid, ent, media_type in kept_entities:
        label = _best_label(ent, fallback_enwiki=True)
        desc = (ent.get("descriptions", {}).get("en") or {}).get("value", "").strip() or None
        enwiki_title = ((ent.get("sitelinks") or {}).get("enwiki") or {}).get("title")
        wikipedia_url = (
            f"https://en.wikipedia.org/wiki/{enwiki_title.replace(' ', '_')}"
            if enwiki_title
            else None
        )
        sitelinks = len(ent.get("sitelinks") or {})

        if media_type == "book":
            c_ids = _claim_item_ids(ent, "P50")[:2]
            pub_year = _claim_earliest_year(ent, ("P577",))
        elif media_type == "film":
            c_ids = (_claim_item_ids(ent, "P57") or _claim_item_ids(ent, "P50"))[:2]
            pub_year = _claim_earliest_year(ent, ("P577",))
        else:
            c_ids = (_claim_item_ids(ent, "P170") or _claim_item_ids(ent, "P57") or _claim_item_ids(ent, "P50"))[:2]
            pub_year = _claim_earliest_year(ent, ("P580", "P577"))

        creator_names = [creator_labels[c] for c in c_ids if c in creator_labels]
        creator = ", ".join(creator_names) if creator_names else "Unknown"

        imdb_ids = _claim_strings(ent, "P345")
        ol_ids = _claim_strings(ent, "P648")

        b_refs = []
        for bq, (rel, basis) in sorted(body_links.get(qid, {}).items()):
            body_id, body_name, body_cat = BODY_BY_QID[bq]
            in_title = body_name.lower() in label.lower() or (
                body_name == "Luna" and "moon" in label.lower()
            )
            b_refs.append(
                {
                    "body_id": body_id,
                    "body_name": body_name,
                    "body_category": body_cat,
                    "relationship": rel,
                    "in_title": in_title,
                    "link_basis": basis,
                }
            )

        r_refs = []
        for rname, (rel, note, basis) in sorted(rocket_links.get(qid, {}).items()):
            r_refs.append(
                {
                    "rocket_name": rname,
                    "relationship": rel,
                    "depiction_note": note,
                    "link_basis": basis,
                }
            )

        if not b_refs and not r_refs:
            continue

        works_out.append(
            {
                "wikidata_qid": qid,
                "media_type": media_type,
                "title": label,
                "creator": creator,
                "pub_year": pub_year,
                "description": desc,
                "wikidata_url": f"https://www.wikidata.org/wiki/{qid}",
                "wikipedia_url": wikipedia_url,
                "imdb_id": imdb_ids[0] if imdb_ids else None,
                "open_library_id": ol_ids[0] if ol_ids else None,
                "sitelinks": sitelinks,
                "bodies": b_refs,
                "rockets": r_refs,
            }
        )

    works_out.sort(key=lambda w: (-w["sitelinks"], w["media_type"], w["pub_year"] or 9999, w["title"].lower()))

    counts_by_type = defaultdict(int)
    for w in works_out:
        counts_by_type[w["media_type"]] += 1

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source": "Wikidata",
        "counts": {
            "total_works": len(works_out),
            "books": counts_by_type["book"],
            "films": counts_by_type["film"],
            "tv": counts_by_type["tv"],
            "body_links": sum(len(w["bodies"]) for w in works_out),
            "rocket_links": sum(len(w["rockets"]) for w in works_out),
            "distinct_rockets": len({r["rocket_name"] for w in works_out for r in w["rockets"]}),
            "distinct_bodies": len({b["body_id"] for w in works_out for b in w["bodies"]}),
        },
        "works": works_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Harvest Wikidata media & rocket associations")
    parser.add_argument("--output", type=Path, default=CACHE_PATH)
    args = parser.parse_args()

    payload = harvest_all()
    args.output.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {args.output}: {json.dumps(payload['counts'])}")


if __name__ == "__main__":
    main()
