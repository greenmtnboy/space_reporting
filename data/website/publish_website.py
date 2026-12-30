#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["duckdb"]
# ///

"""Publish the summarized space_reporting_website JSON feeds to GCS.

    gs://trilogy_public_models/space/website/v1/homepage.json
    gs://trilogy_public_models/space/website/v1/catalogues/index.json
    gs://trilogy_public_models/space/website/v1/catalogues/releases/{rev}/*.json

Run by the `publish-website` [[cloud.job]] (`website_feeds.preql` calls this
script) after the daily GCAT refresh. The static website bundles offline
snapshots of these feeds and optionally refreshes live in the browser after
schema validation.

Every parquet input is pinned to its live GCS generation at the start of the
run so mid-run refreshes cannot produce mixed totals. Publishing is atomic:
immutable release blobs upload first, and mutable pointers (`homepage.json`,
`catalogues/index.json`) update last with `x-goog-if-generation-match`.

Locally:
    uv run website/publish_website.py --dry-run --output-dir ./website_out
    uv run website/publish_website.py --output-dir ./website_out
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import re
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from celestial_feeds import collect_literary_references, collect_planets_and_small_bodies

BUCKET = "trilogy_public_models"
PUBLIC_HOST = "https://storage.googleapis.com"
SOURCE_PREFIX = "duckdb/launch_report"
SOURCE_BASE = f"{PUBLIC_HOST}/{BUCKET}/{SOURCE_PREFIX}"
WEBSITE_ROOT = "space/website/v1"
HOMEPAGE_OBJECT = f"{WEBSITE_ROOT}/homepage.json"
CATALOGUES_ROOT = f"{WEBSITE_ROOT}/catalogues"
CATALOGUES_INDEX_OBJECT = f"{CATALOGUES_ROOT}/index.json"

CONTENT_TYPE = "application/json"
CACHE_CONTROL = "public,max-age=300"
IMMUTABLE_CACHE_CONTROL = "public,max-age=31536000,immutable"
SCHEMA_VERSION = 1

PARQUET_FILES = (
    "launch.parquet",
    "lv_info.parquet",
    "lvs_info.parquet",
    "stages.parquet",
    "engine.parquet",
    "organizations.parquet",
    "sites.parquet",
    "platform_info.parquet",
    "satcat_three.parquet",
    "worlds.parquet",
    "deepcat.parquet",
    "landercat.parquet",
    "small_bodies.parquet",
    "damit_models.parquet",
    "celestial_bodies.parquet",
    "literary_books.parquet",
    "literary_body_references.parquet",
    "wikidata_media_works.parquet",
    "wikidata_media_body_references.parquet",
    "wikidata_media_rocket_references.parquet",
    "celestrak_gp.parquet",
)

PARQUET_DESCRIPTIONS = {
    "launch.parquet": "Complete GCAT launch log (orbital, deep-space, suborbital, missile, and extraterrestrial launches since 1942).",
    "lv_info.parquet": "Launch vehicle specifications: families, variants, stages, dimensions, mass, thrust, LEO and GTO capacities.",
    "lvs_info.parquet": "Launch vehicle stage configurations linking each rocket variant to its constituent stages and multiplicities.",
    "stages.parquet": "Rocket stage specifications including dry/launch mass, thrust, burn duration, and engine assignments.",
    "engine.parquet": "Rocket engine catalogue with propellant families, oxidizer/fuel pairings, thrust, specific impulse, and chambers.",
    "organizations.parquet": "Space agencies, nations, defense commands, commercial operators, and aerospace manufacturers.",
    "sites.parquet": "Fixed terrestrial and extraterrestrial launch sites with geographic coordinates and operational dates.",
    "platform_info.parquet": "Mobile sea, submarine, and airborne launch platforms.",
    "satcat_three.parquet": "General Catalog of Artificial Space Objects (payloads, rocket stages, components, and tracked debris).",
    "worlds.parquet": "GCAT Worlds catalog: Sun, planets, moons, dwarf planets, Lagrange points, and spacecraft-visited small bodies.",
    "deepcat.parquet": "GCAT Deep Space Catalog: planetary orbiters, flyby probes, and heliocentric spacecraft beyond Earth orbit.",
    "landercat.parquet": "GCAT Lander Catalog: lunar, planetary, and small-body surface landers, rovers, and impactors.",
    "small_bodies.parquet": "NASA JPL Small-Body Database (~1.59M catalogued asteroids, TNOs, dwarf planets, and comets with orbital & physical data).",
    "damit_models.parquet": "DAMIT 3D asteroid shape inversions (spin poles, triaxial axis ratios, convex/non-convex flags, and literature references joined to JPL SPK-IDs).",
    "celestial_bodies.parquet": "Unified consumer-facing Solar System Bodies catalog merging GCAT Worlds, NASA JPL SBDB (~1.6M bodies), DAMIT 3D shape models, and planetary mission counts.",
    "literary_books.parquet": "Curated Science Fiction novels analyzed via HathiTrust Extracted Features v2.5 (CC BY 4.0) plus modern post-2010 SF landmarks referencing Solar System bodies.",
    "literary_body_references.parquet": "Cross-reference index linking Science Fiction novels to canonical Solar System bodies (`celestial_bodies.body_id`) with disambiguated mention counts and page spreads.",
    "wikidata_media_works.parquet": "Wikidata-grounded catalog of books, films, and TV series connected to Solar System bodies and real-world launch vehicles.",
    "wikidata_media_body_references.parquet": "Cross-reference index linking Wikidata books, films, and TV series to canonical Solar System bodies (`celestial_bodies.body_id`).",
    "wikidata_media_rocket_references.parquet": "Cross-reference index linking Wikidata books, films, and TV series to canonical GCAT launch vehicles (`lv_info.name`).",
    "celestrak_gp.parquet": "CelesTrak active satellite General Perturbations (OMM/GP) orbital elements (epoch, inclination, RAAN, eccentricity, mean motion, B*, derived apsides) refreshed once per daily cycle.",
}

ORBIT_REGIME_LABELS = {
    "LLEO": "Lower Low Earth Orbit",
    "LEO": "Low Earth Orbit",
    "SSO": "Sun-Synchronous Orbit",
    "MEO": "Medium Earth Orbit",
    "GTO": "Geosynchronous Transfer",
    "GEO": "Geosynchronous Orbit",
    "HEO": "Highly Elliptical Orbit",
    "VHEO": "Very High Elliptical Orbit",
    "CLO": "Cislunar Orbit",
    "EEO": "Earth Escape Orbit",
    "DSO": "Deep Space Orbit",
    "TA": "Trans-Atmospheric",
    "SO": "Suborbital",
}

STATUS_LABELS = {
    "O": "In Orbit",
    "OX": "In Orbit (Lost Tracking)",
    "AO": "Attached in Orbit",
    "AO IN": "Attached Inside Parent",
    "DSO": "Deep Space",
    "DSA": "Deep Space (Attached)",
    "DK": "Docked",
    "R": "Natural Reentry",
    "R?": "Reentry (Uncertain)",
    "D": "Active Deorbit",
    "L": "Landed Intact",
    "L?": "Landed (Uncertain)",
    "LF": "Landing Failed",
    "AR": "Reentered Attached",
    "E": "Exploded in Orbit",
    "C": "Collided in Orbit",
    "N": "Renamed / Transferred",
    "TFR": "Transferred",
    "GRP": "Grappled",
    "ATT": "Attached",
}

CLASS_LABELS = {
    "D": "Deep Space",
    "O": "Orbital",
    "M": "Missile",
    "R": "Research",
    "V": "Reentry Test",
    "X": "Exoatmospheric Test",
    "Y": "Exoatmospheric Weather",
    "A": "Endoatmospheric Missile",
    "C": "Cruise Missile",
    "Q": "Endoatmospheric Reentry",
    "T": "Endoatmospheric Test",
    "W": "Weather Rocket",
}

ORG_CLASS_LABELS = {
    "A": "Academic / Nonprofit",
    "B": "Commercial",
    "C": "Civil Government",
    "D": "Defense / Military",
}

STATE_NAMES = {
    "US": "United States",
    "SU": "Soviet Union",
    "RU": "Russia",
    "CN": "China",
    "F": "France",
    "J": "Japan",
    "IN": "India",
    "UK": "United Kingdom",
    "D": "Germany",
    "I": "Italy",
    "CA": "Canada",
    "E": "Spain",
    "NL": "Netherlands",
    "S": "Sweden",
    "N": "Norway",
    "UA": "Ukraine",
    "IL": "Israel",
    "KR": "South Korea",
    "KP": "North Korea",
    "IR": "Iran",
    "AU": "Australia",
    "NZ": "New Zealand",
    "BR": "Brazil",
    "AR": "Argentina",
    "GUF": "French Guiana",
    "KZ": "Kazakhstan",
    "I-ESA": "European Space Agency",
    "I-ESRO": "ESRO",
    "I-ELDO": "ELDO",
    "I-EUM": "EUMETSAT",
    "I-INT": "Intelsat",
    "I-INM": "Inmarsat",
    "I-EUT": "Eutelsat",
    "CYM": "Cayman Islands",
    "MHL": "Marshall Islands",
    "AE": "United Arab Emirates",
    "SA": "Saudi Arabia",
    "TR": "Turkey",
    "TW": "Taiwan",
    "ID": "Indonesia",
    "PL": "Poland",
    "CH": "Switzerland",
    "LU": "Luxembourg",
    "B": "Belgium",
    "DK": "Denmark",
    "FI": "Finland",
    "GR": "Greece",
    "MX": "Mexico",
    "ZA": "South Africa",
    "SG": "Singapore",
    "TH": "Thailand",
    "VN": "Vietnam",
    "PK": "Pakistan",
    "EG": "Egypt",
    "NG": "Nigeria",
    "DZ": "Algeria",
    "CL": "Chile",
    "CO": "Colombia",
    "MY": "Malaysia",
    "PH": "Philippines",
    "PT": "Portugal",
    "CZ": "Czechia",
    "AT": "Austria",
    "HU": "Hungary",
    "RO": "Romania",
    "BG": "Bulgaria",
    "IQ": "Iraq",
    "LY": "Libya",
    "SY": "Syria",
    "YE": "Yemen",
    "LUNA": "Moon",
    "X": "International",
}

# Landmark JCATs to always highlight in the curated celestial objects catalogue.
LANDMARK_JCATS = {
    "S00001",  # Sputnik 1 (rocket body)
    "S00002",  # Sputnik 1 (PS-1)
    "S00003",  # Sputnik 2
    "S00004",  # Explorer 1
    "S00005",  # Vanguard 1
    "S00021",  # Luna 3
    "S00027",  # Pioneer 5
    "S00080",  # Venera 1
    "S00103",  # Vostok 1
    "S00112",  # Luna 1
    "S00114",  # Luna 2
    "S00240",  # Friendship 7
    "S00340",  # Telstar 1
    "S00374",  # Mariner 2
    "S03626",  # Apollo 8
    "S04039",  # Apollo 11 CSM
    "S04041",  # Apollo 11 LM
    "S05175",  # Salyut 1
    "S05860",  # Pioneer 10
    "S06421",  # Pioneer 11
    "S06633",  # Skylab
    "S08108",  # Viking 1
    "S10271",  # Voyager 2
    "S10321",  # Voyager 1
    "S16609",  # Mir Core
    "S20580",  # Hubble Space Telescope
    "S25008",  # Cassini
    "S25544",  # ISS (Zarya)
    "S25867",  # Chandra X-ray Observatory
    "S28928",  # New Horizons
    "S37773",  # Juno
    "S37936",  # Curiosity (MSL)
    "S39479",  # Gaia
    "S43592",  # Parker Solar Probe
    "S45983",  # Perseverance (Mars 2020)
    "S48274",  # Tiangong (Tianhe)
    "S50463",  # James Webb Space Telescope
}

MAX_ENGINES = 500
MAX_ORGS = 250
MAX_OBJECTS = 300


class PublishError(RuntimeError):
    """Raised when candidate feeds cannot be validated or safely uploaded."""


def log(msg: str) -> None:
    print(f"[space-website] {msg}", flush=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_str(val) -> str | None:
    if val is None:
        return None
    s = str(val).strip().rstrip(",;").strip().strip("\u200e\u200f")
    if not s or s in ("-", "?", "N/A", "Unknown"):
        return None
    return s


def _fold_alnum(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "", ascii_only.lower())


def _has_non_latin_letters(text: str) -> bool:
    for ch in text:
        if ord(ch) > 127 and unicodedata.category(ch).startswith("L"):
            if not unicodedata.name(ch, "").startswith("LATIN"):
                return True
    return False


def format_bilingual_name(
    e_name,
    latin_name,
    native_name,
    fallback: str,
    *,
    short_name=None,
    is_site: bool = False,
) -> str:
    """Display the English name first, with the alternate/native name in parentheses if distinct."""
    en = clean_str(e_name)
    la = clean_str(latin_name)
    na = clean_str(native_name)
    sh = clean_str(short_name)

    primary = en or la or na or fallback
    # Prefer the properly accented Latin spelling when native only differs by diacritics (e.g. Kineis -> Kinéis).
    if not en and la and na and _fold_alnum(la) == _fold_alnum(na) and la != na:
        primary = na

    # For major terrestrial sites whose transliterated name omits their common English place name (e.g. Plesetsk).
    if is_site and sh and sh in ("Plesetsk", "Hammaguir") and _fold_alnum(sh) not in _fold_alnum(primary):
        return f"{sh} ({primary})"

    other = None
    p_key = _fold_alnum(primary)
    if na:
        n_key = _fold_alnum(na)
        if _has_non_latin_letters(na):
            if na not in primary:
                other = na
        elif en and n_key and n_key != p_key and p_key not in n_key and n_key not in p_key:
            other = na
    elif en and la:
        l_key = _fold_alnum(la)
        if l_key and l_key != p_key and p_key not in l_key and l_key not in p_key:
            other = la

    return f"{primary} ({other})" if other else primary


def clean_num(val, digits: int = 2) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, digits)


def clean_int(val) -> int | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return int(round(f))


def slugify(text: str, taken: set[str], fallback: str = "item") -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-") or fallback
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}-{n}"
        n += 1
    taken.add(candidate)
    return candidate


def load_dotenv_fallback() -> None:
    """Load repo-root .env locally only for keys not already in os.environ."""
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ and not v.startswith("vault:"):
            os.environ[k] = v


def dumps(obj: dict) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# GCS: public reads + V4 HMAC-signed XML API client
# ---------------------------------------------------------------------------


def head_object(url: str) -> tuple[int, int]:
    """Return (generation, size_bytes) for a public GCS object."""
    with urlopen(Request(url, method="HEAD"), timeout=60) as resp:
        gen = resp.headers.get("x-goog-generation")
        size = resp.headers.get("content-length")
    if not gen:
        raise PublishError(f"{url}: missing x-goog-generation header")
    return int(gen), int(size or 0)


def pinned(url: str, generation: int) -> str:
    return f"{url}?generation={generation}"


class HmacClient:
    """GCS XML API with GOOG4-HMAC-SHA256 signatures."""

    host = "storage.googleapis.com"

    def __init__(self, access_id: str, secret: str):
        self.access_id = access_id
        self.secret = secret

    @classmethod
    def from_env(cls) -> HmacClient | None:
        key, secret = os.environ.get("GOOGLE_HMAC_KEY"), os.environ.get("GOOGLE_HMAC_SECRET")
        return cls(key, secret) if key and secret else None

    def _signed(
        self,
        method: str,
        path: str,
        headers: dict[str, str],
        body: bytes,
        query: dict[str, str] | None = None,
    ) -> Request:
        now = datetime.now(timezone.utc)
        stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
        payload_hash = hashlib.sha256(body).hexdigest()
        headers = {
            **{k.lower(): v.strip() for k, v in headers.items()},
            "host": self.host,
            "x-goog-date": stamp,
            "x-goog-content-sha256": payload_hash,
        }
        query_string = "&".join(
            f"{quote(k, safe='~')}={quote(v, safe='~')}" for k, v in sorted((query or {}).items())
        )
        signed_headers = ";".join(sorted(headers))
        canonical = "\n".join(
            [
                method,
                quote(path, safe="/~"),
                query_string,
                "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)),
                signed_headers,
                payload_hash,
            ]
        )
        scope = f"{day}/auto/storage/goog4_request"
        to_sign = "\n".join(
            ["GOOG4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()]
        )
        key = f"GOOG4{self.secret}".encode()
        for part in (day, "auto", "storage", "goog4_request"):
            key = hmac.new(key, part.encode(), hashlib.sha256).digest()
        signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        headers["authorization"] = (
            f"GOOG4-HMAC-SHA256 Credential={self.access_id}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        headers.pop("host")
        url = f"https://{self.host}{quote(path, safe='/~')}" + (f"?{query_string}" if query_string else "")
        return Request(url, data=body or None, method=method, headers=headers)

    def list_objects(self, bucket: str, prefix: str) -> dict[str, tuple[int, int]]:
        """Return `{object_name: (generation, size_bytes)}` under `prefix`."""
        found: dict[str, tuple[int, int]] = {}
        marker = ""
        while True:
            query = {"prefix": prefix, **({"marker": marker} if marker else {})}
            try:
                with urlopen(self._signed("GET", f"/{bucket}", {}, b"", query), timeout=60) as resp:
                    root = ElementTree.fromstring(resp.read())
            except HTTPError as exc:
                raise PublishError(f"listing gs://{bucket}/{prefix}: HTTP {exc.code} {exc.read()[:300]!r}") from exc
            ns = {"s3": root.tag.split("}")[0].strip("{")} if root.tag.startswith("{") else {}
            tag = (lambda t: f"s3:{t}") if ns else (lambda t: t)
            for item in root.findall(tag("Contents"), ns):
                name = item.findtext(tag("Key"), namespaces=ns)
                gen = int(item.findtext(tag("Generation"), namespaces=ns))
                size = int(item.findtext(tag("Size"), namespaces=ns) or 0)
                found[name] = (gen, size)
                marker = name
            if (root.findtext(tag("IsTruncated"), namespaces=ns) or "false").lower() != "true":
                return found

    def put(
        self,
        bucket: str,
        name: str,
        body: bytes,
        *,
        if_generation_match: int,
        cache_control: str = CACHE_CONTROL,
    ) -> int:
        headers = {
            "content-type": CONTENT_TYPE,
            "cache-control": cache_control,
            "x-goog-if-generation-match": str(if_generation_match),
        }
        try:
            with urlopen(self._signed("PUT", f"/{bucket}/{name}", headers, body), timeout=120) as resp:
                return int(resp.headers["x-goog-generation"])
        except HTTPError as exc:
            if exc.code == 412:
                raise PublishError(
                    f"gs://{bucket}/{name} moved past generation {if_generation_match} during this run"
                ) from exc
            raise PublishError(f"writing gs://{bucket}/{name}: HTTP {exc.code} {exc.read()[:300]!r}") from exc


def snapshot_sources(client: HmacClient | None) -> dict[str, tuple[int, int]]:
    """Return `{filename: (generation, size_bytes)}` for all source parquets."""
    if client is not None:
        listed = client.list_objects(BUCKET, f"{SOURCE_PREFIX}/")
        out: dict[str, tuple[int, int]] = {}
        for fname in PARQUET_FILES:
            key = f"{SOURCE_PREFIX}/{fname}"
            if key not in listed:
                raise PublishError(f"required source parquet missing: gs://{BUCKET}/{key}")
            out[fname] = listed[key]
        return out
    out = {}
    for fname in PARQUET_FILES:
        out[fname] = head_object(f"{SOURCE_BASE}/{fname}")
    return out


def read_live(client: HmacClient | None, obj: str) -> tuple[dict | None, int]:
    url = f"{PUBLIC_HOST}/{BUCKET}/{obj}"
    if client is not None:
        listed = client.list_objects(BUCKET, obj)
        if obj not in listed:
            return None, 0
        gen, _ = listed[obj]
        with urlopen(pinned(url, gen), timeout=60) as resp:
            return json.loads(resp.read()), gen
    try:
        with urlopen(url, timeout=60) as resp:
            return json.loads(resp.read()), int(resp.headers.get("x-goog-generation") or 0)
    except HTTPError as exc:
        if exc.code == 404:
            return None, 0
        raise


# ---------------------------------------------------------------------------
# Aggregation from pinned GCAT parquets
# ---------------------------------------------------------------------------


def orbit_family(op_orbit: str | None) -> str:
    if not op_orbit or op_orbit == "-":
        return "Other"
    if op_orbit in ("LEO/S", "LLEO/S"):
        return "SSO"
    prefix = op_orbit.split("/")[0]
    if prefix in ORBIT_REGIME_LABELS:
        return prefix
    return "Other"


def state_label(code: str | None) -> str:
    if not code or code == "-":
        return "Unknown"
    return STATE_NAMES.get(code, code)


def connect_and_register(sources: dict[str, tuple[int, int]]):
    import duckdb

    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    views = {
        "launch": "launch.parquet",
        "lv_info": "lv_info.parquet",
        "lvs_info": "lvs_info.parquet",
        "stages": "stages.parquet",
        "engine": "engine.parquet",
        "organizations": "organizations.parquet",
        "sites": "sites.parquet",
        "platform_info": "platform_info.parquet",
        "satcat": "satcat_three.parquet",
        "worlds": "worlds.parquet",
        "deepcat": "deepcat.parquet",
        "landercat": "landercat.parquet",
        "small_bodies": "small_bodies.parquet",
        "damit_models": "damit_models.parquet",
        "celestial_bodies": "celestial_bodies.parquet",
        "literary_books": "literary_books.parquet",
        "literary_body_references": "literary_body_references.parquet",
        "wikidata_media_works": "wikidata_media_works.parquet",
        "wikidata_media_body_references": "wikidata_media_body_references.parquet",
        "wikidata_media_rocket_references": "wikidata_media_rocket_references.parquet",
        "celestrak_gp": "celestrak_gp.parquet",
    }
    for view, fname in views.items():
        if fname not in sources:
            continue
        gen, _ = sources[fname]
        url = pinned(f"{SOURCE_BASE}/{fname}", gen)
        con.execute(f"CREATE VIEW {view} AS SELECT * FROM read_parquet('{url}')")
    return con


def query_rocket_stages(con) -> dict[str, list[dict]]:
    """Aggregate canonical stage specs per vehicle (including burn duration)."""
    rocket_stages: dict[str, list[dict]] = defaultdict(list)
    seen_stage_key: set[tuple[str, str, str]] = set()
    for (
        vname,
        st_no,
        st_name,
        mult,
        eng_name,
        eng_cnt,
        st_thrust,
        st_len,
        st_diam,
        st_dur,
    ) in con.execute("""
        SELECT lvs.name, lvs.stage_no, lvs.stage_name, max(lvs.multiplicity) AS mult,
               any_value(st.engine_name) AS eng_name, max(st.engine_count) AS eng_cnt,
               max(st.thrust) AS thrust, max(st.length) AS length, max(st.diameter) AS diameter,
               max(st.duration) AS duration
        FROM lvs_info lvs
        LEFT JOIN stages st ON lvs.stage_name = st.name
        WHERE lvs.stage_name IS NOT NULL AND lvs.stage_name != '-'
          AND coalesce(lvs.dummy, '-') = '-'
        GROUP BY 1, 2, 3
        ORDER BY 1, 2, 3
    """).fetchall():
        key = (vname, str(st_no), st_name)
        if key in seen_stage_key:
            continue
        seen_stage_key.add(key)
        rocket_stages[vname].append(
            {
                "stage_no": clean_str(st_no) or "1",
                "stage_name": st_name,
                "multiplicity": clean_int(mult) or 1,
                "engine_name": clean_str(eng_name),
                "engine_count": clean_int(eng_cnt),
                "thrust_kn": clean_num(st_thrust, 1),
                "length_m": clean_num(st_len, 2),
                "diameter_m": clean_num(st_diam, 2),
                "burn_duration_s": clean_num(st_dur, 1),
            }
        )
    return rocket_stages


def query_engine_units_flown(con) -> dict[str, int]:
    """Sum total physical engine units flown across orbital / deep-space launches.

    Deduplicates per (launch_id, stage_no, stage_name) before multiplying stage
    multiplicity by engine_count so multi-row lvs_info entries never double-count.
    """
    units: dict[str, int] = {}
    for ename, total in con.execute("""
        WITH launch_stage_engines AS (
            SELECT
                l.id AS launch_id,
                lvs.stage_no,
                lvs.stage_name,
                st.engine_name,
                max(coalesce(lvs.multiplicity, 1)) * max(coalesce(st.engine_count, 0)) AS stage_units
            FROM launch l
            JOIN lvs_info lvs
              ON l.vehicle_name = lvs.name AND l.vehicle_variant = lvs.variant
            JOIN stages st ON lvs.stage_name = st.name
            WHERE substr(l._launch_code, 1, 1) IN ('O', 'D', 'X')
              AND st.engine_name IS NOT NULL AND st.engine_name != '-'
              AND coalesce(lvs.dummy, '-') = '-'
            GROUP BY 1, 2, 3, 4
        )
        SELECT engine_name, coalesce(sum(stage_units), 0)::BIGINT AS engines_flown
        FROM launch_stage_engines
        GROUP BY 1
    """).fetchall():
        units[ename] = int(total)
    return units


def collect_all(sources: dict[str, tuple[int, int]], started: str) -> tuple[dict, dict]:
    con = connect_and_register(sources)
    try:
        return _run_queries(con, sources, started)
    finally:
        con.close()


def _run_queries(con, sources: dict[str, tuple[int, int]], started: str) -> tuple[dict, dict]:
    # ------------------------------------------------------------------
    # 0. Dataset inventory metadata
    # ------------------------------------------------------------------
    datasets = []
    view_by_file = {
        "launch.parquet": "launch",
        "lv_info.parquet": "lv_info",
        "lvs_info.parquet": "lvs_info",
        "stages.parquet": "stages",
        "engine.parquet": "engine",
        "organizations.parquet": "organizations",
        "sites.parquet": "sites",
        "platform_info.parquet": "platform_info",
        "satcat_three.parquet": "satcat",
        "worlds.parquet": "worlds",
        "deepcat.parquet": "deepcat",
        "landercat.parquet": "landercat",
        "small_bodies.parquet": "small_bodies",
        "damit_models.parquet": "damit_models",
        "celestial_bodies.parquet": "celestial_bodies",
        "literary_books.parquet": "literary_books",
        "literary_body_references.parquet": "literary_body_references",
        "wikidata_media_works.parquet": "wikidata_media_works",
        "wikidata_media_body_references.parquet": "wikidata_media_body_references",
        "wikidata_media_rocket_references.parquet": "wikidata_media_rocket_references",
        "celestrak_gp.parquet": "celestrak_gp",
    }
    latest_data_update = started
    for fname in PARQUET_FILES:
        if fname not in sources:
            continue
        v = view_by_file[fname]
        gen, size_bytes = sources[fname]
        ts_col = (
            "data_update_date"
            if v == "satcat"
            else "sbdb_updated_through"
            if v == "small_bodies"
            else "damit_updated_through"
            if v == "damit_models"
            else "celestial_updated_through"
            if v == "celestial_bodies"
            else "literary_updated_through"
            if v in ("literary_books", "literary_body_references")
            else "wikidata_media_updated_through"
            if v in ("wikidata_media_works", "wikidata_media_body_references", "wikidata_media_rocket_references")
            else "celestrak_gp_updated_through"
            if v == "celestrak_gp"
            else "data_updated_through"
        )
        row_count, updated_str = con.execute(
            f"SELECT count(*), max({ts_col})::VARCHAR FROM {v}"
        ).fetchone()
        cols = [
            {"name": c[0], "type": c[1]}
            for c in con.execute(f"DESCRIBE SELECT * FROM {v}").fetchall()
        ]
        if updated_str and fname == "launch.parquet":
            latest_data_update = updated_str[:10]
        datasets.append(
            {
                "name": fname,
                "url": f"{SOURCE_BASE}/{fname}",
                "description": PARQUET_DESCRIPTIONS[fname],
                "rows": int(row_count),
                "bytes": int(size_bytes),
                "generation": str(gen),
                "updated_at": updated_str,
                "column_count": len(cols),
                "columns": cols,
            }
        )

    # ------------------------------------------------------------------
    # 1. Core lookup maps (organizations & sites)
    # ------------------------------------------------------------------
    org_meta: dict[str, dict] = {}
    for row in con.execute("""
        SELECT code, u_code, state_code, type, class,
               t_start::VARCHAR, t_stop::VARCHAR,
               short_name, name, location, longitude, latitude,
               parent, short_e_name, _e_name, u_name, color
        FROM organizations
    """).fetchall():
        code = row[0]
        if not code:
            continue
        ename = format_bilingual_name(row[14], row[8], row[15], code)
        short_e = clean_str(row[13]) or clean_str(row[7]) or code
        org_meta[code] = {
            "code": code,
            "u_code": clean_str(row[1]),
            "state_code": clean_str(row[2]),
            "state": state_label(clean_str(row[2])),
            "type": clean_str(row[3]),
            "org_class": clean_str(row[4]),
            "org_class_label": ORG_CLASS_LABELS.get(clean_str(row[4]) or "", "Other"),
            "t_start": row[5],
            "t_stop": row[6],
            "name": ename,
            "short_name": short_e,
            "location": clean_str(row[9]),
            "longitude": clean_num(row[10], 4),
            "latitude": clean_num(row[11], 4),
            "parent": clean_str(row[12]),
            "color": clean_str(row[16]) or "#7FB7FF",
        }

    site_meta: dict[str, dict] = {}
    for row in con.execute("""
        SELECT key, u_code, type, state_code, t_start, t_stop,
               short_name, name, location, longitude, latitude, parent, e_name, u_name
        FROM sites
    """).fetchall():
        k = row[0]
        if not k:
            continue
        short = clean_str(row[6]) or k
        ename = format_bilingual_name(row[12], row[7], row[13], k, short_name=short, is_site=True)
        site_meta[k] = {
            "code": k,
            "u_code": clean_str(row[1]),
            "site_type": clean_str(row[2]) or "LS",
            "state_code": clean_str(row[3]),
            "state": state_label(clean_str(row[3])),
            "t_start": clean_str(row[4]),
            "t_stop": clean_str(row[5]),
            "short_name": short,
            "name": ename,
            "location": clean_str(row[8]),
            "longitude": clean_num(row[9], 4),
            "latitude": clean_num(row[10], 4),
            "parent": clean_str(row[11]),
        }

    # ------------------------------------------------------------------
    # 2. Rockets (all vehicles with orbital / deep-space / extraterrestrial launches)
    # ------------------------------------------------------------------
    log("aggregating rockets ...")
    rocket_slugs: set[str] = set()
    rocket_slug_by_name: dict[str, str] = {}

    rocket_launch_rows = con.execute("""
        SELECT
            vehicle_name,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')) AS orbital_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND substr(_launch_code, 2) = 'S') AS orbital_successes,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'D') AS deep_space_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'X') AS extraterrestrial_launches,
            count(*) AS total_launches,
            min(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS first_launch,
            max(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS latest_launch,
            sum(CASE WHEN substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND orb_pay IS NOT NULL AND orb_pay > 0 THEN orb_pay ELSE 0 END) AS total_orb_pay_t,
            max(CASE WHEN substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND orb_pay IS NOT NULL AND orb_pay > 0 THEN orb_pay ELSE NULL END) AS max_orb_pay_t
        FROM launch
        WHERE vehicle_name IS NOT NULL AND vehicle_name != '-'
        GROUP BY vehicle_name
        HAVING count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')) > 0
        ORDER BY orbital_launches DESC, vehicle_name ASC
    """).fetchall()

    # Load lv_info specs by vehicle name
    lv_specs_by_name: dict[str, list[dict]] = defaultdict(list)
    for row in con.execute("""
        SELECT name, variant, family, manufacturer, min_stage, max_stage,
               length, diameter, launch_mass, leo_capacity, gto_capacity,
               to_thrust, class, apogee, range
        FROM lv_info
        WHERE name IS NOT NULL AND name != '-'
    """).fetchall():
        lv_specs_by_name[row[0]].append(
            {
                "variant": clean_str(row[1]) or "-",
                "family": clean_str(row[2]),
                "manufacturer": clean_str(row[3]),
                "min_stage": clean_int(row[4]),
                "max_stage": clean_int(row[5]),
                "length_m": clean_num(row[6], 2),
                "diameter_m": clean_num(row[7], 2),
                "launch_mass_t": clean_num(row[8], 1),
                "leo_capacity_kg": clean_num(row[9], 0),
                "gto_capacity_kg": clean_num(row[10], 0),
                "to_thrust_kn": clean_int(row[11]),
                "vehicle_class": clean_str(row[12]),
                "apogee_km": clean_int(row[13]),
                "range_km": clean_int(row[14]),
            }
        )

    # Variant launch counts per vehicle
    variant_launches: dict[tuple[str, str], tuple[int, int]] = {}
    for vname, vvar, tot, suc in con.execute("""
        SELECT vehicle_name, coalesce(nullif(vehicle_variant, ''), '-'),
               count(*) AS n,
               count(*) FILTER (WHERE substr(_launch_code, 2) = 'S') AS s
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
        GROUP BY 1, 2
    """).fetchall():
        variant_launches[(vname, vvar)] = (int(tot), int(suc))

    # Yearly launch cadence per rocket
    rocket_yearly: dict[str, list[dict]] = defaultdict(list)
    for vname, yr, tot, suc in con.execute("""
        SELECT vehicle_name, extract(year FROM launch_date)::INT AS yr,
               count(*) AS n,
               count(*) FILTER (WHERE substr(_launch_code, 2) = 'S') AS s
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND launch_date IS NOT NULL
        GROUP BY 1, 2
        ORDER BY 1, 2
    """).fetchall():
        rocket_yearly[vname].append({"year": int(yr), "launches": int(tot), "successes": int(suc)})

    # Stages & engines per rocket (includes burn_duration_s for propulsion consumers)
    rocket_stages = query_rocket_stages(con)

    # Top launch sites & orgs per rocket
    rocket_sites_raw: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for vname, skey, n in con.execute("""
        SELECT vehicle_name, site_key, count(*) AS n
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND site_key IS NOT NULL AND site_key != '-'
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        rocket_sites_raw[vname].append((skey, int(n)))

    rocket_orgs_raw: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for vname, ocode, n in con.execute("""
        SELECT vehicle_name, org_code, count(*) AS n
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND org_code IS NOT NULL AND org_code != '-'
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        rocket_orgs_raw[vname].append((ocode, int(n)))

    # Orbit distribution per rocket
    rocket_orbits_raw: dict[str, list[dict]] = defaultdict(list)
    for vname, orb, n in con.execute("""
        SELECT vehicle_name, split_part(category, ' ', 2) AS orb, count(*) AS n
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND category IS NOT NULL AND split_part(category, ' ', 2) != ''
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        rocket_orbits_raw[vname].append({"orbit": orb, "launches": int(n)})

    for row in rocket_launch_rows:
        vname = row[0]
        rocket_slug_by_name[vname] = slugify(vname, rocket_slugs, "rocket")

    # ------------------------------------------------------------------
    # 3. Engines (flight-proven orbital + notable high-thrust engines)
    # ------------------------------------------------------------------
    log("aggregating engines ...")
    engine_flights: dict[str, tuple[int, int]] = {}
    engine_vehicles: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for ename, vname, n in con.execute("""
        SELECT st.engine_name, l.vehicle_name, count(DISTINCT l.id) AS n
        FROM launch l
        JOIN lvs_info lvs
          ON l.vehicle_name = lvs.name AND l.vehicle_variant = lvs.variant
        JOIN stages st ON lvs.stage_name = st.name
        WHERE substr(l._launch_code, 1, 1) IN ('O', 'D', 'X')
          AND st.engine_name IS NOT NULL AND st.engine_name != '-'
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        engine_vehicles[ename].append((vname, int(n)))

    for ename, n, s in con.execute("""
        SELECT st.engine_name,
               count(DISTINCT l.id) AS n,
               count(DISTINCT l.id) FILTER (WHERE substr(l._launch_code, 2) = 'S') AS s
        FROM launch l
        JOIN lvs_info lvs
          ON l.vehicle_name = lvs.name AND l.vehicle_variant = lvs.variant
        JOIN stages st ON lvs.stage_name = st.name
        WHERE substr(l._launch_code, 1, 1) IN ('O', 'D', 'X')
          AND st.engine_name IS NOT NULL AND st.engine_name != '-'
        GROUP BY 1
    """).fetchall():
        engine_flights[ename] = (int(n), int(s))

    engine_units_flown = query_engine_units_flown(con)

    engine_stages: dict[str, list[str]] = defaultdict(list)
    for ename, sname in con.execute("""
        SELECT DISTINCT engine_name, name
        FROM stages
        WHERE engine_name IS NOT NULL AND engine_name != '-'
        ORDER BY 1, 2
    """).fetchall():
        engine_stages[ename].append(sname)

    # Map each engine to lower (booster / 1st stage) and/or upper (2nd+ / kick stage)
    # using GCAT's canonical lvs_info.stage_no stack positions (-1/0/1/A = lower; 2+/C/F/P = upper).
    engine_stage_roles_raw: dict[str, set[str]] = defaultdict(set)
    for ename, stage_no in con.execute("""
        SELECT DISTINCT st.engine_name, lvs.stage_no
        FROM stages st
        JOIN lvs_info lvs ON lvs.stage_name = st.name
        WHERE st.engine_name IS NOT NULL AND st.engine_name != '-'
          AND lvs.stage_no IS NOT NULL AND lvs.stage_no != '-'
    """).fetchall():
        sno = str(stage_no).strip()
        if sno in ("-1", "0", "1", "A"):
            engine_stage_roles_raw[ename].add("lower")
        elif sno in ("C", "F", "P") or (sno.isdigit() and int(sno) >= 2):
            engine_stage_roles_raw[ename].add("upper")

    def resolve_engine_stage_roles(ename: str, usage: str | None) -> list[str]:
        roles = set(engine_stage_roles_raw.get(ename, ()))
        if not roles:
            u = (usage or "").lower()
            nl = ename.lower()
            if (
                re.search(r"\[(0|1)\]|\bst(?:age)?\s*1\b|\bbooster\b", u)
                or nl.endswith(" sl")
                or " sl " in nl
            ):
                roles.add("lower")
            if (
                re.search(r"\[([2-6]|f)\]|\bst(?:age)?\s*[2-6]\b|\bupper\b|\bkick\b|\bapogee\b", u)
                or "vac" in nl
                or "vacuum" in u
            ):
                roles.add("upper")
        return [r for r in ("lower", "upper") if r in roles]

    engine_rows = con.execute("""
        SELECT name, manufacturer, family, alt_name, oxidizer, fuel,
               mass, impulse, thrust, isp, duration, chambers, date, usage, "group"
        FROM engine
        WHERE name IS NOT NULL AND name != '-'
    """).fetchall()

    engine_candidates = []
    for row in engine_rows:
        ename = row[0]
        flights, successes = engine_flights.get(ename, (0, 0))
        thrust = clean_num(row[8], 2)
        isp = clean_num(row[9], 1)
        group = clean_str(row[14]) or "Unspecified"
        # Score to prioritize orbital flight-proven engines, then high-thrust liquid/modern engines
        engine_candidates.append(
            (
                flights,
                1 if group != "Solid" else 0,
                thrust or 0.0,
                isp or 0.0,
                row,
                successes,
            )
        )
    engine_candidates.sort(key=lambda x: (-x[0], -x[1], -x[2], -x[3], x[4][0]))
    selected_engines = engine_candidates[:MAX_ENGINES]
    engine_slugs: set[str] = set()
    engine_slug_by_name: dict[str, str] = {}
    for _, _, _, _, row, _ in selected_engines:
        engine_slug_by_name[row[0]] = slugify(row[0], engine_slugs, "engine")

    # ------------------------------------------------------------------
    # 4. Launch Sites (all orbital / deep-space / extraterrestrial sites)
    # ------------------------------------------------------------------
    log("aggregating launch sites ...")
    site_launch_rows = con.execute("""
        SELECT
            site_key,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')) AS orbital_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND substr(_launch_code, 2) = 'S') AS orbital_successes,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'D') AS deep_space_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'X') AS extraterrestrial_launches,
            count(*) AS total_launches,
            min(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS first_launch,
            max(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS latest_launch,
            sum(CASE WHEN substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND orb_pay IS NOT NULL AND orb_pay > 0 THEN orb_pay ELSE 0 END) AS total_orb_pay_t,
            count(DISTINCT launch_pad) FILTER (WHERE launch_pad IS NOT NULL AND launch_pad != '-') AS pad_count
        FROM launch
        WHERE site_key IS NOT NULL AND site_key != '-'
        GROUP BY site_key
        HAVING count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')) > 0
        ORDER BY orbital_launches DESC, site_key ASC
    """).fetchall()

    site_slugs: set[str] = set()
    site_slug_by_code: dict[str, str] = {}
    for row in site_launch_rows:
        code = row[0]
        meta = site_meta.get(code, {})
        base = meta.get("short_name") or meta.get("name") or code
        # Prefer stable code-based slug when short_name is long or non-ASCII
        slug_seed = f"{code}-{base}" if len(code) <= 8 else base
        site_slug_by_code[code] = slugify(slug_seed, site_slugs, "site")

    site_yearly: dict[str, list[dict]] = defaultdict(list)
    for skey, yr, n, s in con.execute("""
        SELECT site_key, extract(year FROM launch_date)::INT AS yr,
               count(*) AS n,
               count(*) FILTER (WHERE substr(_launch_code, 2) = 'S') AS s
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND site_key IS NOT NULL AND site_key != '-' AND launch_date IS NOT NULL
        GROUP BY 1, 2
        ORDER BY 1, 2
    """).fetchall():
        site_yearly[skey].append({"year": int(yr), "launches": int(n), "successes": int(s)})

    site_rockets_raw: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for skey, vname, n in con.execute("""
        SELECT site_key, vehicle_name, count(*) AS n
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND site_key IS NOT NULL AND site_key != '-'
          AND vehicle_name IS NOT NULL AND vehicle_name != '-'
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        site_rockets_raw[skey].append((vname, int(n)))

    site_orgs_raw: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for skey, ocode, n in con.execute("""
        SELECT site_key, org_code, count(*) AS n
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND site_key IS NOT NULL AND site_key != '-'
          AND org_code IS NOT NULL AND org_code != '-'
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        site_orgs_raw[skey].append((ocode, int(n)))

    # ------------------------------------------------------------------
    # 5. Organizations (launch agencies, satellite owners & manufacturers)
    # ------------------------------------------------------------------
    log("aggregating organizations ...")
    org_launch_stats: dict[str, dict] = {}
    for row in con.execute("""
        SELECT
            org_code,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')) AS orbital_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND substr(_launch_code, 2) = 'S') AS orbital_successes,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'D') AS deep_space_launches,
            count(*) AS total_launches,
            min(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS first_launch,
            max(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS latest_launch,
            sum(CASE WHEN substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND orb_pay IS NOT NULL AND orb_pay > 0 THEN orb_pay ELSE 0 END) AS total_orb_pay_t
        FROM launch
        WHERE org_code IS NOT NULL AND org_code != '-'
        GROUP BY org_code
    """).fetchall():
        org_launch_stats[row[0]] = {
            "orbital_launches": int(row[1]),
            "orbital_successes": int(row[2]),
            "deep_space_launches": int(row[3]),
            "total_launches": int(row[4]),
            "first_launch": row[5],
            "latest_launch": row[6],
            "total_orb_pay_t": clean_num(row[7], 1) or 0.0,
        }

    org_sat_stats: dict[str, dict] = {}
    for ocode, tot_obj, payloads, active_payloads, dso_cnt in con.execute("""
        SELECT
            "Owner",
            count(*) AS tot_obj,
            count(*) FILTER (WHERE substr("Type", 1, 1) = 'P') AS payloads,
            count(*) FILTER (WHERE substr("Type", 1, 1) = 'P' AND "Status" IN ('O', 'AO', 'AO IN', 'DK')) AS active_payloads,
            count(*) FILTER (WHERE "Status" = 'DSO') AS dso_cnt
        FROM satcat
        WHERE "Owner" IS NOT NULL AND "Owner" != '-'
        GROUP BY 1
    """).fetchall():
        org_sat_stats[ocode] = {
            "objects_owned": int(tot_obj),
            "payloads_owned": int(payloads),
            "active_payloads": int(active_payloads),
            "deep_space_objects": int(dso_cnt),
        }

    org_mfg_vehicles: dict[str, list[str]] = defaultdict(list)
    for mcode, vname in con.execute("""
        SELECT DISTINCT manufacturer, name
        FROM lv_info
        WHERE manufacturer IS NOT NULL AND manufacturer != '-' AND name IS NOT NULL AND name != '-'
        ORDER BY 1, 2
    """).fetchall():
        org_mfg_vehicles[mcode].append(vname)

    org_mfg_engines: dict[str, list[str]] = defaultdict(list)
    for mcode, ename in con.execute("""
        SELECT DISTINCT manufacturer, name
        FROM engine
        WHERE manufacturer IS NOT NULL AND manufacturer != '-' AND name IS NOT NULL AND name != '-'
        ORDER BY 1, 2
    """).fetchall():
        org_mfg_engines[mcode].append(ename)

    org_rockets_raw: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for ocode, vname, n in con.execute("""
        SELECT org_code, vehicle_name, count(*) AS n
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND org_code IS NOT NULL AND org_code != '-'
          AND vehicle_name IS NOT NULL AND vehicle_name != '-'
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        org_rockets_raw[ocode].append((vname, int(n)))

    org_sites_raw: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for ocode, skey, n in con.execute("""
        SELECT org_code, site_key, count(*) AS n
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND org_code IS NOT NULL AND org_code != '-'
          AND site_key IS NOT NULL AND site_key != '-'
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
    """).fetchall():
        org_sites_raw[ocode].append((skey, int(n)))

    org_yearly: dict[str, list[dict]] = defaultdict(list)
    for ocode, yr, n, s in con.execute("""
        SELECT org_code, extract(year FROM launch_date)::INT AS yr,
               count(*) AS n,
               count(*) FILTER (WHERE substr(_launch_code, 2) = 'S') AS s
        FROM launch
        WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
          AND org_code IS NOT NULL AND org_code != '-' AND launch_date IS NOT NULL
        GROUP BY 1, 2
        ORDER BY 1, 2
    """).fetchall():
        org_yearly[ocode].append({"year": int(yr), "launches": int(n), "successes": int(s)})

    all_org_codes = set(org_launch_stats) | set(org_sat_stats) | set(org_mfg_vehicles)
    org_scored = []
    for code in all_org_codes:
        ls = org_launch_stats.get(code, {})
        ss = org_sat_stats.get(code, {})
        orb_l = ls.get("orbital_launches", 0)
        pays = ss.get("payloads_owned", 0)
        mfg_v = len(org_mfg_vehicles.get(code, []))
        if orb_l == 0 and pays < 3 and mfg_v == 0:
            continue
        score = orb_l * 100 + pays * 5 + mfg_v * 20
        org_scored.append((orb_l, pays, score, code))
    org_scored.sort(key=lambda x: (-x[0], -x[1], -x[2], x[3]))
    selected_org_codes = [c for _, _, _, c in org_scored[:MAX_ORGS]]
    org_slugs: set[str] = set()
    org_slug_by_code: dict[str, str] = {}
    for code in selected_org_codes:
        meta = org_meta.get(code, {})
        short = meta.get("short_name") or code
        seed = code if len(code) <= 10 and short.lower() == code.lower() else f"{code}-{short}"
        org_slug_by_code[code] = slugify(seed, org_slugs, "org")

    # ------------------------------------------------------------------
    # 6. Assemble Rockets, Engines, Sites, Organizations with cross-links
    # ------------------------------------------------------------------
    rockets = []
    for rank, row in enumerate(rocket_launch_rows, 1):
        vname = row[0]
        orb_l, orb_s = int(row[1]), int(row[2])
        specs = lv_specs_by_name.get(vname, [])
        # Representative spec: pick the variant with highest launch count or LEO capacity
        primary_spec = max(
            specs,
            key=lambda sp: (
                variant_launches.get((vname, sp["variant"]), (0, 0))[0],
                sp["leo_capacity_kg"] or 0,
                sp["launch_mass_t"] or 0,
            ),
            default={},
        )
        mfg_code = primary_spec.get("manufacturer")
        mfg_info = org_meta.get(mfg_code or "", {})
        variants_list = []
        for sp in specs:
            vl, vs = variant_launches.get((vname, sp["variant"]), (0, 0))
            variants_list.append(
                {
                    "variant": sp["variant"],
                    "launches": vl,
                    "successes": vs,
                    "length_m": sp["length_m"],
                    "diameter_m": sp["diameter_m"],
                    "launch_mass_t": sp["launch_mass_t"],
                    "leo_capacity_kg": sp["leo_capacity_kg"],
                    "gto_capacity_kg": sp["gto_capacity_kg"],
                    "to_thrust_kn": sp["to_thrust_kn"],
                }
            )
        variants_list.sort(key=lambda x: (-x["launches"], x["variant"]))

        stage_entries = []
        engine_names_seen: list[str] = []
        for st in rocket_stages.get(vname, [])[:12]:
            en = st["engine_name"]
            if en and en not in engine_names_seen:
                engine_names_seen.append(en)
            stage_entries.append(
                {
                    **st,
                    "engine_slug": engine_slug_by_name.get(en) if en else None,
                }
            )

        sites_list = [
            {
                "code": sk,
                "name": site_meta.get(sk, {}).get("name") or sk,
                "state": site_meta.get(sk, {}).get("state") or "Unknown",
                "slug": site_slug_by_code.get(sk),
                "launches": n,
            }
            for sk, n in rocket_sites_raw.get(vname, [])[:10]
        ]
        orgs_list = [
            {
                "code": oc,
                "name": org_meta.get(oc, {}).get("short_name") or oc,
                "full_name": org_meta.get(oc, {}).get("name") or oc,
                "slug": org_slug_by_code.get(oc),
                "launches": n,
            }
            for oc, n in rocket_orgs_raw.get(vname, [])[:10]
        ]

        # Derive state from manufacturer or primary launch organization
        state_code = mfg_info.get("state_code")
        if not state_code and orgs_list:
            state_code = org_meta.get(orgs_list[0]["code"], {}).get("state_code")

        rockets.append(
            {
                "rank": rank,
                "slug": rocket_slug_by_name[vname],
                "name": vname,
                "family": primary_spec.get("family") or vname,
                "vehicle_class": primary_spec.get("vehicle_class") or "O",
                "vehicle_class_label": CLASS_LABELS.get(primary_spec.get("vehicle_class") or "O", "Orbital"),
                "manufacturer_code": mfg_code,
                "manufacturer_name": mfg_info.get("name") or mfg_code,
                "manufacturer_slug": org_slug_by_code.get(mfg_code) if mfg_code else None,
                "state_code": state_code,
                "state": state_label(state_code),
                "color": org_meta.get(mfg_code or (orgs_list[0]["code"] if orgs_list else ""), {}).get("color", "#7FB7FF"),
                "orbital_launches": orb_l,
                "orbital_successes": orb_s,
                "success_rate": round((orb_s / orb_l) * 100, 1) if orb_l else 0.0,
                "deep_space_launches": int(row[3]),
                "extraterrestrial_launches": int(row[4]),
                "total_launches": int(row[5]),
                "first_launch": row[6],
                "latest_launch": row[7],
                "total_orb_pay_t": clean_num(row[8], 1) or 0.0,
                "max_orb_pay_t": clean_num(row[9], 2),
                "length_m": primary_spec.get("length_m"),
                "diameter_m": primary_spec.get("diameter_m"),
                "launch_mass_t": primary_spec.get("launch_mass_t"),
                "leo_capacity_kg": primary_spec.get("leo_capacity_kg"),
                "gto_capacity_kg": primary_spec.get("gto_capacity_kg"),
                "to_thrust_kn": primary_spec.get("to_thrust_kn"),
                "min_stage": primary_spec.get("min_stage"),
                "max_stage": primary_spec.get("max_stage"),
                "variant_count": len(variants_list),
                "variants": variants_list[:15],
                "stages": stage_entries,
                "engines": [
                    {"name": en, "slug": engine_slug_by_name.get(en)} for en in engine_names_seen[:10]
                ],
                "sites": sites_list,
                "organizations": orgs_list,
                "orbits": rocket_orbits_raw.get(vname, [])[:8],
                "yearly": rocket_yearly.get(vname, []),
            }
        )

    engines = []
    for rank, (flights, _, _, _, row, successes) in enumerate(selected_engines, 1):
        ename = row[0]
        mfg_code = clean_str(row[1])
        mfg_info = org_meta.get(mfg_code or "", {})
        vehs = [
            {
                "name": vn,
                "slug": rocket_slug_by_name.get(vn),
                "launches": n,
            }
            for vn, n in engine_vehicles.get(ename, [])[:12]
        ]
        engines.append(
            {
                "rank": rank,
                "slug": engine_slug_by_name[ename],
                "name": ename,
                "alt_name": clean_str(row[3]),
                "family": clean_str(row[2]),
                "group": clean_str(row[14]) or "Unspecified",
                "oxidizer": clean_str(row[4]),
                "fuel": clean_str(row[5]),
                "manufacturer_code": mfg_code,
                "manufacturer_name": mfg_info.get("name") or mfg_code,
                "manufacturer_slug": org_slug_by_code.get(mfg_code) if mfg_code else None,
                "state_code": mfg_info.get("state_code"),
                "state": state_label(mfg_info.get("state_code")),
                "mass_kg": clean_num(row[6], 1),
                "impulse_kns": clean_int(row[7]),
                "thrust_kn": clean_num(row[8], 2),
                "isp_s": clean_num(row[9], 1),
                "duration_s": clean_num(row[10], 1),
                "chambers": clean_int(row[11]),
                "first_flight": clean_str(row[12]),
                "usage": clean_str(row[13]),
                "stage_roles": resolve_engine_stage_roles(ename, clean_str(row[13])),
                "orbital_flights": flights,
                "orbital_successes": successes,
                "engines_flown": engine_units_flown.get(ename, 0),
                "vehicles": vehs,
                "stages": engine_stages.get(ename, [])[:12],
            }
        )

    sites = []
    for rank, row in enumerate(site_launch_rows, 1):
        code = row[0]
        meta = site_meta.get(code, {})
        orb_l, orb_s = int(row[1]), int(row[2])
        is_extra = int(row[4]) > 0 and int(row[4]) == orb_l
        state_c = meta.get("state_code") or ("LUNA" if is_extra else None)
        sites.append(
            {
                "rank": rank,
                "slug": site_slug_by_code[code],
                "code": code,
                "name": meta.get("name") or code,
                "short_name": meta.get("short_name") or code,
                "location": meta.get("location"),
                "site_type": meta.get("site_type") or ("XL" if is_extra else "LS"),
                "is_extraterrestrial": is_extra,
                "state_code": state_c,
                "state": state_label(state_c),
                "latitude": meta.get("latitude"),
                "longitude": meta.get("longitude"),
                "t_start": meta.get("t_start"),
                "t_stop": meta.get("t_stop"),
                "orbital_launches": orb_l,
                "orbital_successes": orb_s,
                "success_rate": round((orb_s / orb_l) * 100, 1) if orb_l else 0.0,
                "deep_space_launches": int(row[3]),
                "extraterrestrial_launches": int(row[4]),
                "total_launches": int(row[5]),
                "first_launch": row[6],
                "latest_launch": row[7],
                "total_orb_pay_t": clean_num(row[8], 1) or 0.0,
                "pad_count": int(row[9]),
                "rockets": [
                    {"name": vn, "slug": rocket_slug_by_name.get(vn), "launches": n}
                    for vn, n in site_rockets_raw.get(code, [])[:12]
                ],
                "organizations": [
                    {
                        "code": oc,
                        "name": org_meta.get(oc, {}).get("short_name") or oc,
                        "slug": org_slug_by_code.get(oc),
                        "launches": n,
                    }
                    for oc, n in site_orgs_raw.get(code, [])[:10]
                ],
                "yearly": site_yearly.get(code, []),
            }
        )

    organizations = []
    for rank, code in enumerate(selected_org_codes, 1):
        meta = org_meta.get(code, {})
        ls = org_launch_stats.get(code, {})
        ss = org_sat_stats.get(code, {})
        orb_l = ls.get("orbital_launches", 0)
        orb_s = ls.get("orbital_successes", 0)
        organizations.append(
            {
                "rank": rank,
                "slug": org_slug_by_code[code],
                "code": code,
                "name": meta.get("name") or code,
                "short_name": meta.get("short_name") or code,
                "state_code": meta.get("state_code"),
                "state": meta.get("state") or "Unknown",
                "org_class": meta.get("org_class"),
                "org_class_label": meta.get("org_class_label") or "Other",
                "org_type": meta.get("type"),
                "location": meta.get("location"),
                "latitude": meta.get("latitude"),
                "longitude": meta.get("longitude"),
                "t_start": meta.get("t_start"),
                "t_stop": meta.get("t_stop"),
                "color": meta.get("color") or "#7FB7FF",
                "orbital_launches": orb_l,
                "orbital_successes": orb_s,
                "success_rate": round((orb_s / orb_l) * 100, 1) if orb_l else None,
                "deep_space_launches": ls.get("deep_space_launches", 0),
                "total_launches": ls.get("total_launches", 0),
                "first_launch": ls.get("first_launch"),
                "latest_launch": ls.get("latest_launch"),
                "total_orb_pay_t": ls.get("total_orb_pay_t", 0.0),
                "objects_owned": ss.get("objects_owned", 0),
                "payloads_owned": ss.get("payloads_owned", 0),
                "active_payloads": ss.get("active_payloads", 0),
                "deep_space_objects": ss.get("deep_space_objects", 0),
                "rockets_operated": [
                    {"name": vn, "slug": rocket_slug_by_name.get(vn), "launches": n}
                    for vn, n in org_rockets_raw.get(code, [])[:12]
                ],
                "rockets_manufactured": [
                    {"name": vn, "slug": rocket_slug_by_name.get(vn)}
                    for vn in org_mfg_vehicles.get(code, [])[:12]
                    if vn in rocket_slug_by_name
                ],
                "engines_manufactured": [
                    {"name": en, "slug": engine_slug_by_name.get(en)}
                    for en in org_mfg_engines.get(code, [])[:12]
                    if en in engine_slug_by_name
                ],
                "sites": [
                    {
                        "code": sk,
                        "name": site_meta.get(sk, {}).get("name") or sk,
                        "slug": site_slug_by_code.get(sk),
                        "launches": n,
                    }
                    for sk, n in org_sites_raw.get(code, [])[:10]
                ],
                "yearly": org_yearly.get(code, []),
            }
        )

    # ------------------------------------------------------------------
    # 7. Celestial Objects (all-catalogue aggregates + 300 curated notable spacecraft)
    # ------------------------------------------------------------------
    log("aggregating celestial objects ...")
    obj_summary_row = con.execute("""
        SELECT
            count(*) AS total_objects,
            count(*) FILTER (WHERE substr("Type", 1, 1) = 'P') AS total_payloads,
            count(*) FILTER (WHERE substr("Type", 1, 1) = 'R') AS total_rocket_bodies,
            count(*) FILTER (WHERE substr("Type", 1, 1) = 'C') AS total_components,
            count(*) FILTER (WHERE substr("Type", 1, 1) = 'D') AS total_debris,
            count(*) FILTER (WHERE "Status" IN ('O', 'OX', 'AO', 'AO IN', 'DK')) AS objects_in_orbit,
            count(*) FILTER (WHERE substr("Type", 1, 1) = 'P' AND "Status" IN ('O', 'AO', 'AO IN', 'DK')) AS active_payloads,
            count(*) FILTER (WHERE "Status" IN ('DSO', 'DSA')) AS deep_space_objects,
            count(*) FILTER (WHERE "Status" IN ('R', 'D', 'AR')) AS reentered_objects,
            count(*) FILTER (WHERE "Status" IN ('L', 'L?')) AS landed_objects
        FROM satcat
    """).fetchone()

    # Orbital regime breakdown
    orbit_counts: dict[str, dict] = defaultdict(lambda: {"objects": 0, "payloads": 0, "in_orbit": 0})
    for op_orb, n, p, in_orb in con.execute("""
        SELECT "OpOrbit",
               count(*) AS n,
               count(*) FILTER (WHERE substr("Type", 1, 1) = 'P') AS p,
               count(*) FILTER (WHERE "Status" IN ('O', 'OX', 'AO', 'AO IN', 'DK', 'DSO')) AS in_orb
        FROM satcat
        GROUP BY 1
    """).fetchall():
        fam = orbit_family(op_orb)
        orbit_counts[fam]["objects"] += int(n)
        orbit_counts[fam]["payloads"] += int(p)
        orbit_counts[fam]["in_orbit"] += int(in_orb)

    orbit_order = ["LLEO", "LEO", "SSO", "MEO", "GTO", "GEO", "HEO", "VHEO", "CLO", "EEO", "DSO"]
    orbit_breakdown = []
    for code in orbit_order:
        if code in orbit_counts and orbit_counts[code]["objects"] > 0:
            orbit_breakdown.append(
                {
                    "code": code,
                    "label": ORBIT_REGIME_LABELS.get(code, code),
                    "objects": orbit_counts[code]["objects"],
                    "payloads": orbit_counts[code]["payloads"],
                    "in_orbit": orbit_counts[code]["in_orbit"],
                }
            )

    # Top satellite buses / constellations
    top_buses = [
        {"bus": row[0], "payloads": int(row[1]), "in_orbit": int(row[2])}
        for row in con.execute("""
            SELECT "Bus", count(*) AS n,
                   count(*) FILTER (WHERE "Status" IN ('O', 'AO', 'AO IN', 'DK')) AS in_orb
            FROM satcat
            WHERE substr("Type", 1, 1) = 'P' AND "Bus" IS NOT NULL AND "Bus" != '-'
            GROUP BY 1
            ORDER BY 2 DESC
            LIMIT 15
        """).fetchall()
    ]

    # Curated 300 notable space objects:
    #   1) All landmark JCATs
    #   2) Notable deep-space payloads (`Status = 'DSO'`)
    #   3) High-mass / station / human-flight / scientific payloads (capped at 3 per bus/name-prefix to ensure diversity)
    landmark_sql = ", ".join(f"'{j}'" for j in sorted(LANDMARK_JCATS))
    raw_objects = con.execute(f"""
        SELECT
            s."JCAT", s."Satcat", s."Launch_Tag", s."Type", s."Name", s."PLName",
            s."LDate"::VARCHAR, s."Primary", s."Status", s."Dest",
            s."Owner", s."State", s."Manufacturer", s."Bus",
            s."Mass", s."DryMass", s."Length", s."Diameter", s."Span", s."Shape",
            s."Perigee", s."Apogee", s."Inc", s."OpOrbit", s."AltNames",
            l.vehicle_name, l.site_key, l.mission,
            CASE WHEN s."JCAT" IN ({landmark_sql}) THEN 1 ELSE 0 END AS is_landmark
        FROM satcat s
        LEFT JOIN launch l ON s."Launch_Tag" = l.id
        WHERE s."JCAT" IN ({landmark_sql})
           OR (
               substr(s."Type", 1, 1) = 'P'
               AND s."Name" IS NOT NULL AND s."Name" != '-'
               AND (
                   s."Status" = 'DSO'
                   OR s."OpOrbit" IN ('DSO', 'EEO', 'CLO', 'VHEO')
                   OR coalesce(s."Mass", 0) >= 3500
               )
           )
        ORDER BY
            is_landmark DESC,
            CASE WHEN s."Status" = 'DSO' THEN 1 ELSE 0 END DESC,
            coalesce(s."Mass", 0) DESC,
            s."LDate" ASC NULLS LAST
        LIMIT 1200
    """).fetchall()

    selected_objects_raw = []
    bus_seen: dict[str, int] = defaultdict(int)
    name_prefix_seen: dict[str, int] = defaultdict(int)
    seen_jcats: set[str] = set()

    for row in raw_objects:
        jcat = row[0]
        if jcat in seen_jcats:
            continue
        is_landmark = bool(row[28])
        name = clean_str(row[4]) or jcat
        bus = clean_str(row[13]) or ""
        prefix = re.split(r"[\s\-(]+", name)[0].lower()
        if not is_landmark:
            # Avoid filling the catalogue with 100 repetitive Shuttle/Progress/Starlink/Shenzhou rows
            if bus and bus_seen[bus] >= 4:
                continue
            if prefix and name_prefix_seen[prefix] >= 4:
                continue
        seen_jcats.add(jcat)
        if bus:
            bus_seen[bus] += 1
        if prefix:
            name_prefix_seen[prefix] += 1
        selected_objects_raw.append(row)
        if len(selected_objects_raw) >= MAX_OBJECTS:
            break

    # Load live CelesTrak GP orbital elements keyed by normalized NORAD catalog ID
    gp_by_norad: dict[str, dict] = {}
    gp_total_tracked = 0
    gp_updated_through: str | None = None
    if "celestrak_gp.parquet" in sources:
        gp_rows = con.execute("""
            SELECT
                norad_cat_id,
                object_name,
                object_id,
                epoch::VARCHAR,
                mean_motion,
                eccentricity,
                inclination_deg,
                ra_of_asc_node_deg,
                arg_of_pericenter_deg,
                mean_anomaly_deg,
                bstar,
                rev_at_epoch,
                semi_major_axis_km,
                orbital_period_min,
                perigee_km,
                apogee_km,
                orbit_regime,
                celestrak_gp_updated_through::VARCHAR
            FROM celestrak_gp
        """).fetchall()
        gp_total_tracked = len(gp_rows)
        for gr in gp_rows:
            if gr[0] is None:
                continue
            norad_key = str(int(gr[0]))
            if gr[17] and (gp_updated_through is None or gr[17] > gp_updated_through):
                gp_updated_through = gr[17]
            gp_by_norad[norad_key] = {
                "norad_cat_id": int(gr[0]),
                "object_name": clean_str(gr[1]),
                "object_id": clean_str(gr[2]),
                "epoch": gr[3],
                "mean_motion": clean_num(gr[4], 8),
                "eccentricity": clean_num(gr[5], 7),
                "inclination_deg": clean_num(gr[6], 4),
                "raan_deg": clean_num(gr[7], 4),
                "arg_pericenter_deg": clean_num(gr[8], 4),
                "mean_anomaly_deg": clean_num(gr[9], 4),
                "bstar": clean_num(gr[10], 8),
                "rev_at_epoch": clean_int(gr[11]),
                "semi_major_axis_km": clean_num(gr[12], 2),
                "period_min": clean_num(gr[13], 2),
                "perigee_km": clean_num(gr[14], 1),
                "apogee_km": clean_num(gr[15], 1),
                "orbit_regime": clean_str(gr[16]),
            }
        object_stats["active_gp_tracked"] = gp_total_tracked
        object_stats["gp_updated_through"] = gp_updated_through

    object_slugs: set[str] = set()
    objects = []
    for rank, row in enumerate(selected_objects_raw, 1):
        jcat = row[0]
        satcat_clean = clean_str(row[1])
        norad_lookup = satcat_clean.lstrip("0") if satcat_clean and satcat_clean.isdigit() else None
        gp_rec = gp_by_norad.get(norad_lookup) if norad_lookup else None
        name = clean_str(row[4]) or jcat
        slug = slugify(f"{name}-{jcat}" if len(name) < 4 else name, object_slugs, "object")
        owner_code = clean_str(row[10])
        mfg_code = clean_str(row[12])
        state_c = clean_str(row[11])
        op_orb = clean_str(row[23])
        status_c = clean_str(row[8]) or "O"
        vname = clean_str(row[25])
        skey = clean_str(row[26])
        perigee_val = clean_int(row[20])
        apogee_val = clean_num(row[21], 1)
        inc_val = clean_num(row[22], 2)
        if gp_rec is not None:
            if perigee_val is None and gp_rec["perigee_km"] is not None:
                perigee_val = int(round(gp_rec["perigee_km"]))
            if apogee_val is None and gp_rec["apogee_km"] is not None:
                apogee_val = gp_rec["apogee_km"]
            if inc_val is None and gp_rec["inclination_deg"] is not None:
                inc_val = round(gp_rec["inclination_deg"], 2)
        obj_entry = {
                "rank": rank,
                "slug": slug,
                "jcat": jcat,
                "satcat": satcat_clean,
                "launch_tag": clean_str(row[2]),
                "name": name,
                "pl_name": clean_str(row[5]),
                "object_type": clean_str(row[3]) or "P",
                "launch_date": row[6],
                "primary_body": clean_str(row[7]) or "Earth",
                "status": status_c,
                "status_label": STATUS_LABELS.get(status_c, status_c),
                "dest": clean_str(row[9]),
                "owner_code": owner_code,
                "owner_name": org_meta.get(owner_code or "", {}).get("name") or owner_code,
                "owner_slug": org_slug_by_code.get(owner_code) if owner_code else None,
                "manufacturer_code": mfg_code,
                "manufacturer_name": org_meta.get(mfg_code or "", {}).get("name") or mfg_code,
                "manufacturer_slug": org_slug_by_code.get(mfg_code) if mfg_code else None,
                "state_code": state_c,
                "state": state_label(state_c),
                "bus": clean_str(row[13]),
                "mass_kg": clean_num(row[14], 1),
                "dry_mass_kg": clean_num(row[15], 1),
                "length_m": clean_num(row[16], 2),
                "diameter_m": clean_num(row[17], 2),
                "span_m": clean_num(row[18], 2),
                "shape": clean_str(row[19]),
                "perigee_km": perigee_val,
                "apogee_km": apogee_val,
                "inclination_deg": inc_val,
                "op_orbit": op_orb,
                "orbit_regime": orbit_family(op_orb),
                "orbit_regime_label": ORBIT_REGIME_LABELS.get(orbit_family(op_orb), orbit_family(op_orb)),
                "alt_names": clean_str(row[24]),
                "vehicle_name": vname,
                "vehicle_slug": rocket_slug_by_name.get(vname) if vname else None,
                "site_code": skey,
                "site_name": site_meta.get(skey or "", {}).get("name") or skey,
                "site_slug": site_slug_by_code.get(skey) if skey else None,
                "mission": clean_str(row[27]),
                "is_landmark": bool(row[28]),
        }
        if gp_rec is not None:
            obj_entry["gp"] = gp_rec
        objects.append(obj_entry)

    # ------------------------------------------------------------------
    # 8. Global homepage aggregates & timelines
    # ------------------------------------------------------------------
    log("aggregating homepage summary ...")
    launch_totals = con.execute("""
        SELECT
            count(*) AS total_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')) AS orbital_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND substr(_launch_code, 2) = 'S') AS orbital_successes,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'D') AS deep_space_launches,
            count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'X') AS extraterrestrial_launches,
            sum(CASE WHEN substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND orb_pay IS NOT NULL AND orb_pay > 0 THEN orb_pay ELSE 0 END) AS total_orb_pay_t,
            min(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS first_orbital,
            max(launch_date) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X'))::VARCHAR AS latest_orbital
        FROM launch
    """).fetchone()

    total_vehicles = con.execute("SELECT count(DISTINCT name) FROM lv_info").fetchone()[0]
    total_engines = con.execute("SELECT count(*) FROM engine").fetchone()[0]
    total_orgs = con.execute("SELECT count(*) FROM organizations").fetchone()[0]
    total_sites = con.execute("SELECT count(*) FROM sites").fetchone()[0]

    top_orgs_by_year: dict[int, list[dict]] = defaultdict(list)
    for yr, ocode, cnt in con.execute("""
        WITH counts AS (
            SELECT
                extract(year FROM launch_date)::INT AS yr,
                org_code,
                count(*) AS n,
                row_number() OVER (
                    PARTITION BY extract(year FROM launch_date)::INT
                    ORDER BY count(*) DESC, org_code ASC
                ) AS rn
            FROM launch
            WHERE launch_date IS NOT NULL
              AND extract(year FROM launch_date) >= 1957
              AND substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
              AND org_code IS NOT NULL AND org_code NOT IN ('', '-')
            GROUP BY 1, 2
        )
        SELECT yr, org_code, n FROM counts WHERE rn <= 3 ORDER BY yr, rn
    """).fetchall():
        oname = org_meta.get(ocode or "", {}).get("short_name") or clean_str(ocode) or ocode
        top_orgs_by_year[int(yr)].append({"name": oname, "count": int(cnt)})

    top_vehicles_by_year: dict[int, list[dict]] = defaultdict(list)
    for yr, vname, cnt in con.execute("""
        WITH counts AS (
            SELECT
                extract(year FROM launch_date)::INT AS yr,
                vehicle_name,
                count(*) AS n,
                row_number() OVER (
                    PARTITION BY extract(year FROM launch_date)::INT
                    ORDER BY count(*) DESC, vehicle_name ASC
                ) AS rn
            FROM launch
            WHERE launch_date IS NOT NULL
              AND extract(year FROM launch_date) >= 1957
              AND substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
              AND vehicle_name IS NOT NULL AND vehicle_name NOT IN ('', '-')
            GROUP BY 1, 2
        )
        SELECT yr, vehicle_name, n FROM counts WHERE rn <= 3 ORDER BY yr, rn
    """).fetchall():
        top_vehicles_by_year[int(yr)].append(
            {
                "name": clean_str(vname) or vname,
                "slug": rocket_slug_by_name.get(vname),
                "count": int(cnt),
            }
        )

    launches_by_year = [
        {
            "year": int(yr),
            "orbital": int(orb),
            "successes": int(suc),
            "deep_space": int(ds),
            "payload_t": clean_num(pay, 1) or 0.0,
            "top_orgs": top_orgs_by_year.get(int(yr), []),
            "top_vehicles": top_vehicles_by_year.get(int(yr), []),
        }
        for yr, orb, suc, ds, pay in con.execute("""
            SELECT
                extract(year FROM launch_date)::INT AS yr,
                count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X')) AS orb,
                count(*) FILTER (WHERE substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND substr(_launch_code, 2) = 'S') AS suc,
                count(*) FILTER (WHERE substr(_launch_code, 1, 1) = 'D') AS ds,
                sum(CASE WHEN substr(_launch_code, 1, 1) IN ('O', 'D', 'X') AND orb_pay IS NOT NULL AND orb_pay > 0 THEN orb_pay ELSE 0 END) AS pay
            FROM launch
            WHERE launch_date IS NOT NULL
              AND extract(year FROM launch_date) >= 1957
              AND substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
            GROUP BY 1
            ORDER BY 1
        """).fetchall()
    ]

    # Latest 30 orbital/deep-space/extraterrestrial launches for live timeline freshness
    recent_launches = [
        {
            "launch_tag": row[0],
            "date": row[1],
            "mission": clean_str(row[2]) or clean_str(row[3]) or row[0],
            "flight": clean_str(row[3]),
            "vehicle_name": clean_str(row[4]),
            "vehicle_slug": rocket_slug_by_name.get(row[4]) if row[4] else None,
            "org_code": clean_str(row[5]),
            "org_name": (org_meta.get(row[5] or "", {}).get("short_name") or clean_str(row[5])),
            "site_code": clean_str(row[6]),
            "site_name": (site_meta.get(row[6] or "", {}).get("name") or clean_str(row[6])),
            "dest": clean_str(row[7]),
            "success": row[8] == "S",
            "is_deep_space": row[9] == "D",
        }
        for row in con.execute("""
            SELECT
                id,
                launch_date::VARCHAR,
                mission,
                flight,
                vehicle_name,
                org_code,
                site_key,
                dest,
                substr(_launch_code, 2, 1) AS outcome,
                substr(_launch_code, 1, 1) AS lclass
            FROM launch
            WHERE launch_date IS NOT NULL
              AND substr(_launch_code, 1, 1) IN ('O', 'D', 'X')
            ORDER BY launch_date DESC, _launch_jd DESC NULLS LAST, id DESC
            LIMIT 30
        """).fetchall()
    ]

    propellant_breakdown = [
        {"group": row[0], "engines": int(row[1]), "max_thrust_kn": clean_num(row[2], 1)}
        for row in con.execute("""
            SELECT coalesce(nullif("group", '-'), 'Unspecified') AS grp,
                   count(*) AS n,
                   max(thrust) AS max_t
            FROM engine
            GROUP BY 1
            ORDER BY 2 DESC
            LIMIT 12
        """).fetchall()
    ]

    # Extraterrestrial launches (Apollo, Luna, Chang'e)
    extraterrestrial_flights = [
        {
            "launch_tag": row[0],
            "date": row[1],
            "vehicle": row[2],
            "vehicle_slug": rocket_slug_by_name.get(row[2]),
            "site_code": row[3],
            "site_name": site_meta.get(row[3] or "", {}).get("name") or row[3],
            "site_slug": site_slug_by_code.get(row[3]),
            "mission": clean_str(row[4]) or clean_str(row[5]) or row[0],
            "flight": clean_str(row[5]),
        }
        for row in con.execute("""
            SELECT id, launch_date::VARCHAR, vehicle_name, site_key, mission, flight
            FROM launch
            WHERE substr(_launch_code, 1, 1) = 'X'
            ORDER BY launch_date ASC
        """).fetchall()
    ]

    object_stats = {
        "total_objects": int(obj_summary_row[0]),
        "total_payloads": int(obj_summary_row[1]),
        "total_rocket_bodies": int(obj_summary_row[2]),
        "total_components": int(obj_summary_row[3]),
        "total_debris": int(obj_summary_row[4]),
        "objects_in_orbit": int(obj_summary_row[5]),
        "active_payloads": int(obj_summary_row[6]),
        "deep_space_objects": int(obj_summary_row[7]),
        "reentered_objects": int(obj_summary_row[8]),
        "landed_objects": int(obj_summary_row[9]),
        "orbit_breakdown": orbit_breakdown,
        "top_buses": top_buses,
        "extraterrestrial_flights": extraterrestrial_flights,
    }

    # Site coordinates for homepage globe / orbital map
    site_coordinates = [
        {
            "code": s["code"],
            "slug": s["slug"],
            "name": s["name"],
            "short_name": s["short_name"],
            "state": s["state"],
            "state_code": s["state_code"],
            "coordinates": [s["longitude"], s["latitude"]],
            "orbital_launches": s["orbital_launches"],
            "success_rate": s["success_rate"],
            "first_launch": s["first_launch"],
            "latest_launch": s["latest_launch"],
            "top_rockets": s["rockets"][:3],
        }
        for s in sites
        if not s["is_extraterrestrial"]
        and s["longitude"] is not None
        and s["latitude"] is not None
        and abs(s["longitude"]) <= 180
        and abs(s["latitude"]) <= 90
    ]

    featured_jcat_order = [
        "S00002",  # Sputnik 1
        "S10321",  # Voyager 1
        "S20580",  # Hubble Space Telescope
        "S25544",  # ISS (Zarya)
        "S25008",  # Cassini
        "S28928",  # New Horizons
        "S48274",  # Tiangong (Tianhe)
        "S50463",  # JWST
    ]
    objects_by_jcat = {o["jcat"]: o for o in objects}
    featured_objects_list = [objects_by_jcat[j] for j in featured_jcat_order if j in objects_by_jcat]
    for o in objects:
        if len(featured_objects_list) >= 8:
            break
        if o["jcat"] not in {x["jcat"] for x in featured_objects_list}:
            featured_objects_list.append(o)

    log("aggregating planets, landers, deep space & JPL small bodies ...")
    planets, small_bodies_summary = collect_planets_and_small_bodies(
        con, slugify, org_meta, org_slug_by_code, object_stats
    )

    log("aggregating books, films, TV & rocket media references ...")
    books, book_stats = collect_literary_references(con, slugify, planets, rockets=rockets)

    def _media_feat_score(b: dict) -> tuple:
        return (
            b.get("sitelinks") or 0,
            1 if (b.get("rockets") or []) else 0,
            b.get("total_body_mentions") or 0,
            b.get("featured_body_count") or 0,
        )

    def _project_featured_media(b: dict) -> dict:
        rks = b.get("rockets") or []
        return {
            "slug": b["slug"],
            "title": b["title"],
            "creator": b.get("creator") or b.get("author") or "Unknown",
            "media_type": b.get("media_type") or "book",
            "pub_year": b.get("pub_year"),
            "primary_body_name": b.get("primary_body_name"),
            "primary_body_slug": b.get("primary_body_slug"),
            "referenced_body_count": b.get("referenced_body_count") or len(b.get("bodies") or []),
            "referenced_rocket_count": b.get("referenced_rocket_count") or len(rks),
            "primary_rocket_name": rks[0]["name"] if rks else None,
            "total_body_mentions": b.get("total_body_mentions"),
        }

    top_films = sorted([b for b in books if b.get("media_type") == "film"], key=_media_feat_score, reverse=True)
    top_books = sorted([b for b in books if (b.get("media_type") or "book") == "book"], key=_media_feat_score, reverse=True)
    top_tv = sorted([b for b in books if b.get("media_type") == "tv"], key=_media_feat_score, reverse=True)
    featured_media: list[dict] = []
    seen_media_slugs: set[str] = set()
    for idx in range(3):
        for bucket in (top_films, top_books, top_tv):
            if idx < len(bucket) and bucket[idx]["slug"] not in seen_media_slugs and len(featured_media) < 8:
                seen_media_slugs.add(bucket[idx]["slug"])
                featured_media.append(_project_featured_media(bucket[idx]))
    for b in books:
        if len(featured_media) >= 8:
            break
        if b["slug"] not in seen_media_slugs:
            seen_media_slugs.add(b["slug"])
            featured_media.append(_project_featured_media(b))

    featured_planets = [
        {
            "slug": p["slug"],
            "name": p["name"],
            "category": p["category"],
            "radius_km": p["radius_km"],
            "semi_major_axis_au": p["semi_major_axis_au"],
            "moon_count": p["moon_count"],
            "lander_count": p["lander_count"],
            "orb_period_days": p["orb_period_days"],
        }
        for p in planets
        if p["world_type"] == "P"
    ]

    homepage = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": started,
        "data_updated_through": latest_data_update,
        "source": {
            "name": "GCAT + NASA/JPL Small-Body Database",
            "author": "Jonathan C. McDowell & NASA/JPL SSD",
            "url": "https://planet4589.org/space/gcat",
        },
        "stats": {
            "total_launches": int(launch_totals[0]),
            "orbital_launches": int(launch_totals[1]),
            "orbital_successes": int(launch_totals[2]),
            "orbital_success_rate": round((launch_totals[2] / launch_totals[1]) * 100, 1) if launch_totals[1] else 0.0,
            "deep_space_launches": int(launch_totals[3]),
            "extraterrestrial_launches": int(launch_totals[4]),
            "total_orb_pay_t": clean_num(launch_totals[5], 1) or 0.0,
            "first_orbital_launch": launch_totals[6],
            "latest_orbital_launch": launch_totals[7],
            "total_vehicles": int(total_vehicles),
            "orbital_vehicles": len(rockets),
            "total_engines": int(total_engines),
            "catalogued_engines": len(engines),
            "total_organizations": int(total_orgs),
            "catalogued_organizations": len(organizations),
            "total_sites": int(total_sites),
            "orbital_sites": len(sites),
            "total_objects": object_stats["total_objects"],
            "total_payloads": object_stats["total_payloads"],
            "objects_in_orbit": object_stats["objects_in_orbit"],
            "active_payloads": object_stats["active_payloads"],
            "deep_space_objects": object_stats["deep_space_objects"],
            "total_worlds": len(planets),
            "planet_count": len(featured_planets),
            "moon_count": sum(1 for p in planets if p["category"] == "Moon"),
            "total_landers": small_bodies_summary["total_landers"],
            "total_deep_space_craft": small_bodies_summary["total_deep_space_craft"],
            "total_small_bodies": small_bodies_summary["total"],
            "numbered_asteroids": small_bodies_summary["numbered_asteroids"],
            "unnumbered_asteroids": small_bodies_summary["unnumbered_asteroids"],
            "total_comets": small_bodies_summary["comets"],
            "neo_count": small_bodies_summary["neos"],
            "pha_count": small_bodies_summary["phas"],
            "literary_books": book_stats["total_books"],
            "literary_references": book_stats["total_references"],
            "total_media": book_stats["total_media"],
            "total_films": book_stats["total_films"],
            "total_tv": book_stats["total_tv"],
            "media_rocket_references": book_stats["total_rocket_references"],
        },
        "launches_by_year": launches_by_year,
        "recent_launches": recent_launches,
        "orbit_breakdown": orbit_breakdown,
        "propellant_breakdown": propellant_breakdown,
        "small_body_classes": small_bodies_summary["orbit_classes"][:12],
        "media_top_bodies": book_stats["top_bodies"][:10],
        "media_top_rockets": book_stats["top_rockets"][:8],
        "site_coordinates": site_coordinates,
        "featured": {
            "planets": featured_planets,
            "rockets": [
                {
                    "slug": r["slug"],
                    "name": r["name"],
                    "family": r["family"],
                    "state": r["state"],
                    "orbital_launches": r["orbital_launches"],
                    "success_rate": r["success_rate"],
                    "leo_capacity_kg": r["leo_capacity_kg"],
                    "first_launch": r["first_launch"],
                    "latest_launch": r["latest_launch"],
                }
                for r in rockets[:8]
            ],
            "engines": [
                {
                    "slug": e["slug"],
                    "name": e["name"],
                    "group": e["group"],
                    "thrust_kn": e["thrust_kn"],
                    "isp_s": e["isp_s"],
                    "orbital_flights": e["orbital_flights"],
                    "manufacturer_name": e["manufacturer_name"],
                }
                for e in engines[:8]
            ],
            "organizations": [
                {
                    "slug": o["slug"],
                    "code": o["code"],
                    "name": o["name"],
                    "short_name": o["short_name"],
                    "state": o["state"],
                    "color": o["color"],
                    "orbital_launches": o["orbital_launches"],
                    "payloads_owned": o["payloads_owned"],
                    "active_payloads": o["active_payloads"],
                }
                for o in organizations[:8]
            ],
            "sites": [
                {
                    "slug": s["slug"],
                    "code": s["code"],
                    "name": s["name"],
                    "state": s["state"],
                    "orbital_launches": s["orbital_launches"],
                    "success_rate": s["success_rate"],
                    "latitude": s["latitude"],
                    "longitude": s["longitude"],
                }
                for s in sites[:8]
            ],
            "objects": [
                {
                    "slug": obj["slug"],
                    "jcat": obj["jcat"],
                    "name": obj["name"],
                    "launch_date": obj["launch_date"],
                    "orbit_regime": obj["orbit_regime"],
                    "status_label": obj["status_label"],
                    "mass_kg": obj["mass_kg"],
                    "owner_name": obj["owner_name"],
                }
                for obj in featured_objects_list[:8]
            ],
            "media": featured_media,
        },
        "datasets": datasets,
    }

    catalogues = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": started,
        "data_updated_through": latest_data_update,
        "rockets": rockets,
        "engines": engines,
        "organizations": organizations,
        "sites": sites,
        "objects": objects,
        "object_stats": object_stats,
        "planets": planets,
        "small_bodies": small_bodies_summary,
        "books": books,
        "book_stats": book_stats,
    }
    return homepage, catalogues


def build_catalogue_index(catalogues: dict, revision: str) -> dict:
    """Compact index projections for client-side search/filter without heavy detail arrays."""
    return {
        "schema_version": SCHEMA_VERSION,
        "revision": revision,
        "generated_at": catalogues["generated_at"],
        "data_updated_through": catalogues["data_updated_through"],
        "counts": {
            "rockets": len(catalogues["rockets"]),
            "engines": len(catalogues["engines"]),
            "organizations": len(catalogues["organizations"]),
            "sites": len(catalogues["sites"]),
            "objects": len(catalogues["objects"]),
            "planets": len(catalogues["planets"]),
            "small_bodies": catalogues["small_bodies"]["total"],
            "books": len(catalogues["books"]),
        },
        "rockets": [
            {
                "rank": r["rank"],
                "slug": r["slug"],
                "name": r["name"],
                "family": r["family"],
                "state": r["state"],
                "state_code": r["state_code"],
                "vehicle_class": r["vehicle_class"],
                "orbital_launches": r["orbital_launches"],
                "success_rate": r["success_rate"],
                "leo_capacity_kg": r["leo_capacity_kg"],
                "first_launch": r["first_launch"],
                "latest_launch": r["latest_launch"],
                "variant_count": r["variant_count"],
                "media_count": r.get("media_count", 0),
            }
            for r in catalogues["rockets"]
        ],
        "engines": [
            {
                "rank": e["rank"],
                "slug": e["slug"],
                "name": e["name"],
                "family": e["family"],
                "group": e["group"],
                "oxidizer": e["oxidizer"],
                "fuel": e["fuel"],
                "state": e["state"],
                "manufacturer_name": e["manufacturer_name"],
                "thrust_kn": e["thrust_kn"],
                "isp_s": e["isp_s"],
                "orbital_flights": e["orbital_flights"],
                "first_flight": e["first_flight"],
                "stage_roles": e["stage_roles"],
            }
            for e in catalogues["engines"]
        ],
        "organizations": [
            {
                "rank": o["rank"],
                "slug": o["slug"],
                "code": o["code"],
                "name": o["name"],
                "short_name": o["short_name"],
                "state": o["state"],
                "state_code": o["state_code"],
                "org_class_label": o["org_class_label"],
                "color": o["color"],
                "orbital_launches": o["orbital_launches"],
                "success_rate": o["success_rate"],
                "payloads_owned": o["payloads_owned"],
                "active_payloads": o["active_payloads"],
            }
            for o in catalogues["organizations"]
        ],
        "sites": [
            {
                "rank": s["rank"],
                "slug": s["slug"],
                "code": s["code"],
                "name": s["name"],
                "short_name": s["short_name"],
                "state": s["state"],
                "state_code": s["state_code"],
                "is_extraterrestrial": s["is_extraterrestrial"],
                "latitude": s["latitude"],
                "longitude": s["longitude"],
                "orbital_launches": s["orbital_launches"],
                "success_rate": s["success_rate"],
                "first_launch": s["first_launch"],
                "latest_launch": s["latest_launch"],
            }
            for s in catalogues["sites"]
        ],
        "objects": [
            {
                "rank": o["rank"],
                "slug": o["slug"],
                "jcat": o["jcat"],
                "name": o["name"],
                "launch_date": o["launch_date"],
                "status": o["status"],
                "status_label": o["status_label"],
                "orbit_regime": o["orbit_regime"],
                "orbit_regime_label": o["orbit_regime_label"],
                "state": o["state"],
                "owner_name": o["owner_name"],
                "mass_kg": o["mass_kg"],
                "perigee_km": o["perigee_km"],
                "apogee_km": o["apogee_km"],
                "is_landmark": o["is_landmark"],
            }
            for o in catalogues["objects"]
        ],
        "object_stats": catalogues["object_stats"],
        "planets": [
            {
                "rank": p["rank"],
                "slug": p["slug"],
                "id_name": p["id_name"],
                "name": p["name"],
                "world_type": p["world_type"],
                "category": p["category"],
                "primary_body": p["primary_body"],
                "primary_slug": p["primary_slug"],
                "radius_km": p["radius_km"],
                "mass_kg": p["mass_kg"],
                "semi_major_axis_au": p["semi_major_axis_au"],
                "semi_major_axis_km": p["semi_major_axis_km"],
                "eccentricity": p["eccentricity"],
                "inclination_deg": p["inclination_deg"],
                "orb_period_days": p["orb_period_days"],
                "rot_period_days": p["rot_period_days"],
                "jpl_spk_id": p["jpl_spk_id"],
                "has_3d_model": p["has_3d_model"],
                "in_gcat": p["in_gcat"],
                "in_sbdb": p["in_sbdb"],
                "in_damit": p["in_damit"],
                "moon_count": p["moon_count"],
                "lander_count": p["lander_count"],
                "deep_space_count": p["deep_space_count"],
                "book_count": p.get("book_count", 0),
                "media_count": p.get("media_count", 0),
            }
            for p in catalogues["planets"]
        ],
        "small_bodies": catalogues["small_bodies"],
        "books": catalogues["books"],
        "book_stats": catalogues["book_stats"],
    }


SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def validate(homepage: dict, catalogues: dict) -> None:
    problems: list[str] = []

    def check(ok: bool, msg: str) -> None:
        if not ok:
            problems.append(msg)

    s = homepage.get("stats") or {}
    check(homepage.get("schema_version") == SCHEMA_VERSION, "bad homepage schema_version")
    check(s.get("orbital_launches", 0) >= 5000, f"too few orbital launches: {s.get('orbital_launches')}")
    check(s.get("total_objects", 0) >= 50000, f"too few space objects: {s.get('total_objects')}")
    check(len(homepage.get("launches_by_year") or []) >= 60, "incomplete yearly timeline")
    check(len(homepage.get("datasets") or []) == len(PARQUET_FILES), "missing dataset entries")

    for section, minimum in (
        ("rockets", 300),
        ("engines", 300),
        ("organizations", 150),
        ("sites", 50),
        ("objects", 200),
        ("planets", 80),
        ("books", 200),
    ):
        rows = catalogues.get(section) or []
        check(len(rows) >= minimum, f"{section}: only {len(rows)} rows (expected >= {minimum})")
        slugs = [r.get("slug") for r in rows]
        check(len(slugs) == len(set(slugs)), f"{section}: duplicate slugs")
        check(all(isinstance(sl, str) and SLUG_RE.fullmatch(sl) for sl in slugs), f"{section}: invalid slug")

    sb = catalogues.get("small_bodies") or {}
    check(sb.get("total", 0) >= 1_000_000, f"small_bodies total too low: {sb.get('total')}")
    check(len(sb.get("notable") or []) >= 100, "too few notable small bodies")

    if problems:
        raise PublishError("validation failed: " + "; ".join(problems))


def content_without_timestamps(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k != "generated_at"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="build and validate without uploading to GCS")
    parser.add_argument("--output-dir", type=Path, help="write validated JSON artifacts locally")
    args = parser.parse_args(argv)

    load_dotenv_fallback()
    started = now_iso()
    client = HmacClient.from_env()
    if client is None and not args.dry_run:
        raise PublishError("GOOGLE_HMAC_KEY / GOOGLE_HMAC_SECRET are not set")

    sources = snapshot_sources(client)
    log("pinned sources: " + ", ".join(f"{k}@{v[0]}" for k, v in sources.items()))

    homepage, catalogues = collect_all(sources, started)
    validate(homepage, catalogues)

    section_blobs = {
        section: dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "generated_at": catalogues["generated_at"],
                "data_updated_through": catalogues["data_updated_through"],
                section: catalogues[section],
                **({"object_stats": catalogues["object_stats"]} if section == "objects" else {}),
            }
        )
        for section in ("rockets", "engines", "organizations", "sites", "objects", "planets", "small_bodies")
    }
    revision_hasher = hashlib.sha256()
    for section in sorted(section_blobs):
        revision_hasher.update(section.encode("utf-8"))
        revision_hasher.update(section_blobs[section])
    revision = revision_hasher.hexdigest()

    catalogue_index = build_catalogue_index(catalogues, revision)
    homepage["catalogues_revision"] = revision
    homepage_bytes = dumps(homepage)
    index_bytes = dumps(catalogue_index)

    log(
        f"validated: {homepage['stats']['orbital_launches']:,} orbital launches, "
        f"{len(catalogues['rockets'])} rockets, {len(catalogues['engines'])} engines, "
        f"{len(catalogues['organizations'])} orgs, {len(catalogues['sites'])} sites, "
        f"{len(catalogues['objects'])} curated objects (of {homepage['stats']['total_objects']:,} total) | "
        f"homepage {len(homepage_bytes):,} B, index {len(index_bytes):,} B"
    )

    if args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)
        (args.output_dir / "homepage.json").write_bytes(homepage_bytes)
        (args.output_dir / "catalogues_index.json").write_bytes(index_bytes)
        for section, blob in section_blobs.items():
            (args.output_dir / f"{section}.json").write_bytes(blob)
        log(f"wrote local outputs to {args.output_dir}")

    homepage_url = f"{PUBLIC_HOST}/{BUCKET}/{HOMEPAGE_OBJECT}"
    index_url = f"{PUBLIC_HOST}/{BUCKET}/{CATALOGUES_INDEX_OBJECT}"

    if args.dry_run:
        log("dry run: skipping GCS upload")
        return 0

    assert client is not None
    live_homepage, live_hp_gen = read_live(client, HOMEPAGE_OBJECT)
    live_index, live_idx_gen = read_live(client, CATALOGUES_INDEX_OBJECT)

    # 1) Upload immutable release blobs first
    release_prefix = f"{CATALOGUES_ROOT}/releases/{revision}"
    existing = client.list_objects(BUCKET, f"{release_prefix}/")
    for section, blob in section_blobs.items():
        obj_name = f"{release_prefix}/{section}.json"
        if obj_name not in existing:
            client.put(BUCKET, obj_name, blob, if_generation_match=0, cache_control=IMMUTABLE_CACHE_CONTROL)
            log(f"uploaded gs://{BUCKET}/{obj_name} ({len(blob):,} B)")

    # 2) Atomically update catalogues/index.json
    if live_index is not None and content_without_timestamps(live_index) == content_without_timestamps(catalogue_index):
        log(f"catalogues index unchanged since {live_index.get('generated_at')}; skipping pointer update")
    else:
        gen = client.put(BUCKET, CATALOGUES_INDEX_OBJECT, index_bytes, if_generation_match=live_idx_gen)
        log(f"published gs://{BUCKET}/{CATALOGUES_INDEX_OBJECT} generation {gen}")

    # 3) Atomically update homepage.json
    if live_homepage is not None and content_without_timestamps(live_homepage) == content_without_timestamps(homepage):
        log(f"homepage unchanged since {live_homepage.get('generated_at')}; skipping pointer update")
    else:
        gen = client.put(BUCKET, HOMEPAGE_OBJECT, homepage_bytes, if_generation_match=live_hp_gen)
        log(f"published gs://{BUCKET}/{HOMEPAGE_OBJECT} generation {gen}")

    print(f"::trilogy-output name=homepage_feed kind=link value={homepage_url}", flush=True)
    print(f"::trilogy-output name=catalogues_index kind=link value={index_url}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PublishError as exc:
        print(f"[space-website] not published: {exc}", file=sys.stderr)
        raise SystemExit(1)
