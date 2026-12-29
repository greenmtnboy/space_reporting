"""PyArrow table builders for the Wikidata Media (Books, Films, TV) & Rocket associations.

Reads the deterministic snapshot `wikidata_media_cache.json` produced by
`fetch_wikidata_media.py` so `trilogy refresh` and CI validation are fast,
offline-reproducible, and never hammer Wikidata/Wikimedia APIs.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa

CACHE_PATH = Path(__file__).resolve().parent / "wikidata_media_cache.json"


def load_wikidata_media_cache(cache_path: Path = CACHE_PATH) -> dict[str, Any]:
    if not cache_path.is_file():
        raise FileNotFoundError(
            f"Missing {cache_path}. Run `python data/raw/fetch_wikidata_media.py` to build it."
        )
    return json.loads(cache_path.read_text(encoding="utf-8"))


def get_cache_timestamp(cache_path: Path = CACHE_PATH) -> datetime:
    payload = load_wikidata_media_cache(cache_path)
    raw = payload.get("generated_at")
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return datetime(2026, 12, 29, 0, 0, 0, tzinfo=timezone.utc)


def build_wikidata_media_tables(
    cache_path: Path = CACHE_PATH,
) -> tuple[pa.Table, pa.Table, pa.Table]:
    """Return `(works_table, body_refs_table, rocket_refs_table)`."""
    payload = load_wikidata_media_cache(cache_path)
    works = payload.get("works") or []

    work_rows: list[dict[str, Any]] = []
    body_rows: list[dict[str, Any]] = []
    rocket_rows: list[dict[str, Any]] = []
    seen_qids: set[str] = set()

    for w in works:
        qid = str(w["wikidata_qid"]).strip()
        if not qid or qid in seen_qids:
            continue
        seen_qids.add(qid)

        bodies = w.get("bodies") or []
        rockets = w.get("rockets") or []

        seen_bodies: set[str] = set()
        for b in bodies:
            bid = str(b["body_id"]).strip()
            if not bid or bid in seen_bodies:
                continue
            seen_bodies.add(bid)
            body_rows.append(
                {
                    "wikidata_qid": qid,
                    "body_id": bid,
                    "body_name": str(b["body_name"]).strip(),
                    "body_category": str(b["body_category"]).strip(),
                    "relationship": str(b.get("relationship") or "featured"),
                    "in_title": bool(b.get("in_title", False)),
                    "link_basis": str(b.get("link_basis") or "wikidata"),
                    "source": "Wikidata",
                }
            )

        seen_rockets: set[str] = set()
        for r in rockets:
            rname = str(r["rocket_name"]).strip()
            if not rname or rname in seen_rockets:
                continue
            seen_rockets.add(rname)
            rocket_rows.append(
                {
                    "wikidata_qid": qid,
                    "rocket_name": rname,
                    "relationship": str(r.get("relationship") or "featured"),
                    "depiction_note": (r.get("depiction_note") or "").strip() or None,
                    "link_basis": str(r.get("link_basis") or "wikidata"),
                    "source": "Wikidata",
                }
            )

        work_rows.append(
            {
                "wikidata_qid": qid,
                "media_type": str(w["media_type"]).strip(),
                "title": str(w["title"]).strip(),
                "creator": str(w.get("creator") or "Unknown").strip(),
                "pub_year": int(w["pub_year"]) if w.get("pub_year") is not None else None,
                "description": (w.get("description") or "").strip() or None,
                "wikidata_url": str(w.get("wikidata_url") or f"https://www.wikidata.org/wiki/{qid}"),
                "wikipedia_url": (w.get("wikipedia_url") or "").strip() or None,
                "imdb_id": (w.get("imdb_id") or "").strip() or None,
                "open_library_id": (w.get("open_library_id") or "").strip() or None,
                "sitelinks": int(w.get("sitelinks") or 0),
                "referenced_body_count": len(seen_bodies),
                "referenced_rocket_count": len(seen_rockets),
                "source": "Wikidata",
            }
        )

    works_schema = pa.schema(
        [
            ("wikidata_qid", pa.string()),
            ("media_type", pa.string()),
            ("title", pa.string()),
            ("creator", pa.string()),
            ("pub_year", pa.int64()),
            ("description", pa.string()),
            ("wikidata_url", pa.string()),
            ("wikipedia_url", pa.string()),
            ("imdb_id", pa.string()),
            ("open_library_id", pa.string()),
            ("sitelinks", pa.int64()),
            ("referenced_body_count", pa.int64()),
            ("referenced_rocket_count", pa.int64()),
            ("source", pa.string()),
        ]
    )
    body_schema = pa.schema(
        [
            ("wikidata_qid", pa.string()),
            ("body_id", pa.string()),
            ("body_name", pa.string()),
            ("body_category", pa.string()),
            ("relationship", pa.string()),
            ("in_title", pa.bool_()),
            ("link_basis", pa.string()),
            ("source", pa.string()),
        ]
    )
    rocket_schema = pa.schema(
        [
            ("wikidata_qid", pa.string()),
            ("rocket_name", pa.string()),
            ("relationship", pa.string()),
            ("depiction_note", pa.string()),
            ("link_basis", pa.string()),
            ("source", pa.string()),
        ]
    )

    def _to_table(records: list[dict[str, Any]], schema: pa.Schema) -> pa.Table:
        cols = {
            field.name: pa.array([rec.get(field.name) for rec in records], type=field.type)
            for field in schema
        }
        return pa.table(cols, schema=schema)

    return (
        _to_table(work_rows, works_schema),
        _to_table(body_rows, body_schema),
        _to_table(rocket_rows, rocket_schema),
    )
