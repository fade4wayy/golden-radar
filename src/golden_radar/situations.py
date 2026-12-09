"""Situations: news about the same thing are one line of the index, not many.

A situation is a run of events of one factor about one place (the site, a named place of the home region,
the country, abroad) that share words: the next event comes no later than `gap_days` after the previous one and
has at least `min_common` word stems in common with one of the recent headlines of the run.
Inside a situation only the strongest event of each direction enters the index; the others show how it develops.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from .index import parse_time
from .kb import KnowledgeBase
from .text import normalize

STATE_LABEL = {"new": "новая", "growing": "обостряется", "steady": "держится", "easing": "спадает"}


def subject(trace: dict) -> str:
    """The place the event is about, coarse enough for two wordings of one story to meet."""
    tier = trace.get("tier") or "country"
    if tier == "region" and trace.get("geo"):
        return "region:" + trace["geo"][0][:5]
    return tier


def assign(conn: sqlite3.Connection, base: KnowledgeBase) -> int:
    """Write news.situation for every scored event. Returns the number of situations."""
    cfg = base.index["situations"]
    generic = frozenset(cfg["generic_stems"])
    rows = conn.execute("SELECT id, title, published_at, lead_driver, trace FROM news WHERE dup_of IS NULL"
                        " AND lead_driver IS NOT NULL ORDER BY published_at, id").fetchall()
    # per factor and place: the runs still open, each with its root, the time of its last event and recent headlines
    running: dict[tuple[str, str], list[dict]] = {}
    updates = []
    for row in rows:
        key = (row["lead_driver"], subject(json.loads(row["trace"] or "{}")))
        moment = parse_time(row["published_at"])
        words = frozenset(w[:5] for w in normalize(row["title"]).split() if len(w) >= 4) - generic
        runs = [r for r in running.get(key, []) if (moment - r["last"]).total_seconds() / 86400 <= cfg["gap_days"]]
        best, overlap = None, 0
        for run in runs:
            common = max(len(words & recent) for recent in run["recent"])
            if common > overlap:
                best, overlap = run, common
        if best is None or overlap < cfg["min_common"]:
            best = {"root": row["id"], "recent": []}
            runs.append(best)
        best["last"] = moment
        best["recent"] = (best["recent"] + [words])[-cfg["recent_headlines"]:]
        running[key] = runs
        updates.append((best["root"], row["id"]))
    conn.execute("UPDATE news SET situation=NULL WHERE situation IS NOT NULL AND (lead_driver IS NULL OR dup_of IS NOT NULL)")
    conn.executemany("UPDATE news SET situation=? WHERE id=?", updates)
    conn.commit()
    return len({root for root, _ in updates})


def state(events: list[dict], now: datetime, base: KnowledgeBase) -> str:
    """How the situation develops. `events`: its news with `published_at` and `impact`, in any order."""
    cfg = base.index["situations"]
    scored = sorted((e for e in events if e["impact"]), key=lambda e: e["published_at"])
    if not scored:
        return "steady"
    strongest = max(scored, key=lambda e: abs(e["impact"]))
    last = scored[-1]
    quiet_days = (now - parse_time(last["published_at"])).total_seconds() / 86400
    if last["impact"] * strongest["impact"] < 0 or quiet_days >= cfg["quiet_days"]:
        return "easing"
    def age(event: dict) -> float:
        return (now - parse_time(event["published_at"])).total_seconds() / 86400

    fresh = age(strongest) <= cfg["fresh_days"]
    if max(age(e) for e in events) <= cfg["fresh_days"]:  # the whole run began recently
        return "new"
    earlier = [e for e in scored if e["published_at"] < strongest["published_at"]]
    if fresh and earlier and abs(strongest["impact"]) > max(abs(e["impact"]) for e in earlier):
        return "growing"
    return "steady"
