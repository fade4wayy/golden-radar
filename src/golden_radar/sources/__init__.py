"""Data collection: RSS feeds, archive backfill, external indicators.

Shared HTTP and text helpers live here so every module is polite to the sites in the same way:
one User-Agent, 15 s timeout, at most 2 retries, at most ~2 requests per second per host.
"""

from __future__ import annotations

import html
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx

from golden_radar.settings import USER_AGENT

BISHKEK = timezone(timedelta(hours=6))  # Asia/Bishkek: UTC+6, no DST
TIMEOUT = 15.0
RETRIES = 2
RETRY_PAUSE = 1.0
MIN_INTERVAL = 0.5  # seconds between two requests to the same host

_client: httpx.Client | None = None
_guard = threading.Lock()
_host_locks: dict[str, threading.Lock] = {}
_host_last: dict[str, float] = {}


def _get_client() -> httpx.Client:
    global _client
    with _guard:
        if _client is None:
            _client = httpx.Client(
                headers={"User-Agent": USER_AGENT, "Accept-Language": "ru,en;q=0.8"},
                timeout=TIMEOUT,
                follow_redirects=True,
            )
        return _client


def http_get(url: str, params: dict | None = None) -> httpx.Response:
    """GET with throttling and retries. Raises httpx.HTTPError after the last attempt."""
    client = _get_client()
    host = urlsplit(url).netloc
    with _guard:
        lock = _host_locks.setdefault(host, threading.Lock())
    last_error: Exception | None = None
    for attempt in range(RETRIES + 1):
        if attempt:
            time.sleep(RETRY_PAUSE * attempt)
        with lock:  # one request at a time per host, spaced by MIN_INTERVAL
            wait = _host_last.get(host, 0.0) + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _host_last[host] = time.monotonic()
            try:
                response = client.get(url, params=params)
            except httpx.HTTPError as exc:
                last_error = exc
                continue
        if response.status_code == 429 or response.status_code >= 500:
            last_error = httpx.HTTPStatusError(
                f"HTTP {response.status_code}", request=response.request, response=response
            )
            continue
        response.raise_for_status()  # other 4xx: retrying will not help
        return response
    assert last_error is not None
    raise last_error


def describe_error(exc: Exception) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}"[:300] if text else type(exc).__name__


_DROP_BLOCKS = re.compile(r"<(script|style)\b.*?</\1>", re.S | re.I)
_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"\s+")


def clean_text(value: str | None, limit: int | None = None) -> str:
    """HTML fragment -> plain text: tags removed, entities decoded, whitespace collapsed."""
    if not value:
        return ""
    text = _DROP_BLOCKS.sub(" ", value)
    text = _TAGS.sub(" ", text)
    text = html.unescape(html.unescape(text)).replace("­", "").replace("\xa0", " ")
    text = _SPACES.sub(" ", text).strip()
    return text[:limit] if limit else text


_TRACKING = {"from", "place", "ref", "fbclid", "yclid"}


def canonical_url(url: str, base: str = "") -> str:
    """Absolute https link without fragment and tracking parameters (stable key for dedup)."""
    url = html.unescape(url.strip())
    if url.startswith("//"):
        url = "https:" + url
    elif url.startswith("/") and base:
        url = base.rstrip("/") + url
    parts = urlsplit(url)
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k not in _TRACKING and not k.startswith("utm_")
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def utc_iso(moment: datetime) -> str:
    """ISO 8601 in UTC with "+00:00"."""
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat()
