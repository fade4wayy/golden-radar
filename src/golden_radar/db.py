"""SQLite storage: one file, stdlib driver. Hundreds of news a day do not need a database server."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .settings import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
    id            INTEGER PRIMARY KEY,
    url           TEXT NOT NULL UNIQUE,
    source        TEXT NOT NULL,
    title         TEXT NOT NULL,
    text          TEXT NOT NULL DEFAULT '',
    published_at  TEXT NOT NULL,              -- ISO 8601, UTC
    fetched_at    TEXT NOT NULL,
    origin        TEXT NOT NULL DEFAULT 'feed',  -- feed | archive | manual
    dup_of        INTEGER REFERENCES news(id),   -- same event already seen in another feed
    n_sources     INTEGER NOT NULL DEFAULT 1,
    -- score (filled by scoring.py)
    impact        REAL,                       -- exact value, -5..+5
    tone          TEXT,
    cat_eco       INTEGER, cat_pol INTEGER, cat_soc INTEGER, cat_tech INTEGER, cat_nat INTEGER,
    lead_driver   TEXT,
    half_life     REAL,
    confidence    REAL,
    by_model      INTEGER NOT NULL DEFAULT 0,
    departments   TEXT,                       -- JSON list of department ids
    chain         TEXT,                       -- JSON list of value-chain nodes
    explanation   TEXT,
    summary       TEXT,                       -- one sentence: what the event changes and for whom
    trace         TEXT,                       -- JSON: fired rules, second opinion
    kb_version    TEXT,
    scored_at     TEXT,
    -- the article itself and what the core read in it
    body          TEXT NOT NULL DEFAULT '',   -- full text of the article (sources/articles.py)
    kind          TEXT,                       -- event | decision | report | plan | statement | guide | digest
    confirmed     INTEGER NOT NULL DEFAULT 0, -- an official body is quoted or two outlets reported it
    effects       TEXT,                       -- JSON: score and wording per department
    situation     INTEGER                     -- id of the first event of the ongoing situation this one belongs to
);
CREATE INDEX IF NOT EXISTS news_published ON news(published_at);
CREATE INDEX IF NOT EXISTS news_impact ON news(impact);

CREATE TABLE IF NOT EXISTS indicator_values (
    indicator   TEXT NOT NULL,
    day         TEXT NOT NULL,                -- YYYY-MM-DD
    value       REAL,
    score       REAL NOT NULL,                -- -5..+5
    detail      TEXT,
    fetched_at  TEXT NOT NULL,
    PRIMARY KEY (indicator, day)
);

CREATE TABLE IF NOT EXISTS source_status (
    source      TEXT PRIMARY KEY,
    kind        TEXT NOT NULL,                -- feed | indicator
    last_ok     TEXT,
    last_error  TEXT,
    fail_count  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS audits (
    news_id     INTEGER NOT NULL REFERENCES news(id) ON DELETE CASCADE,
    agent       TEXT NOT NULL,                -- skeptic | gold
    impact      REAL,
    verdict     TEXT,                         -- agree | disagree
    note        TEXT,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (news_id, agent)
);
"""


NEW_COLUMNS = {"body": "TEXT NOT NULL DEFAULT ''", "kind": "TEXT", "confirmed": "INTEGER NOT NULL DEFAULT 0",
               "effects": "TEXT", "situation": "INTEGER", "summary": "TEXT"}


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    target = Path(path) if path else db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    have = {row[1] for row in conn.execute("PRAGMA table_info(news)")}
    for column, kind in NEW_COLUMNS.items():  # a database created by an earlier version
        if column not in have:
            conn.execute(f"ALTER TABLE news ADD COLUMN {column} {kind}")
    return conn
