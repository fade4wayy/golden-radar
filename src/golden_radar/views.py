"""Read side: what the manager's screen, the digest and the API show. All numbers come from index.py."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from . import index as idx, situations
from .indicator_scores import ru
from .kb import CATEGORIES, KnowledgeBase
from .scoring import Score, score_news
from .settings import DATA_DIR
from .text import round_half_away

UTC = timezone.utc


def reading_public(reading: dict | None, kind: str | None, confirmed: bool | None, base: KnowledgeBase) -> dict:
    """What the core read in the item: the kind of material, the facts, the confirmation."""
    reading = reading or {}
    kind = kind or reading.get("kind") or "event"
    if confirmed is None and reading.get("has_article"):
        confirmed = False
    return {
        "kind": {"key": kind, "label": base.material["labels"][kind], "why": reading.get("kind_why", ""),
                 "weight": base.material["weights"][kind]},
        "duration": reading.get("duration_text") or None,
        "percent": reading.get("percent_text") or None,
        "official": reading.get("official") or [],
        "article_read": bool(reading.get("has_article")),
        "confirmed": confirmed,
    }


def _effect_shares(score: Score) -> dict[int, float]:
    return {e["id"]: e["exact"] / score.impact_exact for e in score.effects} if score.impact_exact else {}


def score_public(score: Score, base: KnowledgeBase) -> dict:
    return {
        "reading": reading_public(score.trace.get("reading"), score.kind, score.confirmed, base),
        "effects": score.effects,
        "mechanism": _mechanism(score.lead_driver, base),
        "impact": score.impact,
        "impact_exact": score.impact_exact,
        "tone": score.tone,
        "categories": score.categories,
        "departments": [{"id": d, "name": base.departments[d]} for d in score.departments],
        "chain": [{"key": c, "label": base.chain[c]} for c in score.chain],
        "lead_driver": _driver(score.lead_driver, base),
        "confidence": score.confidence,
        "by_model": score.by_model,
        "relevant": score.relevant,
        "critical": abs(score.impact) >= base.index["critical"],
        "serious": abs(score.impact) >= base.index["serious"],
        "summary": score.summary,
        "explanation": score.explanation,
        "actions": score.actions,
        "trace": score.trace,
    }


def event_public(row: sqlite3.Row | dict, base: KnowledgeBase, full: bool = False) -> dict:
    row = dict(row)
    impact_exact = row["impact"] or 0.0
    impact = round_half_away(impact_exact)
    out = {
        "id": row["id"],
        "title": row["title"],
        "source": row["source"],
        "url": None if row["origin"] == "manual" else row["url"],
        "origin": row["origin"],
        "published_at": row["published_at"],
        "impact": impact,
        "impact_exact": round(impact_exact, 2),
        "tone": row["tone"],
        "categories": {c: row[f"cat_{c}"] or 0 for c in CATEGORIES},
        "departments": [{"id": d, "name": base.departments[d]} for d in json.loads(row["departments"] or "[]")],
        "chain": [{"key": c, "label": base.chain[c]} for c in json.loads(row["chain"] or "[]")],
        "lead_driver": _driver(row["lead_driver"], base),
        "confidence": row["confidence"],
        "by_model": bool(row["by_model"]),
        "n_sources": row["n_sources"],
        "critical": abs(impact) >= base.index["critical"],
        "serious": abs(impact) >= base.index["serious"],
        "kind": {"key": row["kind"] or "event", "label": base.material["labels"][row["kind"] or "event"]},
        "confirmed": bool(row["confirmed"]),
        "effects": json.loads(row["effects"] or "[]"),
        "situation": row["situation"],
        "summary": row["summary"] or "",
    }
    if full:
        trace = json.loads(row["trace"] or "{}")
        confirmed = True if row["confirmed"] else None
        out.update({"text": row["body"] or row["text"], "explanation": row["explanation"],
                    "actions": trace.pop("actions", []), "trace": trace,
                    "reading": reading_public(trace.get("reading"), row["kind"], confirmed, base),
                    "mechanism": _mechanism(row["lead_driver"], base)})
    return out


def _mechanism(driver_id: str | None, base: KnowledgeBase) -> str:
    return base.effects.get(driver_id or "", {}).get("mechanism", "")


def _driver(driver_id: str | None, base: KnowledgeBase) -> dict | None:
    driver = base.driver(driver_id) if driver_id else None
    return {"id": driver.id, "name": driver.name} if driver else None


def _item_public(item: idx.Item, base: KnowledgeBase) -> dict:
    driver = base.driver(item.driver) if item.driver else None
    return {
        "kind": item.kind,
        "id": item.key,
        "title": item.title,
        "value": round(item.value, 2),
        "contribution": round(item.contribution, 3),
        "driver": driver.name if driver else None,
        "category": item.category,
        "impact": round_half_away(item.meta["impact"]) if item.kind == "event" else None,
        "published_at": item.meta.get("published_at"),
        "source": item.meta.get("source"),
        "counted": item.rank_factor > 0,
    }


def overview(conn: sqlite3.Connection, base: KnowledgeBase, now: datetime) -> dict:
    events, indicators = idx.load_events(conn, now), idx.load_indicators(conn)
    items = idx.items_at(events, indicators, now, base)
    result = idx.compute(items, base)

    def value_at(moment: datetime) -> float:
        visible = [e for e in events if e["published_at"] <= moment.isoformat()]
        return idx.compute(idx.items_at(visible, indicators, moment, base), base).value

    horizon = base.index["horizon_days"]
    operational = sum(i.contribution for i in items if i.half_life <= horizon)
    by_category = [{"key": c, "label": base.categories[c], "share": base.index["category_shares"][c],
                    "contribution": round(sum(i.contribution for i in items if i.category == c), 3)}
                   for c in sorted(CATEGORIES, key=lambda c: -base.index["category_shares"][c])]

    chain = []
    for key, label in base.chain.items():
        value, count = idx.subset_index(items, base, lambda i, k=key: k in i.chain)
        chain.append({"key": key, "label": label, "index": round(value, 2), "events": count})
    departments = []
    for dep_id, name in base.departments.items():
        value, count = idx.department_index(items, base, dep_id)
        departments.append({"id": dep_id, "name": name, "index": round(value, 2), "events": count})
    departments.sort(key=lambda d: (-abs(d["index"]), d["id"]))

    critical = base.index["critical"]
    month_ago = (now - timedelta(days=30)).isoformat()
    markers = [{"day": e["published_at"][:10], "id": e["id"], "title": e["title"], "impact": round_half_away(e["impact"])}
               for e in events if e["published_at"] >= month_ago and abs(round_half_away(e["impact"])) >= critical]

    week_ago = (now - timedelta(days=7)).isoformat()
    counts = {
        "news_total": conn.execute("SELECT COUNT(*) FROM news").fetchone()[0],
        "news_week": conn.execute("SELECT COUNT(*) FROM news WHERE published_at >= ?", (week_ago,)).fetchone()[0],
        "relevant_week": sum(1 for e in events if e["published_at"] >= week_ago),
        "critical_week": sum(1 for m in markers if m["day"] >= week_ago[:10]),
        "in_force": sum(1 for i in items if i.kind == "event" and i.weight > 0),
    }
    index = {
        "value": round(result.value, 2),
        "status": idx.status_of(result.value, base, result.items),
        "minus": round(sum(i.contribution for i in result.items if i.contribution < 0), 2),
        "plus": round(sum(i.contribution for i in result.items if i.contribution > 0), 2),
        "delta_day": round(result.value - value_at(now - timedelta(days=1)), 2),
        "delta_week": round(result.value - value_at(now - timedelta(days=7)), 2),
        "operational": round(operational, 2),
        "strategic": round(result.value - operational, 2),
    }
    top = _situations_public(conn, result.items, base, now)
    return {
        "generated_at": now.isoformat(),
        "company": base.company["name"],
        "index": index,
        "brief": _brief(conn, index, top, departments, now, base, sum(abs(i.contribution) for i in result.items)),
        "series": idx.series(conn, now, base),
        "markers": markers,
        "top": top[:10],
        "by_category": by_category,
        "by_horizon": [
            {"key": "operational", "label": f"Оперативное: до {horizon} дней", "contribution": round(operational, 3)},
            {"key": "strategic", "label": "Стратегическое: недели и месяцы", "contribution": round(result.value - operational, 3)},
        ],
        "chain": chain,
        "departments": departments,
        "indicators": _indicators(conn, items, base, now),
        "sources": [dict(r) for r in conn.execute("SELECT * FROM source_status ORDER BY kind, source")],
        "counts": counts,
        "model": _model_meta(),
    }


def _change(delta: float) -> str:
    return ru(delta, 1, True) if abs(delta) >= 0.05 else "без изменений"


def _brief(conn: sqlite3.Connection, index: dict, top: list[dict], departments: list[dict], now: datetime,
           base: KnowledgeBase, total: float) -> list[dict]:
    """The picture in a minute: where the index stands, what holds it there, what is new, who looks first."""
    lines = [{"key": "state", "label": "Обстановка", "text":
              f"Индекс {ru(index['value'], 1, True)}: {index['status']['label'].lower()}. "
              f"За сутки {_change(index['delta_day'])}, за неделю {_change(index['delta_week'])}."}]
    main = next((t for t in top if t["counted"]), None)
    if main and total:
        part = abs(main["contribution"]) / total
        share = f"{round(100 * part)} % всех вкладов в индекс"
        if part > base.index["one_event_share"]:
            share += ": индекс сейчас держится на одном событии"
        row = conn.execute("SELECT summary FROM news WHERE id=?", (main["id"],)).fetchone() if main["kind"] == "event" else None
        lines.append({"key": "reason", "label": "Главная причина", "id": main["id"] if main["kind"] == "event" else None,
                      "text": f"{main['title']} — {share}." + (f" {row['summary']}" if row and row["summary"] else "")})
    since = (now - timedelta(days=1)).isoformat()
    fresh = conn.execute(
        "SELECT id, title, impact, kind, confirmed, n_sources FROM news WHERE dup_of IS NULL AND lead_driver IS NOT NULL"
        " AND impact != 0 AND published_at >= ? AND published_at <= ?", (since, now.isoformat())).fetchall()
    if fresh:  # the strongest; among equals a fact before a statement, then the one more officials and outlets stand behind
        first = max(fresh, key=lambda r: (abs(round_half_away(r["impact"])), base.material["weights"].get(r["kind"] or "event", 1.0),
                                          r["confirmed"], r["n_sources"], abs(r["impact"])))
        lines.append({"key": "fresh", "label": "Новое за сутки", "id": first["id"], "text":
                      f"Событий с влиянием: {len(fresh)}. Самое сильное: {first['title']} "
                      f"({ru(round_half_away(first['impact']), 0, True)})."})
    else:
        lines.append({"key": "fresh", "label": "Новое за сутки", "id": None, "text": "Новых событий с влиянием на компанию нет."})
    pressed = [d["name"] for d in departments if d["index"] <= -base.index["brief_department"]][:3]
    if pressed:
        lines.append({"key": "who", "label": "Кому смотреть первым", "id": None, "text": ", ".join(pressed) + "."})
    return lines


def _situations_public(conn: sqlite3.Connection, items: list[idx.Item], base: KnowledgeBase, now: datetime) -> list[dict]:
    """What the index is made of, one line per situation: its strongest event, how many news, how it develops."""
    groups: dict[object, list[idx.Item]] = {}
    for item in items:
        key = ("s", item.situation) if item.kind == "event" and item.situation is not None else (item.kind, item.key)
        groups.setdefault(key, []).append(item)
    news: dict[int, list[dict]] = {}
    for row in conn.execute("SELECT situation, published_at, impact FROM news WHERE situation IS NOT NULL AND dup_of IS NULL"):
        news.setdefault(row["situation"], []).append(dict(row))
    out = []
    for (kind, key), group in groups.items():
        strength = lambda i: abs(i.meta.get("impact", i.value))  # as scored, not as decayed: the first report stays the face
        peak = max(strength(i) for i in group)
        # the face of a situation: among its strongest events, a fact rather than a statement, then the one more
        # officials and outlets stand behind
        lead = max((i for i in group if strength(i) >= base.index["situations"]["face_share"] * peak),
                   key=lambda i: (base.material["weights"].get(i.meta.get("kind"), 1.0), i.meta.get("confirmed", False),
                                  i.meta.get("n_sources", 1), abs(i.value)))
        entry = _item_public(lead, base)
        entry["contribution"] = round(sum(i.contribution for i in group), 3)
        entry["counted"] = any(i.rank_factor > 0 for i in group)
        if kind == "s":
            events = news.get(key, [])
            state = situations.state(events, now, base)
            entry.update({"situation": key, "news": len(events), "state": {"key": state, "label": situations.STATE_LABEL[state]},
                          "since": min(e["published_at"] for e in events) if events else None})
        out.append(entry)
    floor = max(0.005, base.index["situations"]["min_share"] * sum(abs(e["contribution"]) for e in out))
    return sorted((e for e in out if abs(e["contribution"]) >= floor), key=lambda e: abs(e["contribution"]), reverse=True)


def _indicators(conn: sqlite3.Connection, items: list[idx.Item], base: KnowledgeBase, now: datetime) -> list[dict]:
    by_key = {i.key: i for i in items if i.kind == "indicator"}
    out = []
    for key, cfg in base.index["indicators"].items():
        row = conn.execute("SELECT * FROM indicator_values WHERE indicator=? AND day<=? ORDER BY day DESC LIMIT 1",
                           (key, now.date().isoformat())).fetchone()
        item = by_key.get(key)
        age = (now.date() - datetime.fromisoformat(row["day"]).date()).days if row else None
        out.append({
            "key": key, "name": cfg["name"], "unit": cfg["unit"], "weight": cfg["weight"],
            "value": row["value"] if row else None, "score": row["score"] if row else None,
            "detail": row["detail"] if row else "нет данных", "day": row["day"] if row else None,
            "stale": row is None or age > cfg["stale_days"],
            "contribution": round(item.contribution, 3) if item else 0.0,
            "counted": bool(item and item.rank_factor > 0),
        })
    return out


def _model_meta() -> dict | None:
    path = DATA_DIR / "model" / "model_meta.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def feed(conn: sqlite3.Connection, base: KnowledgeBase, now: datetime, *, days: int = 7, department: int | None = None,
         category: str | None = None, chain: str | None = None, query: str | None = None, limit: int = 200) -> dict:
    since = (now - timedelta(days=days)).isoformat()
    rows = conn.execute(
        "SELECT * FROM news WHERE dup_of IS NULL AND (lead_driver IS NOT NULL OR by_model=1) AND published_at >= ?"
        " AND published_at <= ?", (since, now.isoformat())).fetchall()
    result = idx.index_at(conn, now, base)
    in_index = {i.key: i for i in result.items if i.kind == "event"}
    items = []
    for row in rows:
        event = event_public(row, base)
        if department and department not in [d["id"] for d in event["departments"]]:
            continue
        if category and not event["categories"].get(category):
            continue
        if chain and chain not in [c["key"] for c in event["chain"]]:
            continue
        if query and query.lower() not in row["title"].lower():
            continue
        item = in_index.get(row["id"])
        event["value_now"] = round(item.value, 2) if item else 0.0
        event["contribution"] = round(item.contribution, 3) if item else 0.0
        items.append(event)
    # the strongest first; inside one score: a rule before the model, the exact value, who confirms it, how fresh it is
    items.sort(key=lambda e: e["published_at"], reverse=True)
    items.sort(key=lambda e: (abs(e["impact"]), not e["by_model"], abs(e["impact_exact"]), e["confirmed"], e["n_sources"]),
               reverse=True)
    news_total = len(items)
    rows_out, by_situation = [], {}
    for event in items:  # one situation is one row: its strongest news, the rest are counted
        first = by_situation.get(event["situation"]) if event["situation"] is not None else None
        if first is not None:
            first["more"] += 1
            continue
        event["more"] = 0
        by_situation[event["situation"]] = event
        rows_out.append(event)
    if not any(e["serious"] for e in rows_out):  # a quiet period still shows what to read first
        for event in rows_out[:base.index["feed_top"]]:
            event["top"] = abs(event["impact"]) >= base.index["feed_top_min"] and not event["by_model"]
    return {"total": len(rows_out), "news_total": news_total, "items": rows_out[:limit], "days": days}


def event_detail(conn: sqlite3.Connection, base: KnowledgeBase, news_id: int, now: datetime) -> dict | None:
    row = conn.execute("SELECT * FROM news WHERE id=?", (news_id,)).fetchone()
    if row is None:
        return None
    event = event_public(row, base, full=True)
    item = next((i for i in idx.index_at(conn, now, base).items if i.kind == "event" and i.key == news_id), None)
    event["value_now"] = round(item.value, 2) if item else 0.0
    event["contribution"] = round(item.contribution, 3) if item else 0.0
    event["audits"] = [dict(r) for r in conn.execute(
        "SELECT agent, impact, verdict, note, created_at FROM audits WHERE news_id=?", (news_id,))]
    for audit in event["audits"]:  # the verdict is kept as given; agreement is judged against the current score
        audit["agrees_now"] = abs(event["impact"] - audit["impact"]) <= 1 and event["impact"] * audit["impact"] >= 0
    event["also_in"] = [dict(r) for r in conn.execute(
        "SELECT source, url, title FROM news WHERE dup_of=? ORDER BY published_at", (news_id,))]
    if row["situation"] is not None:
        rows = [dict(r) for r in conn.execute(
            "SELECT id, title, source, published_at, impact, kind FROM news WHERE situation=? AND dup_of IS NULL"
            " ORDER BY published_at DESC", (row["situation"],))]
        state = situations.state(rows, now, base)
        event["story"] = {"id": row["situation"], "state": {"key": state, "label": situations.STATE_LABEL[state]},
                          "total": len(rows), "counted": bool(item and item.rank_factor > 0),
                          "news": [{**r, "impact": round_half_away(r["impact"] or 0.0),
                                    "kind": base.material["labels"][r["kind"] or "event"]} for r in rows[:12]]}
    return event


def what_if(conn: sqlite3.Connection, base: KnowledgeBase, now: datetime, score: Score, title: str) -> dict:
    """How the index would move if this event were published right now."""
    items = idx.items_at(idx.load_events(conn, now), idx.load_indicators(conn), now, base)
    before = idx.compute(items, base).value
    if score.impact_exact:
        items.append(idx.Item(
            kind="event", key="what-if", title=title, driver=score.lead_driver, value=score.impact_exact,
            multiplier=idx.category_multiplier(score.categories, base) * score.confidence,
            half_life=score.half_life or 7.0, departments=score.departments, chain=score.chain,
            shares=_effect_shares(score), meta={"impact": score.impact_exact}))
    after = idx.compute(items, base).value
    before, after = round(before, 2), round(after, 2)  # the difference of what the screen shows
    return {"before": before, "after": after, "delta": round(after - before, 2)}


def batch(rows: list[dict], base: KnowledgeBase, model) -> dict:
    """Score a list of news at once. The index is computed over this list alone, as if all were published now."""
    out, items = [], []
    for n, row in enumerate(rows):
        score = score_news(row["title"], row.get("text") or "", base=base, model=model)
        public = score_public(score, base)
        public.pop("trace")
        out.append({"title": row["title"], **public})
        if score.impact_exact:
            items.append(idx.Item(
                kind="event", key=n, title=row["title"], driver=score.lead_driver, value=score.impact_exact,
                multiplier=idx.category_multiplier(score.categories, base) * score.confidence,
                half_life=score.half_life or 7.0, departments=score.departments, chain=score.chain,
                shares=_effect_shares(score)))
    value = round(idx.compute(items, base).value, 2)
    return {"items": out, "index": value, "status": idx.status_of(value, base, items),
            "counts": {"total": len(out), "relevant": sum(i["relevant"] for i in out),
                       "negative": sum(i["impact"] < 0 for i in out), "positive": sum(i["impact"] > 0 for i in out),
                       "critical": sum(i["critical"] for i in out)}}


BATCH_COLUMNS = ["Заголовок", "Тип материала", "Тональность", "Экономический", "Политический", "Социальный",
                 "Технологический", "Природный", "Влияние", "Объяснение", "Подразделения", "Влияние по подразделениям", "Как получена оценка"]


def batch_rows(result: dict) -> list[list]:
    """The batch result as a table: one row per news item, the columns the case asks for."""
    def per_department(item: dict) -> str:
        return " ".join(f"{e['name']} ({ru(e['score'], 0, True)}): {e['text']}" for e in item["effects"] if e["score"])

    return [[i["title"], i["reading"]["kind"]["label"], i["tone"], *(i["categories"][c] for c in CATEGORIES), i["impact"],
             i["summary"], ", ".join(d["name"] for d in i["departments"]), per_department(i), i["explanation"]]
            for i in result["items"]]


def digest(conn: sqlite3.Connection, base: KnowledgeBase, now: datetime) -> dict:
    """The "picture of the day" block for the corporate news digest: plain text plus the same data as JSON."""
    data = overview(conn, base, now)
    index = data["index"]
    lines = [
        f"Индекс влияния внешней среды: {ru(index['value'], 1, True)} — {index['status']['label'].lower()}. "
        f"За сутки {ru(index['delta_day'], 1, True)}, за неделю {ru(index['delta_week'], 1, True)}."
    ]
    top_events = [t for t in data["top"] if t["kind"] == "event" and t["counted"]][:3]
    if top_events:
        lines.append("Главное:")
        lines += [f"{n}. {t['title']} (оценка {ru(t['impact'], 0, True)}, вклад {ru(t['contribution'], 2, True)})"
                  for n, t in enumerate(top_events, 1)]
    live = [i for i in data["indicators"] if not i["stale"] and i["score"]]
    if live:
        lines.append("Показатели: " + "; ".join(f"{i['name'].lower()} — {i['detail']}" for i in live) + ".")
    pressed = [d["name"] for d in data["departments"] if d["index"] <= -base.index["brief_department"]][:4]
    if pressed:
        lines.append("Кому смотреть в первую очередь: " + ", ".join(pressed) + ".")
    return {"generated_at": data["generated_at"], "text": "\n".join(lines), "index": index, "top": data["top"][:5],
            "indicators": data["indicators"]}
