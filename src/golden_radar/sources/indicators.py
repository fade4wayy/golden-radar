"""External indicators for the Jerooy gold mine (Talas region). Raw data only; scoring is elsewhere.

Every function returns its dict even on failure: whatever was collected plus an "error" string.
No API keys are used anywhere.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone

from . import BISHKEK, describe_error, http_get

# Coordinates are APPROXIMATE (good to a few km, enough for an ~11 km weather grid and for
# earthquake distances). Mine: the "Джеруй" saddle in OpenStreetMap, upper Jerooy valley,
# Talas Ala-Too; not checked against the licence area. Passes: OSM / Wikipedia points.
# Open-Meteo terrain elevation at these points: mine 3543 m, Otmok 3317 m, Too-Ashuu 3578 m.
LOCATIONS = [
    {"key": "mine", "name": "Рудник Джеруй", "lat": 42.237, "lon": 72.737},
    {"key": "otmok", "name": "Перевал Отмок", "lat": 42.280, "lon": 73.178},
    {"key": "too_ashuu", "name": "Перевал Тоо-Ашуу", "lat": 42.344, "lon": 73.807},
]
MINE_LAT, MINE_LON = LOCATIONS[0]["lat"], LOCATIONS[0]["lon"]

QUAKE_RADIUS_KM = 500
QUAKE_MIN_MAGNITUDE = 4
PAST_DAYS = 60


def _series(points: dict[str, float]) -> list[dict]:
    return [{"day": day, "value": value} for day, value in sorted(points.items())]


# --- gold -----------------------------------------------------------------------------------


def _yahoo_daily(symbol: str) -> dict[str, float]:
    """Daily closes for one year from the keyless Yahoo Finance chart API."""
    last_error: Exception | None = None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            payload = http_get(
                f"https://{host}/v8/finance/chart/{symbol}", {"range": "1y", "interval": "1d"}
            ).json()
            result = payload["chart"]["result"][0]
            offset = timedelta(seconds=result["meta"].get("gmtoffset", 0))
            closes = result["indicators"]["quote"][0]["close"]
            points = {}
            for stamp, close in zip(result["timestamp"], closes):
                if close is not None:
                    day = (datetime.fromtimestamp(stamp, tz=timezone.utc) + offset).date().isoformat()
                    points[day] = round(float(close), 2)
            if points:
                return points
            last_error = ValueError("empty series")
        except Exception as exc:
            last_error = exc
    assert last_error is not None
    raise last_error


def fetch_gold() -> dict:
    """Daily closes of the front-month COMEX gold future (GC=F), about one year."""
    out = {"series": [], "unit": "USD/oz", "source": "Yahoo Finance GC=F (COMEX gold futures)", "error": None}
    try:
        out["series"] = _series(_yahoo_daily("GC=F"))
    except Exception as exc:
        out["error"] = describe_error(exc)
    return out


# --- USD/KGS ----------------------------------------------------------------------------------

_NBKR_ROW = re.compile(r"<!--date-->(\d{2})\.(\d{2})\.(\d{4})<!--date-->.*?<!--value-->([\d\s.,]+)<!--value-->", re.S)
_NBKR_USD_ID = "15"  # valuta_id of the US dollar on nbkr.kg


def _nbkr_history(start: datetime, end: datetime) -> dict[str, float]:
    page = http_get(
        "https://www.nbkr.kg/index1.jsp",
        {
            "item": "1562", "lang": "RUS", "valuta_id": _NBKR_USD_ID,
            "beg_day": f"{start:%d}", "beg_month": f"{start:%m}", "beg_year": f"{start:%Y}",
            "end_day": f"{end:%d}", "end_month": f"{end:%m}", "end_year": f"{end:%Y}",
        },  # fmt: skip
    ).text
    points = {}
    for day, month, year, value in _NBKR_ROW.findall(page):
        points[f"{year}-{month}-{day}"] = float(value.replace(" ", "").replace(",", "."))
    if not points:
        raise ValueError("nbkr.kg history table not found (layout changed?)")
    return points


def _nbkr_today() -> dict[str, float]:
    page = http_get("https://www.nbkr.kg/XML/daily.xml").content.decode("windows-1251", errors="replace")
    stamp = re.search(r'Date="(\d{2})\.(\d{2})\.(\d{4})"', page)
    rate = re.search(r'ISOCode="USD">.*?<Nominal>\s*([\d.,]+)\s*</Nominal>.*?<Value>\s*([\d.,]+)\s*</Value>', page, re.S)
    if not stamp or not rate:
        raise ValueError("USD rate not found in daily.xml")
    nominal = float(rate.group(1).replace(",", ".")) or 1.0
    day = f"{stamp.group(3)}-{stamp.group(2)}-{stamp.group(1)}"
    return {day: float(rate.group(2).replace(",", ".")) / nominal}


def fetch_usdkgs() -> dict:
    """Official USD rate of the National Bank of Kyrgyzstan: one year of history + today's value.

    The bank publishes a rate only for the days it sets one, so weekends and holidays are absent.
    """
    out = {"series": [], "unit": "KGS per USD", "source": "nbkr.kg (official rate)", "error": None}
    now = datetime.now(BISHKEK)
    points: dict[str, float] = {}
    errors = []
    try:
        points.update(_nbkr_history(now - timedelta(days=366), now))
    except Exception as exc:
        errors.append(f"history: {describe_error(exc)}")
    try:
        points.update(_nbkr_today())
    except Exception as exc:
        errors.append(f"daily.xml: {describe_error(exc)}")
    out["series"] = _series(points)
    out["error"] = "; ".join(errors) or None
    return out


# --- weather ------------------------------------------------------------------------------------


def fetch_weather() -> dict:
    """Daily snowfall, wind gusts and minimum temperature: past 60 days + 2 forecast days.

    A value is None when Open-Meteo has no number for that day. Each location also carries
    "elevation_m": the terrain height Open-Meteo used for the point.
    """
    out = {"locations": [], "source": "open-meteo", "error": None}
    try:
        payload = http_get(
            "https://api.open-meteo.com/v1/forecast",
            {
                "latitude": ",".join(str(loc["lat"]) for loc in LOCATIONS),
                "longitude": ",".join(str(loc["lon"]) for loc in LOCATIONS),
                "daily": "snowfall_sum,wind_gusts_10m_max,temperature_2m_min",
                "past_days": PAST_DAYS,
                "forecast_days": 2,
                "timezone": "Asia/Bishkek",
            },
        ).json()
        blocks = payload if isinstance(payload, list) else [payload]
        if len(blocks) != len(LOCATIONS):
            raise ValueError(f"expected {len(LOCATIONS)} locations, got {len(blocks)}")
        for loc, block in zip(LOCATIONS, blocks):
            daily = block["daily"]
            days = []
            for day, snow, gust, low in zip(
                daily["time"], daily["snowfall_sum"], daily["wind_gusts_10m_max"], daily["temperature_2m_min"]
            ):
                if snow is None and gust is None and low is None:
                    continue
                days.append({"day": day, "snowfall_cm": snow, "wind_gust_kmh": gust, "temp_min_c": low})
            out["locations"].append({**loc, "elevation_m": block.get("elevation"), "days": days})
    except Exception as exc:
        out["error"] = describe_error(exc)
    return out


# --- earthquakes ----------------------------------------------------------------------------------


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def fetch_quakes() -> dict:
    """Earthquakes M>=4 within 500 km of the mine for the past 60 days, newest first."""
    out = {"events": [], "source": "usgs", "error": None}
    try:
        start = datetime.now(timezone.utc) - timedelta(days=PAST_DAYS)
        payload = http_get(
            "https://earthquake.usgs.gov/fdsnws/event/1/query",
            {
                "format": "geojson",
                "latitude": MINE_LAT,
                "longitude": MINE_LON,
                "maxradiuskm": QUAKE_RADIUS_KM,
                "minmagnitude": QUAKE_MIN_MAGNITUDE,
                "starttime": start.strftime("%Y-%m-%dT%H:%M:%S"),
                "orderby": "time",
            },
        ).json()
        for feature in payload.get("features", []):
            props = feature.get("properties") or {}
            coords = (feature.get("geometry") or {}).get("coordinates") or []
            if props.get("mag") is None or props.get("time") is None or len(coords) < 2:
                continue
            lon, lat = float(coords[0]), float(coords[1])
            moment = datetime.fromtimestamp(props["time"] / 1000, tz=timezone.utc).replace(microsecond=0)
            out["events"].append(
                {
                    "time": moment.isoformat(),
                    "mag": float(props["mag"]),
                    "place": props.get("place") or "",
                    "lat": lat,
                    "lon": lon,
                    "distance_km": round(_distance_km(MINE_LAT, MINE_LON, lat, lon), 1),
                }
            )
    except Exception as exc:
        out["error"] = describe_error(exc)
    return out
