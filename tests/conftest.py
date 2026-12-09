"""Tests run against a real SQLite database whose name ends with _test, never against the working one."""

import os
import tempfile
from pathlib import Path

import pytest

os.environ["GOLDEN_RADAR_DB"] = str(Path(tempfile.mkdtemp(prefix="golden_radar_")) / "radar_test.sqlite")
os.environ["GOLDEN_RADAR_COLLECT"] = "0"  # no network in tests


def pytest_sessionstart(session):
    from golden_radar.settings import db_path

    if not db_path().stem.endswith("_test"):
        pytest.exit(f"refusing to run: database {db_path().name} is not a *_test database", returncode=2)
