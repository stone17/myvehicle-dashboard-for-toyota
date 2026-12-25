"""Tests for the demo used for the README screenshots (tools/demo/create_demo.py)."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "demo" / "create_demo.py"


def run_script(*args):
    # A separate process, because the script imports the backend from the demo folder.
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


def test_creates_demo_and_can_replace_it(tmp_path):
    folder = tmp_path / "demo"
    for _ in range(2):
        result = run_script(folder, "--last-day", "2026-12-24")
        assert result.returncode == 0, result.stderr

    connection = sqlite3.connect(folder / "data" / "mytoyota.db")
    try:
        trips = connection.execute(
            "SELECT start_address, end_address, date(start_timestamp) FROM trips ORDER BY start_timestamp"
        ).fetchall()
        vins = connection.execute("SELECT DISTINCT vin FROM trips").fetchall()
        odometer = connection.execute("SELECT max(odometer) FROM readings").fetchone()[0]
    finally:
        connection.close()

    assert len(trips) > 300
    assert vins == [("DEMO0VIN000000001",)]
    assert all(previous[1] == current[0] for previous, current in zip(trips, trips[1:]))
    assert trips[-1][1].startswith("Marienplatz")
    assert trips[-1][2] == "2026-12-24"

    vehicle = json.loads((folder / "data" / "vehicle_data.json").read_text(encoding="utf-8"))["vehicles"][0]
    assert vehicle["dashboard"]["odometer"] == round(odometer)
    assert vehicle["statistics"]["daily"]["distance"] > 0


def test_refuses_existing_installation(tmp_path):
    database = tmp_path / "data" / "mytoyota.db"
    database.parent.mkdir()
    database.write_text("real trips")

    result = run_script(tmp_path)

    assert result.returncode != 0
    assert "not a demo folder" in result.stderr
    assert database.read_text() == "real trips"
