"""HTTP API and the manager's screen (static files). No external service is needed to answer a request."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import jobs, kb as kb_module, model as model_module, views
from .db import connect
from .index import parse_time
from .kb import CATEGORIES
from .scoring import score_news
from .settings import DATA_DIR, WEB_DIR, collect_enabled, manual_enabled

UTC = timezone.utc


@asynccontextmanager
async def lifespan(app: FastAPI):
    connect().close()  # creates the schema on first start
    stop = jobs.start_background() if collect_enabled() else None
    yield
    if stop:
        stop.set()


app = FastAPI(title="Golden Radar", version="0.1.0", lifespan=lifespan)


class CheckRequest(BaseModel):
    title: str = Field(min_length=3, max_length=500)
    text: str = Field(default="", max_length=20000)
    source: str = Field(default="", max_length=100)
    published_at: str | None = None
    add: bool = False  # true: put the event into the feed and the index as a manual entry


class BatchItem(BaseModel):
    title: str = Field(min_length=3, max_length=500)
    text: str = Field(default="", max_length=20000)


class BatchRequest(BaseModel):
    items: list[BatchItem] = Field(min_length=1, max_length=1000)


def _now() -> datetime:
    return datetime.now(UTC)


@app.get("/api/health")
def health() -> dict:
    base = kb_module.load()
    conn = connect()
    try:
        news = conn.execute("SELECT COUNT(*) FROM news").fetchone()[0]
    finally:
        conn.close()
    return {"ok": True, "kb_version": base.version, "drivers": len(base.drivers), "news": news,
            "model": model_module.load() is not None, "collecting": collect_enabled()}


@app.get("/api/overview")
def overview() -> dict:
    conn = connect()
    try:
        return views.overview(conn, kb_module.load(), _now())
    finally:
        conn.close()


@app.get("/api/feed")
def feed(days: int = Query(7, ge=1, le=90), department: int | None = Query(None, ge=1, le=18),
         category: str | None = None, chain: str | None = None, q: str | None = None,
         limit: int = Query(200, ge=1, le=500)) -> dict:
    if category and category not in CATEGORIES:
        raise HTTPException(422, "unknown category")
    conn = connect()
    try:
        return views.feed(conn, kb_module.load(), _now(), days=days, department=department, category=category,
                          chain=chain, query=q, limit=limit)
    finally:
        conn.close()


@app.get("/api/events/{news_id}")
def event(news_id: int) -> dict:
    conn = connect()
    try:
        found = views.event_detail(conn, kb_module.load(), news_id, _now())
    finally:
        conn.close()
    if found is None:
        raise HTTPException(404, "event not found")
    return found


@app.post("/api/batch")
def batch(request: BatchRequest) -> dict:
    """Score a list of news at once; nothing is stored. The index is computed over this list alone."""
    return views.batch([i.model_dump() for i in request.items], kb_module.load(), model_module.load())


@app.post("/api/check")
def check(request: CheckRequest) -> dict:
    """Score any news item with the full trace of rules. This is the form the jury uses for unseen events."""
    base, model = kb_module.load(), model_module.load()
    try:
        moment = parse_time(request.published_at).astimezone(UTC) if request.published_at else _now()
    except ValueError:
        raise HTTPException(422, "published_at must be an ISO 8601 date") from None
    score = score_news(request.title, request.text, base=base, model=model)
    conn = connect()
    try:
        out = {"score": views.score_public(score, base),
               "index": views.what_if(conn, base, _now(), score, request.title), "id": None,
               "can_add": manual_enabled()}
        if request.add and not manual_enabled():
            raise HTTPException(403, "manual entries are switched off on this server")
        if request.add:
            out["id"] = jobs.add_manual(conn, request.title, request.text, request.source, moment, base, model)
        return out
    finally:
        conn.close()


@app.delete("/api/manual/{news_id}")
def remove_manual(news_id: int) -> dict:
    if not manual_enabled():
        raise HTTPException(403, "manual entries are switched off on this server")
    conn = connect()
    try:
        deleted = conn.execute("DELETE FROM news WHERE id=? AND origin='manual'", (news_id,)).rowcount
        conn.commit()
    finally:
        conn.close()
    if not deleted:
        raise HTTPException(404, "manual entry not found")
    return {"deleted": news_id}


@app.get("/api/digest")
def digest() -> dict:
    conn = connect()
    try:
        return views.digest(conn, kb_module.load(), _now())
    finally:
        conn.close()


@app.get("/api/quality")
def quality() -> dict:
    path = DATA_DIR / "reports" / "quality.json"
    if not path.exists():
        return {"available": False}
    return {"available": True, **json.loads(path.read_text(encoding="utf-8"))}


@app.get("/api/reference")
def reference() -> dict:
    """Directories the screen needs: departments, categories, chain links, drivers."""
    base = kb_module.load()
    return {
        "departments": [{"id": k, "name": v} for k, v in base.departments.items()],
        "categories": [{"key": c, "label": base.categories[c], "share": base.index["category_shares"][c]} for c in CATEGORIES],
        "chain": [{"key": k, "label": v} for k, v in base.chain.items()],
        "status": base.index["status"],
        "critical": base.index["critical"],
        "drivers": [{"id": d.id, "name": d.name, "category": d.category, "half_life": d.half_life,
                     "base": d.base, "max": d.max, "scope": d.scope} for d in base.drivers],
        "critical": base.index["critical"],
        "kb_version": base.version,
    }


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
