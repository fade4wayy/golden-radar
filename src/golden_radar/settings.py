"""Paths and environment. Everything lives inside the repository so the system runs offline."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(os.environ.get("GOLDEN_RADAR_CONFIG", ROOT / "config"))
DATA_DIR = Path(os.environ.get("GOLDEN_RADAR_DATA", ROOT / "data"))
WEB_DIR = Path(__file__).resolve().parent / "web"

# Generic client name: no project or personal details go to outside services.
USER_AGENT = "Mozilla/5.0 (compatible; news-monitor/0.1)"


def db_path() -> Path:
    return Path(os.environ.get("GOLDEN_RADAR_DB", DATA_DIR / "radar.sqlite"))


def manual_enabled() -> bool:
    """On a public demo visitors check news but do not add them to the feed and the index (GOLDEN_RADAR_MANUAL=0)."""
    return os.environ.get("GOLDEN_RADAR_MANUAL", "1") != "0"


def collect_enabled() -> bool:
    """Background collection can be switched off (tests, offline demo)."""
    return os.environ.get("GOLDEN_RADAR_COLLECT", "1") != "0"
