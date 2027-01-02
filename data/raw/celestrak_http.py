"""The only code in this repo that talks to celestrak.org.

CelesTrak's usage policy (https://celestrak.org/usage-policy.php) asks clients
to stop on any error, not to retry, and it firewalls the ones that keep going.
So, unlike `ingest_core.request_with_retry`:

- one call makes at most one request: no retries and no redirects
- each endpoint has a minimum interval between *attempts*, successful or not
- any non-200 response puts every endpoint on a shared cooldown

The attempt and cooldown times are kept in the cache directory, so they hold
across processes and runs that share it. Callers hold `celestrak_lock` from
checking their cache to saving the response, so parallel scripts never see a
half-finished attempt.
"""

from __future__ import annotations

import json
import sys
import time
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

import requests

from ingest_core import cache_lock

DIRECTORY = "jsonDir.php"
BULK = "gp.php"
DIRECTORY_MIN_INTERVAL_S = 3600  # policy: at most one directory query an hour
BULK_MIN_INTERVAL_S = 7200  # GP data updates once every 2 hours
ERROR_COOLDOWN_S = 15 * 60
STATE_FILE = "celestrak_request_state.json"
HEADERS = {
    "User-Agent": "space_reporting/1.0 (+https://compendium.space; celestrak-compliant-batch)",
    "Accept-Encoding": "gzip, deflate",
}


class CelesTrakUnavailable(RuntimeError):
    """No usable response: refused locally, failed in transport, or not a valid 200."""


def log(message: str) -> None:
    # stdout carries the Arrow stream.
    print(f"[celestrak] {message}", file=sys.stderr)


def celestrak_lock(cache_dir: Path) -> AbstractContextManager[None]:
    return cache_lock("celestrak", cache_dir)


def _load_state(cache_dir: Path) -> dict[str, Any]:
    try:
        return json.loads((cache_dir / STATE_FILE).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _save_state(cache_dir: Path, state: dict[str, Any]) -> None:
    # In place, not write_atomic: the lock already keeps readers out, and on Windows
    # renaming over a file written moments ago can fail with a PermissionError.
    (cache_dir / STATE_FILE).write_text(json.dumps(state, indent=2), encoding="utf-8")


def _remaining(since: float | None, duration_s: float) -> float:
    """Seconds left of a wait that began at `since`; a time in the future is ignored."""
    if since is None:
        return 0.0
    elapsed = time.time() - since
    return duration_s - elapsed if 0.0 <= elapsed < duration_s else 0.0


def attempted_within(endpoint: str, interval_s: float, cache_dir: Path) -> bool:
    return _remaining(_load_state(cache_dir).get("attempts", {}).get(endpoint), interval_s) > 0


def _cooldown_seconds(response: Any) -> int:
    """The shared minimum, or the server's own Retry-After when that is longer."""
    try:
        return max(ERROR_COOLDOWN_S, int(response.headers.get("Retry-After")))
    except (TypeError, ValueError):
        return ERROR_COOLDOWN_S


def celestrak_get(
    endpoint: str,
    url: str,
    *,
    cache_dir: Path,
    min_interval_s: float,
    timeout: float,
    session: requests.Session | None = None,
) -> requests.Response:
    """One GET, returned only if it is a 200; otherwise raises `CelesTrakUnavailable`.

    Call it holding `celestrak_lock`.
    """
    state = _load_state(cache_dir)
    error = state.get("error") or {}
    wait = _remaining(error.get("at"), error.get("cooldown_s", 0))
    if wait:
        raise CelesTrakUnavailable(
            f"{endpoint} not requested: cooling down for another {wait:.0f}s "
            f"after {error.get('detail')}"
        )
    attempts = state.setdefault("attempts", {})
    wait = _remaining(attempts.get(endpoint), min_interval_s)
    if wait:
        raise CelesTrakUnavailable(
            f"{endpoint} not requested: last attempt was under {min_interval_s:.0f}s "
            f"ago, next allowed in {wait:.0f}s"
        )

    # Recorded first, so an attempt that dies midway still counts.
    attempts[endpoint] = time.time()
    _save_state(cache_dir, state)
    try:
        response = (session or requests).get(
            url, headers=HEADERS, timeout=timeout, allow_redirects=False
        )
    except requests.RequestException as exc:
        detail = f"{endpoint} transport failure: {type(exc).__name__}: {exc}"
        log(detail)
        raise CelesTrakUnavailable(detail) from exc
    if response.status_code == 200:
        return response

    cooldown_s = _cooldown_seconds(response)
    detail = f"{endpoint} HTTP {response.status_code}"
    state["error"] = {"at": time.time(), "cooldown_s": cooldown_s, "detail": detail}
    _save_state(cache_dir, state)
    log(
        f"{detail}; no CelesTrak requests for {cooldown_s}s. "
        f"Location={response.headers.get('Location')!r} body={str(response.text)[:300]!r}"
    )
    raise CelesTrakUnavailable(detail)
