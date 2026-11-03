from __future__ import annotations
import hashlib
import json
import threading
import time
from urllib.parse import urlencode, urlparse

import requests

from .sites import CACHE

_local = threading.local()
_NONE_MARKER = b"\x00__none__"
_RETRY_STATUS = {429, 500, 502, 503, 504}


def _session() -> requests.Session:
    # A session per thread, so the HRRR thread pool can reuse connections safely
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
        _local.session.headers["User-Agent"] = "bidder-simulation data prep"
    return _local.session


def _cache_path(url: str, params: dict | None, headers: dict | None):
    key = url + "?" + urlencode(sorted((params or {}).items()), doseq=True) + json.dumps(headers or {}, sort_keys=True)
    digest = hashlib.sha1(key.encode()).hexdigest()
    return CACHE / "http" / urlparse(url).netloc / f"{digest}.bin"


def get(url: str, params: dict | None = None, *, headers: dict | None = None, cache: bool = True,
        retries: int = 8, timeout: float = 120) -> bytes | None:
    """GET a URL. Returns the body, or None for 400/404 (missing run, empty chunk, ...).

    Responses are cached on disk (including "missing" answers), so reruns don't touch the network.
    Rate limits, server errors and dropped connections are retried with exponential backoff.
    """
    path = _cache_path(url, params, headers) if cache else None
    if path is not None and path.exists():
        body = path.read_bytes()
        return None if body == _NONE_MARKER else body

    for attempt in range(retries):
        try:
            r = _session().get(url, params=params, headers=headers, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt)
            continue
        if r.status_code in _RETRY_STATUS and attempt < retries - 1:
            # Rate limits get a longer wait than server errors (Open-Meteo counts per minute)
            backoff = 30 * (attempt + 1) if r.status_code == 429 else 2 ** (attempt + 2)
            time.sleep(int(r.headers.get("Retry-After", 0)) or backoff)
            continue
        if r.status_code in (400, 404):
            body = None
        else:
            r.raise_for_status()
            body = r.content
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")  # Write then rename, so an interrupted run never leaves half a file
            tmp.write_bytes(_NONE_MARKER if body is None else body)
            tmp.replace(path)
        return body
    raise RuntimeError(f"Giving up on {url}")


def get_json(url: str, params: dict | None = None, retries: int = 4, **kwargs) -> dict | None:
    # Open-Meteo occasionally answers 200 with a plain-text error ("Unexpected error while streaming data")
    for attempt in range(retries):
        body = get(url, params, **kwargs)
        if body is None:
            return None
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            _cache_path(url, params, kwargs.get("headers")).unlink(missing_ok=True)
            time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"No valid JSON from {url} after {retries} attempts: {body[:200]!r}")
