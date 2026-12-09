"""External indicators -> a score from -5 to +5 per day. Rules and thresholds come from config/index.yaml."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import sqlite3
from datetime import date, datetime, timedelta, timezone
from statistics import pstdev

from .kb import KnowledgeBase

KEEP_DAYS = 90
LOCATION_NAMES = {"mine": "рудник", "otmok": "перевал Отмок", "too_ashuu": "перевал Тоо-Ашуу"}


def ru(value: float, digits: int = 1, signed: bool = False) -> str:
    value = float(Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP))  # halves away from zero, as on the screen
    text = f"{value:+.{digits}f}" if signed else f"{value:.{digits}f}"
    return text.replace(".", ",").replace("-", "−")


def price_rows(series: list[dict], cfg: dict) -> list[dict]:
    """7-day change measured in usual 7-day deviations of the last year, times `z_multiplier`."""
    points = sorted((date.fromisoformat(p["day"]), float(p["value"])) for p in series if p.get("value"))
    changes: list[tuple[date, float, float]] = []
    back = 0
    for i, (day, value) in enumerate(points):
        while back + 1 < i and points[back + 1][0] <= day - timedelta(days=7):
            back += 1
        if points[back][0] <= day - timedelta(days=7) and points[back][1]:
            changes.append((day, value, value / points[back][1] - 1))
    if len(changes) < 30:
        return []
    # a managed rate barely moves: without a floor a 0.05% step would look like a shock
    usual = max(pstdev(c for _, _, c in changes), cfg.get("min_deviation", 0.001))
    rows = []
    for day, value, change in changes[-KEEP_DAYS:]:
        limit = float(cfg.get("max_score", 5.0))
        score = max(-limit, min(limit, cfg["sign"] * cfg["z_multiplier"] * change / usual))
        rows.append({"day": day.isoformat(), "value": value, "score": round(score, 2),
                     "detail": f"за 7 дней {ru(change * 100, 1, True)}%, обычное отклонение {ru(usual * 100)}%"})
    return rows


def _threshold(value: float | None, table: list[list[float]], above: bool) -> int:
    if value is None:
        return 0
    for limit, score in table:
        if (value >= limit) if above else (value <= limit):
            return int(score)
    return 0


def weather_rows(locations: list[dict], cfg: dict) -> list[dict]:
    """The worst location of the day decides. Only a minus."""
    by_day: dict[str, tuple[int, str]] = {}
    for loc in locations:
        name = LOCATION_NAMES.get(loc["key"], loc.get("name", loc["key"]))
        for d in loc["days"]:
            checks = [
                (_threshold(d.get("snowfall_cm"), cfg["snowfall_cm"], True), f"снег {ru(d.get('snowfall_cm') or 0, 0)} см"),
                (_threshold(d.get("wind_gust_kmh"), cfg["wind_gust_kmh"], True), f"порывы {ru(d.get('wind_gust_kmh') or 0, 0)} км/ч"),
                (_threshold(d.get("temp_min_c"), cfg["temp_min_c"], False), f"мороз {ru(d.get('temp_min_c') or 0, 0)} °C"),
            ]
            score, what = min(checks, key=lambda c: c[0])
            current = by_day.get(d["day"])
            if current is None or score < current[0]:
                by_day[d["day"]] = (score, f"{name}: {what}" if score else "без опасных явлений")
    return [{"day": day, "value": None, "score": float(score), "detail": detail}
            for day, (score, detail) in sorted(by_day.items())]


def quake_rows(events: list[dict], cfg: dict, today: date) -> list[dict]:
    """The strongest nearby earthquake still in force; its score fades with the driver's half-life."""
    def table_score(mag: float, distance: float) -> int:
        for min_mag, max_km, score in cfg["table"]:
            if mag >= min_mag and distance <= max_km:
                return int(score)
        return 0

    scored = []
    for e in events:
        base_score = table_score(float(e["mag"]), float(e["distance_km"]))
        if base_score:
            when = datetime.fromisoformat(e["time"].replace("Z", "+00:00")).astimezone(timezone.utc).date()
            scored.append((when, base_score, e))
    rows = []
    for back in range(60, -1, -1):
        day = today - timedelta(days=back)
        best, detail = 0.0, "значимых толчков рядом нет"
        for when, base_score, e in scored:
            age = (day - when).days
            if age < 0:
                continue
            score = base_score * 2 ** (-age / cfg["half_life"])
            if score < best:
                best = score
                detail = f"M{ru(float(e['mag']))}, {ru(float(e['distance_km']), 0)} км от рудника, {age} дн. назад"
        rows.append({"day": day.isoformat(), "value": None, "score": round(best, 2) if best <= -0.25 else 0.0,
                     "detail": detail})
    return rows


def store(conn: sqlite3.Connection, indicator: str, rows: list[dict], fetched_at: str) -> None:
    conn.executemany(
        "INSERT INTO indicator_values (indicator, day, value, score, detail, fetched_at) VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(indicator, day) DO UPDATE SET value=excluded.value, score=excluded.score,"
        " detail=excluded.detail, fetched_at=excluded.fetched_at",
        [(indicator, r["day"], r["value"], r["score"], r["detail"], fetched_at) for r in rows])
    conn.commit()


def refresh(conn: sqlite3.Connection, raw: dict[str, dict], base: KnowledgeBase, now: datetime) -> dict[str, str | None]:
    """`raw` maps indicator key -> what sources/indicators.py returned. Returns errors per indicator (None = ok)."""
    cfg = base.index["indicators"]
    status: dict[str, str | None] = {}
    builders = {
        "gold": lambda d: price_rows(d.get("series", []), cfg["gold"]),
        "fx": lambda d: price_rows(d.get("series", []), cfg["fx"]),
        "weather": lambda d: [r for r in weather_rows(d.get("locations", []), cfg["weather"])
                              if r["day"] <= now.date().isoformat()],
        "quake": lambda d: quake_rows(d.get("events", []), cfg["quake"], now.date()),
    }
    for key, build in builders.items():
        data = raw.get(key) or {}
        try:
            rows = build(data)
        except Exception as exc:  # one broken indicator must not stop the others
            rows, data = [], {**data, "error": f"{type(exc).__name__}: {exc}"}
        if rows:
            store(conn, key, rows, now.isoformat())
        status[key] = data.get("error") if not rows or data.get("error") else None
        if not rows and not status[key]:
            status[key] = "нет данных"
    return status
