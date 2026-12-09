"""The impact index: a weighted mean of everything that is still in force.

    value  = impact x 2^(-age / half_life)                 (an indicator: its score of the day)
    weight = |value|^3 x multiplier                        (multiplier: category weight x confidence, or indicator weight)
    index  = sum(weight x value) / (anchor + sum(weight))

Contributions weight x value / (anchor + sum(weight)) add up to the index exactly, so "what the index
is made of" is the same numbers grouped by event, category, horizon, chain link or department.
The index can be recomputed as of any moment: nothing is stored but the events and indicator values.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .kb import CATEGORIES, KnowledgeBase

UTC = timezone.utc


@dataclass
class Item:
    kind: str            # event | indicator
    key: int | str       # news id or indicator key
    title: str
    driver: str | None
    value: float         # value in force now
    multiplier: float
    half_life: float
    category: str | None = None
    departments: list[int] = field(default_factory=list)
    chain: list[str] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    shares: dict[int, float] = field(default_factory=dict)  # department -> part of the value that reaches it
    situation: int | None = None   # the ongoing situation the event belongs to
    rank_factor: float = 1.0   # within-driver diminishing returns; 0 when a stronger twin is counted instead
    weight: float = 0.0
    contribution: float = 0.0


@dataclass
class Result:
    value: float
    items: list[Item]
    total_weight: float


def parse_time(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def category_multiplier(categories: dict[str, int], base: KnowledgeBase) -> float:
    """Category weight of an event: shares x 5, mixed in proportion to the event's category levels."""
    shares = base.index["category_shares"]
    total = sum(categories.values())
    if not total:
        return 1.0
    return sum(shares[c] * 5 * level for c, level in categories.items()) / total


def event_item(row: dict, at: datetime, base: KnowledgeBase) -> Item | None:
    impact = row["impact"] or 0.0
    age_days = (at - parse_time(row["published_at"])).total_seconds() / 86400
    if not impact or age_days < 0:
        return None
    half_life = row["half_life"] or 7.0
    value = impact * 2 ** (-age_days / half_life)
    if abs(value) < base.index["cutoff"]:
        return None
    categories = {c: row[f"cat_{c}"] or 0 for c in CATEGORIES}
    lead_category = max(categories, key=categories.get) if any(categories.values()) else None
    shares = {e["id"]: e["exact"] / impact for e in json.loads(row.get("effects") or "[]")}
    return Item(
        shares=shares, situation=row.get("situation"),
        kind="event", key=row["id"], title=row["title"], driver=row["lead_driver"], value=value,
        multiplier=category_multiplier(categories, base) * (row["confidence"] or 0.7), half_life=half_life,
        category=lead_category, departments=json.loads(row["departments"] or "[]"),
        chain=json.loads(row["chain"] or "[]"),
        meta={"impact": impact, "published_at": row["published_at"], "source": row["source"],
              "categories": categories, "age_days": round(age_days, 2), "n_sources": row.get("n_sources") or 1,
              "confirmed": bool(row.get("confirmed")), "kind": row.get("kind") or "event"},
    )


def indicator_item(row: dict, at: datetime, base: KnowledgeBase) -> Item | None:
    cfg = base.index["indicators"].get(row["indicator"])
    if cfg is None or not row["score"]:
        return None
    age_days = (at.date() - datetime.fromisoformat(row["day"]).date()).days
    if age_days < 0 or age_days > cfg["stale_days"]:
        return None  # a stale indicator says nothing about today
    driver = base.driver(cfg["driver"])
    limit = float(cfg.get("max_score", 5.0))  # also holds for the scores stored before the limit was set
    return Item(
        kind="indicator", key=row["indicator"], title=f"{cfg['name']}: {row['detail'] or ''}".strip(": "),
        driver=cfg["driver"], value=max(-limit, min(limit, float(row["score"]))), multiplier=float(cfg["weight"]),
        half_life=driver.half_life if driver else 3.0, category=driver.category if driver else None,
        departments=list(driver.departments) if driver else [], chain=list(driver.chain) if driver else [],
        meta={"day": row["day"], "raw_value": row["value"], "age_days": age_days},
    )


def compute(items: list[Item], base: KnowledgeBase, *, rank: bool = True) -> Result:
    """Fill weights and contributions of `items` and return the index over them."""
    if rank:
        _rank_within_drivers(items, base)
    for item in items:
        item.weight = abs(item.value) ** 3 * item.multiplier * item.rank_factor
    total = sum(i.weight for i in items)
    denominator = base.index["anchor"] + total
    for item in items:
        item.contribution = item.weight * item.value / denominator
    value = sum(i.contribution for i in items)
    return Result(value=value, items=sorted(items, key=lambda i: abs(i.contribution), reverse=True), total_weight=total)


def _rank_within_drivers(items: list[Item], base: KnowledgeBase) -> None:
    """One driver, many items: the strongest counts in full, the next ones less and less.
    Where an external indicator covers the driver, only the single strongest item counts (no double counting)."""
    decay = base.index["within_driver_decay"]
    covered = {cfg["driver"] for cfg in base.index["indicators"].values()}
    groups: dict[str, list[Item]] = {}
    for item in items:
        groups.setdefault(item.driver or f"_{item.kind}_{item.key}", []).append(item)
    for driver, group in groups.items():
        group.sort(key=lambda i: abs(i.value), reverse=True)
        seen: set[tuple[int, bool]] = set()
        position = 0
        for item in group:
            story = (item.situation, item.value > 0) if item.situation is not None else None
            if story in seen:  # the same situation, the same direction: already counted by its strongest event
                item.rank_factor = 0.0
                continue
            if story:
                seen.add(story)
            item.rank_factor = (1.0 if position == 0 else 0.0) if driver in covered else decay ** position
            position += 1


def subset_index(items: list[Item], base: KnowledgeBase, predicate) -> tuple[float, int]:
    """The same formula over a part of the items (one department, one chain link). Ranks are kept."""
    chosen = [i for i in items if predicate(i) and i.weight > 0]
    total = sum(i.weight for i in chosen)
    value = sum(i.weight * i.value for i in chosen) / (base.index["anchor"] + total)
    return value, sum(1 for i in chosen if i.kind == "event")


def department_index(items: list[Item], base: KnowledgeBase, department: int) -> tuple[float, int]:
    """The index of one department: every event enters with the part of its value that reaches the department."""
    total = weighted = 0.0
    count = 0
    for item in items:
        if department not in item.departments and department not in item.shares:
            continue
        value = item.value * item.shares.get(department, 1.0)
        weight = abs(value) ** 3 * item.multiplier * item.rank_factor
        if weight > 0:
            total += weight
            weighted += weight * value
            count += item.kind == "event"
    return weighted / (base.index["anchor"] + total), count


def status_of(value: float, base: KnowledgeBase, items: list[Item] | None = None) -> dict:
    """The verbal status of an index value. A critical bad event still in force never reads as a neutral day."""
    bands = base.index["status"]
    band = next((b for b in bands if b["from"] <= value < b["to"]), bands[-1])
    held = band["key"] == "neutral" and any(i.weight > 0 and i.value <= -base.index["critical"] for i in items or [])
    if held:  # a +5 and a −5 average out to zero, but the day is not quiet
        band = next(b for b in bands if b["key"] == "attention")
    return {"key": band["key"], "label": band["label"], "held": held}


# ----------------------------------------------------------------------------------------- database

def load_events(conn: sqlite3.Connection, until: datetime, days: int = 400) -> list[dict]:
    since = (until - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT * FROM news WHERE dup_of IS NULL AND impact IS NOT NULL AND impact != 0"
        " AND published_at >= ? AND published_at <= ?", (since, until.isoformat())).fetchall()
    return [dict(r) for r in rows]


def load_indicators(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM indicator_values ORDER BY indicator, day")]


def items_at(events: list[dict], indicators: list[dict], at: datetime, base: KnowledgeBase) -> list[Item]:
    items = [item for row in events if (item := event_item(row, at, base)) is not None]
    latest: dict[str, dict] = {}
    for row in indicators:  # ordered by day: the last one not later than `at` wins
        if row["day"] <= at.date().isoformat():
            latest[row["indicator"]] = row
    items += [item for row in latest.values() if (item := indicator_item(row, at, base)) is not None]
    return items


def index_at(conn: sqlite3.Connection, at: datetime, base: KnowledgeBase) -> Result:
    return compute(items_at(load_events(conn, at), load_indicators(conn), at, base), base)


def series(conn: sqlite3.Connection, now: datetime, base: KnowledgeBase, days: int = 30) -> list[dict]:
    """Index at the end of each of the last `days` days and right now."""
    events, indicators = load_events(conn, now), load_indicators(conn)
    points = []
    for back in range(days, 0, -1):
        day = (now - timedelta(days=back)).date()
        at = datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=UTC)
        visible = [e for e in events if e["published_at"] <= at.isoformat()]
        points.append({"day": day.isoformat(), "value": round(compute(items_at(visible, indicators, at, base), base).value, 2)})
    points.append({"day": now.date().isoformat(), "value": round(compute(items_at(events, indicators, now, base), base).value, 2)})
    return points
