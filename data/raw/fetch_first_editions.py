#!/usr/bin/env python3
"""Fetch & verify original first-publication years for matched HathiTrust SF books.

Queries the Open Library Search API (CC0) with strict title + author validation,
prefers canonical works with the highest `edition_count`, enforces chronological
sanity bounds against the HathiTrust scanned edition year, and writes the
deterministic lookup table to `data/raw/literary_first_editions.json`.

Re-run whenever the HathiTrust SF workset or target matching rules change.
"""

from __future__ import annotations

import concurrent.futures
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import literary_core as lc  # noqa: E402

OL_HEADERS = {
    "User-Agent": "compendium.space/1.0 (open solar system atlas; https://compendium.space)"
}
OUT_PATH = SCRIPT_DIR / "literary_first_editions.json"

# Audited bibliographic overrides correcting known Open Library catalog typos
# (e.g. "Revolt in 2100" listed as 1777, Bradbury's birth year 1920 listed for
# "Long After Midnight") and resolving original first-edition years for landmark
# classics whose Open Library record reflects a later English translation or missed search.
VERIFIED_BIBLIOGRAPHIC_OVERRIDES: dict[str, dict[str, Any]] = {
    "osu.32435059734038": {
        "first_pub_year": 1953,
        "edition_year": 1953,
        "source": "Verified Bibliographic Override",
        "note": "Robert A. Heinlein, Revolt in 2100 (first book ed. 1953; OL had typo 1777)",
    },
    "mdp.39015003449090": {
        "first_pub_year": 1976,
        "edition_year": 1976,
        "source": "Verified Bibliographic Override",
        "note": "Ray Bradbury, Long After Midnight (1976; OL had author birth year 1920)",
    },
    "mdp.39015010481029": {
        "first_pub_year": 1957,
        "edition_year": 1957,
        "source": "Verified Bibliographic Override",
        "note": "Arthur C. Clarke, Tales from the White Hart (1957; OL had typo 1940)",
    },
    "mdp.39015007043006": {
        "first_pub_year": 1948,
        "edition_year": 1948,
        "source": "Verified Bibliographic Override",
        "note": "Robert A. Heinlein, Beyond This Horizon (first book ed. 1948; serialized 1942; OL had typo 1940)",
    },
    "mdp.39015012296821": {
        "first_pub_year": 1964,
        "edition_year": 1976,
        "source": "Verified Bibliographic Override",
        "note": "Ray Bradbury, The Machineries of Joy (1964; OL had 1949)",
    },
    "mdp.39015000622822": {
        "first_pub_year": 1970,
        "edition_year": 1978,
        "source": "Verified Bibliographic Override",
        "note": "Robert A. Heinlein, I Will Fear No Evil (1970; OL had typo 1960)",
    },
    "uc1.b3186573": {
        "first_pub_year": 1865,
        "edition_year": 1962,
        "source": "Verified Bibliographic Override",
        "note": "Jules Verne, De la Terre a la Lune / From the Earth to the Moon (original French 1865; OL had 1867 English)",
    },
    "coo.31924006462125": {
        "first_pub_year": 1877,
        "edition_year": 1976,
        "source": "Verified Bibliographic Override",
        "note": "Jules Verne, Hector Servadac / Off on a Comet! (original French 1877; OL had 1878 English)",
    },
    "uc1.b3539945": {
        "first_pub_year": 1889,
        "edition_year": 1966,
        "source": "Verified Bibliographic Override",
        "note": "Jules Verne, Sans dessus dessous / The Purchase of the North Pole (original French 1889; OL had 1890 English)",
    },
    "uc1.31175033855811": {
        "first_pub_year": 1898,
        "edition_year": 1898,
        "source": "Verified Bibliographic Override",
        "note": "H. G. Wells, The War of the Worlds (first book ed. 1898)",
    },
    "dul1.ark:/13960/t5gb2ss8d": {
        "first_pub_year": 1901,
        "edition_year": 1901,
        "source": "Verified Bibliographic Override",
        "note": "H. G. Wells, The First Men in the Moon (first book ed. 1901; serialized 1900-1901)",
    },
    "pst.000027212882": {
        "first_pub_year": 1962,
        "edition_year": 1962,
        "source": "Verified Bibliographic Override",
        "note": "Madeleine L'Engle, A Wrinkle in Time (1962)",
    },
    "mdp.39015041058465": {
        "first_pub_year": 1997,
        "edition_year": 1997,
        "source": "Verified Bibliographic Override",
        "note": "Arthur C. Clarke, 3001: The Final Odyssey (1997)",
    },
    "uc1.32106018249018": {
        "first_pub_year": 1967,
        "edition_year": 2002,
        "source": "Verified Bibliographic Override",
        "note": "Philip K. Dick, The Zap Gun (1967; OL had 1974)",
    },
    "mdp.49015000675919": {
        "first_pub_year": 1965,
        "edition_year": 1980,
        "source": "Verified Bibliographic Override",
        "note": "Philip K. Dick, Dr. Bloodmoney (1965; OL had 1970)",
    },
    "mdp.39015001151276": {
        "first_pub_year": 1955,
        "edition_year": 1978,
        "source": "Verified Bibliographic Override",
        "note": "Philip K. Dick, A Handful of Darkness (1955; OL had 1966)",
    },
    "pst.000061659049": {
        "first_pub_year": 1948,
        "edition_year": 1970,
        "source": "Verified Bibliographic Override",
        "note": "A. E. van Vogt, The World of Null-A (first book ed. 1948; serialized 1945; OL had 1950)",
    },
}


def _strip_subtitle(title: str) -> str:
    t = title.strip()
    # Handle ", or, " (e.g. "Frankenstein, or, The modern Prometheus")
    m = re.split(r",\s+or,\s+|\s*[:;/]\s*", t, maxsplit=1, flags=re.IGNORECASE)
    if len(m) == 2 and len(re.sub(r"[^a-z0-9]+", "", m[0].lower())) >= 6:
        return m[0].strip().rstrip(".")
    return t.rstrip(".")


def _norm_title(title: str) -> str:
    t = _strip_subtitle(title)
    t = re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()
    t = re.sub(r"^(the|a|an)\s+", "", t)
    return t


def _author_last(author_sort: str, author_display: str) -> str:
    src = author_sort or author_display or ""
    if "," in src:
        last = src.split(",", 1)[0].strip()
    else:
        parts = src.strip().split()
        last = parts[-1] if parts else ""
    # Handle "de Camp" / "Le Guin" / "van Vogt": keep final surname token
    tokens = [re.sub(r"[^a-z]+", "", tok.lower()) for tok in last.split()]
    tokens = [tok for tok in tokens if tok]
    return tokens[-1] if tokens else ""


def _query_openlibrary(title: str, last: str, edition_year: int | None) -> dict[str, Any] | None:
    short_title = _strip_subtitle(title)
    target_norm = _norm_title(title)
    target_words = set(target_norm.split())
    if not target_words:
        return None

    queries = [
        {"title": short_title, "author": last} if last else {"title": short_title},
    ]
    if short_title.lower() != title.strip().rstrip(".").lower():
        queries.append({"title": title.strip().rstrip("."), "author": last} if last else {"title": title.strip()})

    best: tuple[tuple[int, int, float, int], dict[str, Any]] | None = None

    for q_params in queries:
        params = {
            **q_params,
            "fields": "key,title,author_name,first_publish_year,edition_count",
            "limit": 10,
        }
        url = f"https://openlibrary.org/search.json?{urllib.parse.urlencode(params)}"
        data = None
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, headers=OL_HEADERS)
                with urllib.request.urlopen(req, timeout=18) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except Exception:
                time.sleep(0.6 * (attempt + 1))
        if not data:
            continue

        for doc in data.get("docs") or []:
            fpy = doc.get("first_publish_year")
            if not isinstance(fpy, int):
                continue
            if fpy < 1700 or fpy > 2026:
                continue
            # Original publication cannot be after the scanned HathiTrust edition
            if edition_year is not None and fpy > edition_year:
                continue
            # Reject extreme OCR/catalog typos (> 185 years before scanned edition)
            if edition_year is not None and (edition_year - fpy) > 185:
                continue

            doc_authors = " ".join(doc.get("author_name") or []).lower()
            doc_author_norm = re.sub(r"[^a-z ]+", " ", doc_authors)
            if last and last not in doc_author_norm.split():
                # Also allow substring match for hyphenated/accented surnames (e.g., Capek / Čapek)
                if last not in doc_author_norm:
                    continue

            doc_title = str(doc.get("title") or "")
            doc_norm = _norm_title(doc_title)
            if not doc_norm:
                continue
            doc_words = set(doc_norm.split())
            exact = doc_norm == target_norm
            # Bidirectional word overlap prevents matching a 1-word title against a 6-word anthology
            recall = len(target_words & doc_words) / max(1, len(target_words))
            precision = len(target_words & doc_words) / max(1, len(doc_words))
            f1 = (2 * recall * precision / (recall + precision)) if (recall + precision) > 0 else 0.0
            if not exact and f1 < 0.72:
                continue

            ed_count = int(doc.get("edition_count") or 0)
            # Prefer exact title match, then canonical work (higher edition_count), then better F1
            score = (1 if exact else 0, min(ed_count, 500), round(f1, 3), -abs((edition_year or fpy) - fpy))
            rec = {
                "first_pub_year": fpy,
                "edition_year": edition_year,
                "source": "Open Library",
                "ol_work_key": doc.get("key"),
                "ol_title": doc_title,
                "edition_count": ed_count,
            }
            if best is None or score > best[0]:
                best = (score, rec)
        if best and best[0][0] == 1 and best[1]["edition_count"] >= 2:
            break

    return best[1] if best else None


def main() -> None:
    overrides_only = "--overrides-only" in sys.argv
    existing = lc.load_first_editions()
    if overrides_only and existing:
        merged = dict(existing)
        merged.update(VERIFIED_BIBLIOGRAPHIC_OVERRIDES)
        pruned = {k: merged[k] for k in sorted(merged.keys())}
        OUT_PATH.write_text(json.dumps(pruned, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Applied {len(VERIFIED_BIBLIOGRAPHIC_OVERRIDES)} verified overrides -> {len(pruned)} entries in {OUT_PATH}")
        return

    books_tbl, _ = lc.build_literary_tables(max_workers=16)
    books = [b for b in books_tbl.to_pylist() if b.get("htid")]
    print(f"Matched HathiTrust books to resolve: {len(books)} (existing entries: {len(existing)})")

    results: dict[str, dict[str, Any]] = dict(existing)
    to_fetch = [b for b in books if b["htid"] not in results and b["htid"] not in VERIFIED_BIBLIOGRAPHIC_OVERRIDES]
    print(f"Fetching Open Library first_publish_year for {len(to_fetch)} books...")

    def _worker(b: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        htid = b["htid"]
        last = _author_last(b.get("author_sort") or "", b.get("author") or "")
        rec = _query_openlibrary(b["title"], last, b.get("edition_year"))
        return htid, rec

    resolved = 0
    missed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(_worker, b) for b in to_fetch]
        for idx, fut in enumerate(concurrent.futures.as_completed(futs), 1):
            htid, rec = fut.result()
            if rec:
                results[htid] = rec
                resolved += 1
            else:
                missed += 1
            if idx % 50 == 0 or idx == len(to_fetch):
                print(f"  progress: {idx}/{len(to_fetch)} (resolved={resolved}, missed={missed})")

    # Layer verified bibliographic overrides last so known Open Library typos are always corrected
    results.update(VERIFIED_BIBLIOGRAPHIC_OVERRIDES)

    # Keep only entries for currently matched books (or preserve curated manual overrides)
    matched_htids = {b["htid"] for b in books}
    pruned = {
        k: results[k]
        for k in sorted(results.keys())
        if k in matched_htids or results[k].get("source") == "Verified Bibliographic Override"
    }

    OUT_PATH.write_text(json.dumps(pruned, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {len(pruned)} entries to {OUT_PATH}")


if __name__ == "__main__":
    main()
