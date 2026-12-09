"""Live RSS feeds of the monitored news sites."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from . import BISHKEK, canonical_url, clean_text, describe_error, http_get, utc_iso

FEEDS = {  # source name -> RSS url
    "24.kg": "https://24.kg/rss/",
    "kaktus": "https://kaktus.media/?rss",
    "tazabek": "https://www.tazabek.kg/rss/",
    # kabar.kg/rss/ is the Kyrgyz-language edition; the Russian one lives on ru.kabar.kg.
    "kabar": "https://ru.kabar.kg/rss/",
    "sputnik": "https://ru.sputnik.kg/export/rss2/archive/index.xml",
    "azattyk": "https://rus.azattyk.org/api/",
}

TEXT_LIMIT = 4000
_BODY_TAGS = ("full-text", "encoded", "description", "announce")
_ITEM_RE = re.compile(r"<item\b[^>]*>(.*?)</item>", re.S | re.I)


def _published(value: str | None, fetched_at: datetime) -> str:
    if value:
        try:
            moment = parsedate_to_datetime(value.strip())
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=BISHKEK)
            return utc_iso(moment)
        except (TypeError, ValueError):
            pass
    return utc_iso(fetched_at)


def _fields_xml(content: bytes) -> list[dict[str, str]]:
    root = ET.fromstring(content)
    rows = []
    for item in root.iter("item"):
        row: dict[str, str] = {}
        for child in item:
            name = child.tag.rsplit("}", 1)[-1]  # drop the namespace: content:encoded -> encoded
            if name not in row and child.text and child.text.strip():
                row[name] = child.text
        rows.append(row)
    return rows


def _fields_regex(text: str) -> list[dict[str, str]]:
    """Fallback for feeds that are not well-formed XML."""
    rows = []
    for block in _ITEM_RE.findall(text):
        row: dict[str, str] = {}
        for name, value in re.findall(r"<(?:[\w-]+:)?([\w-]+)[^>]*>(.*?)</(?:[\w-]+:)?\1>", block, re.S):
            value = re.sub(r"^\s*<!\[CDATA\[(.*)\]\]>\s*$", r"\1", value, flags=re.S)
            if name not in row and value.strip():
                row[name] = value
        rows.append(row)
    return rows


def parse_feed(content: bytes, source: str, fetched_at: datetime) -> list[dict]:
    try:
        rows = _fields_xml(content)
    except ET.ParseError:
        rows = _fields_regex(content.decode("utf-8", errors="replace"))
    items = []
    for row in rows:
        link = row.get("link") or ""
        if not link.strip().startswith("http"):
            link = row.get("guid") or ""
        title = clean_text(row.get("title"))
        if not title or not link.strip().startswith("http"):
            continue
        bodies = [clean_text(row.get(tag)) for tag in _BODY_TAGS]
        items.append(
            {
                "url": canonical_url(link),
                "source": source,
                "title": title,
                "text": max(bodies, key=len)[:TEXT_LIMIT],
                "published_at": _published(row.get("pubDate"), fetched_at),
            }
        )
    return items


def _fetch_one(source: str, url: str) -> tuple[list[dict], str | None]:
    try:
        response = http_get(url)
        items = parse_feed(response.content, source, datetime.now(timezone.utc))
        return items, None if items else "feed has no items"
    except Exception as exc:  # one broken source must not break the rest
        return [], describe_error(exc)


def fetch_feeds() -> tuple[list[dict], dict[str, str | None]]:
    """Return (items, status). status maps every source name to None (ok) or an error message."""
    with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
        results = dict(zip(FEEDS, pool.map(lambda pair: _fetch_one(*pair), FEEDS.items())))
    items: list[dict] = []
    seen: set[str] = set()
    status: dict[str, str | None] = {}
    for source, (rows, error) in results.items():
        status[source] = error
        for row in rows:
            if row["url"] not in seen:
                seen.add(row["url"])
                items.append(row)
    return items, status
