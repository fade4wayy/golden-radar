"""Jobs: take news in, glue duplicates, score, refresh indicators. One failing source never stops the rest."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone

from . import indicator_scores, kb as kb_module, model as model_module, situations
from .db import connect
from .index import parse_time
from .kb import CATEGORIES, KnowledgeBase
from .scoring import Score, score_news
from .settings import DATA_DIR
from .text import normalize

log = logging.getLogger("golden_radar")
UTC = timezone.utc
DUP_WINDOW_HOURS = 36
DUP_SIMILARITY = 0.6
DUP_OVERLAP = 0.7
DUP_MIN_COMMON = 4
SNAPSHOT = DATA_DIR / "archive" / "indicators.json"


def now_utc() -> datetime:
    return datetime.now(UTC)


def _tokens(title: str) -> frozenset[str]:
    """Word stems (first five letters) and numbers: «приостановлено 515 лицензий» ~ «приостановили 515 лицензий»."""
    words = normalize(title).split()
    return frozenset(w[:5] for w in words if len(w) >= 4 or (w.isdigit() and len(w) >= 2))


def _similar(a: frozenset[str], b: frozenset[str], other_source: bool = False) -> bool:
    if len(a) < 3 or len(b) < 3:
        return a == b and bool(a)
    common = len(a & b)
    if common / len(a | b) >= DUP_SIMILARITY:
        return True
    # two outlets word the same story differently: most of the shorter headline is inside the longer one
    return other_source and common >= DUP_MIN_COMMON and common / min(len(a), len(b)) >= DUP_OVERLAP


BODIES = DATA_DIR / "archive" / "bodies.jsonl.gz"


def worth_reading(title: str, base: KnowledgeBase, model=None) -> bool:
    """The headline names a factor of influence, or the own model sees a chance that the news matters."""
    text = normalize(title)
    if any(driver.topic.any(text) for driver in base.drivers):
        return True
    return model is not None and model.predict(title, "")["p_relevant"] >= base.index["articles"]["model_min"]


def fetch_articles(conn: sqlite3.Connection, base: KnowledgeBase, model=None, limit: int | None = None) -> dict:
    """Fetch the full text of stored news worth reading and keep it in the database and in the archive."""
    from .sources import articles  # imported here: the core works without the network layer

    rows = conn.execute("SELECT url, title FROM news WHERE body='' AND url LIKE 'http%' ORDER BY published_at DESC").fetchall()
    urls = [r["url"] for r in rows if worth_reading(r["title"], base, model)][:limit]
    saved = articles.read_archive(BODIES)
    fresh = articles.fetch_many([u for u in urls if u not in saved])
    saved.update(fresh)
    for url in urls:
        if url in saved:
            conn.execute("UPDATE news SET body=? WHERE url=?", (saved[url], url))
    conn.commit()
    articles.write_archive(BODIES, saved)
    return {"wanted": len(urls), "fetched": len(fresh), "in_archive": len(saved)}


def save_score(conn: sqlite3.Connection, news_id: int, score: Score, base: KnowledgeBase) -> None:
    trace = {**score.trace, "actions": score.actions}
    conn.execute(
        "UPDATE news SET impact=?, tone=?, cat_eco=?, cat_pol=?, cat_soc=?, cat_tech=?, cat_nat=?, lead_driver=?,"
        " half_life=?, confidence=?, by_model=?, departments=?, chain=?, explanation=?, summary=?, trace=?, kb_version=?,"
        " scored_at=?, kind=?, confirmed=?, effects=? WHERE id=?",
        (score.impact_exact, score.tone, *(score.categories[c] for c in CATEGORIES), score.lead_driver,
         score.half_life, score.confidence, int(score.by_model), json.dumps(score.departments),
         json.dumps(score.chain), score.explanation, score.summary, json.dumps(trace, ensure_ascii=False), base.version,
         now_utc().isoformat(), score.kind, int(bool(score.confirmed)), json.dumps(score.effects, ensure_ascii=False),
         news_id))


def ingest(conn: sqlite3.Connection, items: list[dict], base: KnowledgeBase, model=None,
           origin: str = "feed") -> dict[str, int]:
    """Insert new items (by url), mark duplicates of an event already seen, score the rest."""
    stats = {"new": 0, "duplicates": 0, "known": 0}
    cache: dict[int, tuple[frozenset[str], str, datetime]] = {}

    def candidates(moment: datetime):
        lo = (moment - timedelta(hours=DUP_WINDOW_HOURS)).isoformat()
        hi = (moment + timedelta(hours=DUP_WINDOW_HOURS)).isoformat()
        for row in conn.execute("SELECT id, title, source, impact FROM news WHERE dup_of IS NULL AND published_at"
                                " BETWEEN ? AND ?", (lo, hi)):
            if row["id"] not in cache:
                cache[row["id"]] = (_tokens(row["title"]), row["source"], moment)
            yield row["id"], cache[row["id"]][0], row["source"], row["impact"] or 0.0

    for item in sorted(items, key=lambda i: i["published_at"]):
        title = (item.get("title") or "").strip()
        if not title or not item.get("url"):
            continue
        if conn.execute("SELECT 1 FROM news WHERE url=?", (item["url"],)).fetchone():
            stats["known"] += 1
            continue
        moment = parse_time(item["published_at"]).astimezone(UTC)
        tokens = _tokens(title)
        score = score_news(title, item.get("text") or "", body=item.get("body") or "", base=base, model=model)
        # «ввели ограничения» and «сняли ограничения» share their words but are two events, not one
        twin = next(((nid, src) for nid, other, src, impact in candidates(moment)
                     if _similar(tokens, other, src != item["source"]) and impact * score.impact_exact >= 0), None)
        cursor = conn.execute(
            "INSERT INTO news (url, source, title, text, body, published_at, fetched_at, origin, dup_of)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (item["url"], item["source"], title, item.get("text") or "", item.get("body") or "", moment.isoformat(),
             now_utc().isoformat(), origin, twin[0] if twin else None))
        if twin:
            stats["duplicates"] += 1
            if twin[1] != item["source"]:
                _add_source(conn, twin[0], base, model)
            continue
        save_score(conn, cursor.lastrowid, score, base)
        stats["new"] += 1
    conn.commit()
    if stats["new"]:
        situations.assign(conn, base)
    return stats


def _add_source(conn: sqlite3.Connection, news_id: int, base: KnowledgeBase, model=None) -> None:
    """Another outlet reported the same event: it is confirmed and confidence grows, strength does not."""
    row = conn.execute("SELECT title, text, body, n_sources FROM news WHERE id=?", (news_id,)).fetchone()
    n = row["n_sources"] + 1
    conn.execute("UPDATE news SET n_sources=? WHERE id=?", (n, news_id))
    save_score(conn, news_id, score_news(row["title"], row["text"], body=row["body"], n_sources=n, base=base, model=model), base)


def rescore_all(conn: sqlite3.Connection, base: KnowledgeBase, model=None) -> int:
    """Apply the current knowledge base and model to every stored event."""
    rows = conn.execute("SELECT id, title, text, body, n_sources FROM news WHERE dup_of IS NULL").fetchall()
    for row in rows:
        score = score_news(row["title"], row["text"], body=row["body"], n_sources=row["n_sources"], base=base, model=model)
        save_score(conn, row["id"], score, base)
    conn.commit()
    situations.assign(conn, base)
    return len(rows)


def add_manual(conn: sqlite3.Connection, title: str, text: str, source: str, published_at: datetime,
               base: KnowledgeBase, model=None) -> int:
    cursor = conn.execute(
        "INSERT INTO news (url, source, title, text, published_at, fetched_at, origin) VALUES (?,?,?,?,?,?,?)",
        (f"manual:{uuid.uuid4().hex}", source or "ручной ввод", title, text, published_at.isoformat(),
         now_utc().isoformat(), "manual"))
    save_score(conn, cursor.lastrowid, score_news(title, text, base=base, model=model), base)
    conn.commit()
    situations.assign(conn, base)
    return cursor.lastrowid


def set_status(conn: sqlite3.Connection, source: str, kind: str, error: str | None) -> None:
    stamp = now_utc().isoformat()
    if error:
        conn.execute(
            "INSERT INTO source_status (source, kind, last_error, fail_count) VALUES (?,?,?,1)"
            " ON CONFLICT(source) DO UPDATE SET last_error=excluded.last_error, fail_count=fail_count+1",
            (source, kind, f"{stamp} {error}"[:300]))
    else:
        conn.execute(
            "INSERT INTO source_status (source, kind, last_ok, fail_count) VALUES (?,?,?,0)"
            " ON CONFLICT(source) DO UPDATE SET last_ok=excluded.last_ok, fail_count=0", (source, kind, stamp))
    conn.commit()


def collect_once(conn: sqlite3.Connection, base: KnowledgeBase, model=None, indicators: bool = True) -> dict:
    """One round: all feeds, then all indicators. Network errors end up in source_status, not in a crash."""
    from .sources import feeds, indicators as indicator_sources  # imported here: the core works without the network layer

    report: dict = {}
    try:
        items, feed_status = feeds.fetch_feeds()
    except Exception as exc:
        items, feed_status = [], {name: f"{type(exc).__name__}: {exc}" for name in feeds.FEEDS}
    for source, error in feed_status.items():
        set_status(conn, source, "feed", error)
    report["articles"] = _read_new(conn, items, base, model)
    report["news"] = ingest(conn, items, base, model)
    if indicators:
        raw = {}
        for key, fetch in (("gold", indicator_sources.fetch_gold), ("fx", indicator_sources.fetch_usdkgs),
                           ("weather", indicator_sources.fetch_weather), ("quake", indicator_sources.fetch_quakes)):
            try:
                raw[key] = fetch()
            except Exception as exc:
                raw[key] = {"error": f"{type(exc).__name__}: {exc}"}
        raw = _with_snapshot(raw)
        for key, error in indicator_scores.refresh(conn, raw, base, now_utc()).items():
            set_status(conn, key, "indicator", error)
        report["indicators"] = {k: (v.get("error") or "ok") for k, v in raw.items()}
    return report


def _read_new(conn: sqlite3.Connection, items: list[dict], base: KnowledgeBase, model=None) -> int:
    """Fetch the article of every new item worth reading, newest first, a limited number per round."""
    from .sources import articles

    fresh = [i for i in sorted(items, key=lambda i: i["published_at"], reverse=True)
             if i.get("title") and not conn.execute("SELECT 1 FROM news WHERE url=?", (i["url"],)).fetchone()
             and worth_reading(i["title"], base, model)][: base.index["articles"]["per_round"]]
    bodies = articles.fetch_many([i["url"] for i in fresh])
    for item in fresh:
        item["body"] = bodies.get(item["url"], "")
    return len(bodies)


def _with_snapshot(raw: dict[str, dict]) -> dict[str, dict]:
    """Keep the last good answer of every indicator on disk and fall back to it when a source is unreachable."""
    saved = json.loads(SNAPSHOT.read_text(encoding="utf-8")) if SNAPSHOT.exists() else {}
    for key, data in raw.items():
        if data.get("error") or not any(data.get(field) for field in ("series", "locations", "events")):
            if key in saved:
                raw[key] = {**saved[key], "error": data.get("error") or "нет данных"}
        else:
            saved[key] = data
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    return raw


def init(conn: sqlite3.Connection, base: KnowledgeBase, model=None) -> dict:
    """First start on a clean machine: the archive, the agents' audits, then one live round if there is a network."""
    report: dict = {}
    archive = DATA_DIR / "archive" / "backfill.jsonl"
    if archive.exists() and not conn.execute("SELECT 1 FROM news WHERE origin='archive' LIMIT 1").fetchone():
        from .sources import articles

        bodies = articles.read_archive(BODIES)
        with open(archive, encoding="utf-8") as fh:
            items = [json.loads(line) for line in fh if line.strip()]
        for item in items:
            item["body"] = bodies.get(item["url"], "")
        report["archive"] = ingest(conn, items, base, model, origin="archive")
    report["live"] = collect_once(conn, base, model)
    audits = DATA_DIR / "reports" / "skeptic.jsonl"
    if audits.exists():
        loaded = 0
        for line in audits.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            found = conn.execute("SELECT coalesce(dup_of, id) AS id FROM news WHERE url=?", (row["url"],)).fetchone()
            if found:
                conn.execute("INSERT OR REPLACE INTO audits (news_id, agent, impact, verdict, note, created_at)"
                             " VALUES (?,?,?,?,?,?)", (found["id"], "skeptic", row["impact"], row["verdict"], row["note"], row["created_at"]))
                loaded += 1
        conn.commit()
        report["audits"] = loaded
    return report


def start_background(interval_seconds: int = 600) -> threading.Event:
    """Collect every `interval_seconds` in a daemon thread. Returns the event that stops it."""
    stop = threading.Event()

    def loop() -> None:
        conn = connect()
        base, model = kb_module.load(), model_module.load()
        rounds = 0
        while not stop.is_set():
            try:
                report = collect_once(conn, base, model, indicators=rounds % 6 == 0)  # indicators once an hour
                log.info("collected: %s", report)
            except Exception:
                log.exception("collection round failed")
            rounds += 1
            stop.wait(interval_seconds)
        conn.close()

    threading.Thread(target=loop, name="collector", daemon=True).start()
    return stop
