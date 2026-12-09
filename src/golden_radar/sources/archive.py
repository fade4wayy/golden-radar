"""Backfill of past news from the sites' own archive listings (titles only, no article pages).

Run:  uv run python -m golden_radar.sources.archive [days]   ->  data/archive/backfill.jsonl
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from golden_radar.settings import DATA_DIR

from . import BISHKEK, canonical_url, clean_text, describe_error, http_get, utc_iso

BUDGET_SECONDS = 900.0  # per site: stop and keep what we have instead of hanging
MAX_FAILURES_IN_A_ROW = 4

_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
    "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}  # fmt: skip


def _item(source: str, url: str, title: str, published: datetime) -> dict | None:
    title = clean_text(title)
    if not title or not url:
        return None
    return {"url": url, "source": source, "title": title, "text": "", "published_at": utc_iso(published)}


def _at(day: date, hour: int | str | None = None, minute: int | str = 0) -> datetime:
    """Bishkek wall-clock time of the listing; without a time: 06:00 UTC (noon in Bishkek)."""
    if hour is None:
        return datetime(day.year, day.month, day.day, 6, 0, tzinfo=timezone.utc)
    return datetime(day.year, day.month, day.day, int(hour), int(minute), tzinfo=BISHKEK)


# --- kaktus.media: one page per day, HH:MM shown ---------------------------------------------

_KAKTUS_LINK = re.compile(r'<a\s+class="ArticleItem--name[^"]*"[^>]*?\shref="([^"]+)"[^>]*>(.*?)</a>', re.S)
_KAKTUS_TIME = re.compile(r'ArticleItem--time">\s*(\d{1,2}):(\d{2})')


def parse_kaktus(page: str, day: date) -> list[dict]:
    items = []
    for chunk in page.split('<div class="ArticleItem">')[1:]:
        link = _KAKTUS_LINK.search(chunk)
        if not link or "/doc/" not in link.group(1):
            continue
        clock = _KAKTUS_TIME.search(chunk)
        when = _at(day, *clock.groups()) if clock else _at(day)
        items.append(_item("kaktus", canonical_url(link.group(1)), link.group(2), when))
    return [it for it in items if it]


def _kaktus_day(day: date) -> list[dict]:
    page = http_get("https://kaktus.media/", {"lable": "8", "date": day.isoformat(), "order": "time"}).text
    return parse_kaktus(page, day)


# --- ru.sputnik.kg: day page (20 items) + "more" chain, unix time shown -----------------------

_SPUTNIK = "https://ru.sputnik.kg"
_SPUTNIK_LINK = re.compile(r'<a href="([^"]+)" class="list__title"[^>]*>(.*?)</a>', re.S)
_SPUTNIK_TIME = re.compile(r'data-unixtime="(\d+)"')
_SPUTNIK_MORE = re.compile(r'class="list__more" data-url="([^"]+)"|data-next-url="([^"]+)"')
_SPUTNIK_MAX_MORE = 20


def parse_sputnik(page: str, day: date) -> tuple[list[dict], str | None]:
    items = []
    for chunk in page.split('class="list__item')[1:]:
        link = _SPUTNIK_LINK.search(chunk)
        if not link or not re.match(r"/\d{8}/.+\.html", link.group(1)):
            continue
        stamp = _SPUTNIK_TIME.search(chunk)
        when = datetime.fromtimestamp(int(stamp.group(1)), tz=timezone.utc) if stamp else _at(day)
        items.append(_item("sputnik", canonical_url(link.group(1), _SPUTNIK), link.group(2), when))
    more = _SPUTNIK_MORE.search(page)
    next_url = html.unescape(more.group(1) or more.group(2)) if more else None
    return [it for it in items if it], next_url


def _bishkek_day(item: dict) -> date:
    return datetime.fromisoformat(item["published_at"]).astimezone(BISHKEK).date()


def _sputnik_day(day: date) -> list[dict]:
    items, next_url = parse_sputnik(http_get(f"{_SPUTNIK}/{day:%Y%m%d}/").text, day)
    for _ in range(_SPUTNIK_MAX_MORE):
        if not next_url:
            break
        try:
            more, next_url = parse_sputnik(http_get(_SPUTNIK + next_url).text, day)
        except Exception:
            break  # keep the part of the day we already have
        same_day = [it for it in more if _bishkek_day(it) == day]
        items.extend(same_day)
        if not more or len(same_day) < len(more):
            break  # the chain crossed into the previous day
    return items


# --- tazabek.kg: /datenews:YYYYMMDD, HH:MM shown ---------------------------------------------

_TAZABEK = "https://www.tazabek.kg"
_TAZABEK_ROW = re.compile(
    r"<div class='lenta-row-date'\s*>([^<]*)</div><div class='lenta-row-title'><a href='([^']+)'>(.*?)</a>",
    re.S,
)
_TAZABEK_PAGES = re.compile(r"href='(/datenews:\d{8}/page:(\d+))'")


def parse_tazabek(page: str, day: date) -> list[dict]:
    start = page.find('class="news-block"')
    if start < 0:
        raise ValueError("tazabek: news block not found (layout changed?)")
    end = page.find("id='now-read'", start)  # "now reading" block lists other days
    block = page[start : end if end > 0 else None]
    items = []
    for label, href, title in _TAZABEK_ROW.findall(block):
        if "/news:" not in href:
            continue
        clock = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", label)
        when = _at(day, *clock.groups()) if clock else _at(day)
        items.append(_item("tazabek", canonical_url(href, _TAZABEK), title, when))
    return [it for it in items if it]


def _tazabek_day(day: date) -> list[dict]:
    page = http_get(f"{_TAZABEK}/datenews:{day:%Y%m%d}").text
    items = parse_tazabek(page, day)
    last = max((int(n) for _, n in _TAZABEK_PAGES.findall(page)), default=1)
    for number in range(2, min(last, 6) + 1):
        items.extend(parse_tazabek(http_get(f"{_TAZABEK}/datenews:{day:%Y%m%d}/page:{number}").text, day))
    return items


# --- ru.kabar.kg: /archive/YYYY-MM-DD/ (+ /page_N/), 25 per page, HH:MM shown ----------------

_KABAR = "https://ru.kabar.kg"
_KABAR_LINK = re.compile(r'<h2 class="news-info-title">\s*<a href="([^"]+)">(.*?)</a>', re.S)
_KABAR_TIME = re.compile(r'class="news-time">\s*(\d{1,2}):(\d{2})')
_KABAR_DATE = re.compile(r'class="news-date news-info-item">\s*(\d{1,2})\s+([а-яё]+)\s+(\d{4})')
_KABAR_MAX_PAGES = 15


def parse_kabar(page: str, day: date) -> list[dict]:
    items = []
    for chunk in page.split('class="index-news-list-item"')[1:]:
        link = _KABAR_LINK.search(chunk)
        if not link:
            continue
        shown = _KABAR_DATE.search(chunk)
        item_day = day
        if shown and shown.group(2) in _MONTHS:
            item_day = date(int(shown.group(3)), _MONTHS[shown.group(2)], int(shown.group(1)))
        clock = _KABAR_TIME.search(chunk)
        when = _at(item_day, *clock.groups()) if clock else _at(item_day)
        items.append(_item("kabar", canonical_url(link.group(1), _KABAR), link.group(2), when))
    return [it for it in items if it]


def _kabar_day(day: date) -> list[dict]:
    items: list[dict] = []
    for number in range(1, _KABAR_MAX_PAGES + 1):
        suffix = "" if number == 1 else f"page_{number}/"
        page = http_get(f"{_KABAR}/archive/{day.isoformat()}/{suffix}").text
        items.extend(parse_kabar(page, day))
        if f"/archive/{day.isoformat()}/page_{number + 1}/" not in page:
            break
    return items


# --- 24.kg: /feed and /feed/page/N, 100 per page, day headers + HH:MM -------------------------

_24KG = "https://24.kg"
_24KG_TOKEN = re.compile(
    r">(\d{1,2}) (" + "|".join(_MONTHS) + r"), (?:понедельник|вторник|среда|четверг|пятница|суббота|воскресенье)<"
    r'|<a class="group block[^"]*" href="(/article/[^"]+)"><div class="flex gap-x-2">'
    r"<b[^>]*>(\d{1,2}):(\d{2})</b><h2[^>]*>(.*?)</h2>",
    re.S,
)
_24KG_MAX_PAGES = 250


def parse_24kg(page: str, today: date, current: date | None = None) -> tuple[list[dict], date | None]:
    """Items of one feed page. `current` carries the day header over from the previous page."""
    items = []
    for match in _24KG_TOKEN.finditer(page):
        if match.group(1):
            current = date(today.year, _MONTHS[match.group(2)], int(match.group(1)))
            if current > today + timedelta(days=1):  # headers have no year
                current = current.replace(year=today.year - 1)
            continue
        day = current or today
        when = _at(day, match.group(4), match.group(5))
        items.append(_item("24.kg", canonical_url(match.group(3), _24KG), match.group(6), when))
    return [it for it in items if it], current


def _backfill_24kg(days: int, budget: float) -> tuple[list[dict], str | None]:
    today = datetime.now(BISHKEK).date()
    oldest_wanted = today - timedelta(days=days)
    started = time.monotonic()
    items: list[dict] = []
    current: date | None = None
    failures = 0
    error = None
    for number in range(1, _24KG_MAX_PAGES + 1):
        if time.monotonic() - started > budget:
            error = f"time budget exceeded at page {number}"
            break
        url = f"{_24KG}/feed" if number == 1 else f"{_24KG}/feed/page/{number}"
        try:
            rows, current = parse_24kg(http_get(url).text, today, current)
        except Exception as exc:
            failures += 1
            error = f"page {number}: {describe_error(exc)}"
            if failures >= MAX_FAILURES_IN_A_ROW:
                break
            continue
        failures = 0
        if not rows:
            error = error or f"page {number}: no items parsed (layout changed?)"
            break
        items.extend(rows)
        if current and current < oldest_wanted:
            break
    return items, error


# --- driver --------------------------------------------------------------------------------

_DAILY: dict[str, Callable[[date], list[dict]]] = {
    "kaktus": _kaktus_day,
    "sputnik": _sputnik_day,
    "tazabek": _tazabek_day,
    "kabar": _kabar_day,
}


def _backfill_daily(source: str, days: int, budget: float) -> tuple[list[dict], str | None]:
    fetch_day = _DAILY[source]
    today = datetime.now(BISHKEK).date()
    started = time.monotonic()
    items: list[dict] = []
    failed: list[str] = []
    in_a_row = 0
    stopped = None
    for offset in range(days + 1):
        day = today - timedelta(days=offset)
        if time.monotonic() - started > budget:
            stopped = f"time budget exceeded, stopped before {day}"
            break
        try:
            items.extend(fetch_day(day))
            in_a_row = 0
        except Exception as exc:
            failed.append(f"{day}: {describe_error(exc)}")
            in_a_row += 1
            if in_a_row >= MAX_FAILURES_IN_A_ROW:
                stopped = f"{in_a_row} failures in a row, stopped at {day}"
                break
    notes = [stopped] if stopped else []
    if failed:
        notes.append(f"{len(failed)} day(s) failed, e.g. {failed[0]}")
    return items, "; ".join(notes) or None


def _safe(source: str, days: int, budget: float) -> tuple[list[dict], str | None]:
    try:
        if source == "24.kg":
            return _backfill_24kg(days, budget)
        return _backfill_daily(source, days, budget)
    except Exception as exc:
        return [], describe_error(exc)


SOURCES = ("24.kg", *_DAILY)


def backfill(days: int = 60, budget_seconds: float = BUDGET_SECONDS) -> tuple[list[dict], dict[str, str | None]]:
    """RawNews dicts (same keys as feeds; origin sites' titles; text is "") for the last `days` days.

    Sites are read in parallel (one thread per site, each throttled on its own). A failing day or
    site is reported in the status and never raises.
    """
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        results = dict(zip(SOURCES, pool.map(lambda s: _safe(s, days, budget_seconds), SOURCES)))
    today = datetime.now(BISHKEK).date()
    cutoff = utc_iso(_at(today - timedelta(days=days), 0, 0))
    items: list[dict] = []
    seen: set[str] = set()
    status: dict[str, str | None] = {}
    for source, (rows, error) in results.items():
        kept = 0
        for row in rows:
            if row["url"] in seen or row["published_at"] < cutoff:
                continue
            seen.add(row["url"])
            items.append(row)
            kept += 1
        status[source] = error if kept or error else "no items"
    items.sort(key=lambda row: row["published_at"], reverse=True)
    return items, status


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    started = time.monotonic()
    items, status = backfill(days)
    path = DATA_DIR / "archive" / "backfill.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as out:
        for row in items:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"{len(items)} rows -> {path} in {time.monotonic() - started:.0f}s")
    for source in SOURCES:
        rows = [row["published_at"] for row in items if row["source"] == source]
        span = f"{min(rows)[:10]}..{max(rows)[:10]}" if rows else "-"
        print(f"  {source:8} {len(rows):6}  {span}  {status[source] or 'ok'}")


if __name__ == "__main__":
    main()
