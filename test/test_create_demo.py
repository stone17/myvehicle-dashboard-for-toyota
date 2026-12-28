"""Tests for the demo generator (tools/demo/create_demo.py)."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "demo" / "create_demo.py"


def run_script(*args, extra_env=None):
    # A separate process, because the script imports the backend from the demo folder.
    env = {**os.environ, **(extra_env or {})}
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, env=env)


def test_creates_demo_and_can_replace_it(tmp_path):
    folder = tmp_path / "demo"
    other_data = tmp_path / "other_app_data"
    other_data.mkdir()
    for _ in range(2):
        # Even if APP_DATA_DIR is set in the caller's shell, create_demo must only write inside folder/data.
        result = run_script(folder, "--last-day", "2026-12-24", extra_env={"APP_DATA_DIR": str(other_data)})
        assert result.returncode == 0, result.stderr

    assert list(other_data.iterdir()) == []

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


@pytest.mark.parametrize(
    "flag, expected_vin, is_hybrid",
    [
        ("--phev", "DEMO0VIN000000002", True),
        ("--bev", "DEMO0VIN000000003", False),
    ],
)
def test_phev_and_bev_profiles_populate_ev_telemetry_and_readings(tmp_path, flag, expected_vin, is_hybrid):
    folder = tmp_path / f"demo_{flag.lstrip('-')}"
    result = run_script(folder, flag, "--last-day", "2026-12-24")
    assert result.returncode == 0, result.stderr

    connection = sqlite3.connect(folder / "data" / "mytoyota.db")
    try:
        consumptions = [
            row[0] for row in connection.execute("SELECT fuel_consumption_l_100km FROM trips").fetchall()
        ]
        ev_distances = [row[0] for row in connection.execute("SELECT ev_distance_km FROM trips").fetchall()]
        charging_readings = connection.execute(
            "SELECT count(*) FROM readings WHERE battery_level IS NOT NULL AND charging_status = 'charging'"
        ).fetchone()[0]
    finally:
        connection.close()

    assert len(consumptions) > 300
    assert charging_readings > 0

    vehicle = json.loads((folder / "data" / "vehicle_data.json").read_text(encoding="utf-8"))["vehicles"][0]
    assert vehicle["vin"] == expected_vin
    assert vehicle["is_hybrid"] is is_hybrid
    assert vehicle["dashboard"]["battery_level"] > 0
    assert vehicle["dashboard"]["charging_status"] == "charging"
    assert vehicle["dashboard"]["charge_minutes_remaining"] > 0

    if flag == "--phev":
        # PHEV generates both pure-EV trips (0.0 L/100km) and mixed petrol trips (> 0.0 L/100km).
        assert any(c == 0.0 for c in consumptions)
        assert any(c and c > 0.0 for c in consumptions)
        assert all(d is not None and d >= 0.0 for d in ev_distances)
        assert vehicle["dashboard"]["fuel_level"] > 0
    else:
        # BEV matches real Toyota bZ4X payloads: 0.0 fuel, None ev_distance_km (no hybrid HDC block), None fuel_level.
        assert all(c == 0.0 for c in consumptions)
        assert all(d is None for d in ev_distances)
        assert vehicle["dashboard"]["fuel_level"] is None


def test_all_profile_seeds_all_three_powertrains(tmp_path):
    folder = tmp_path / "demo_all"
    result = run_script(folder, "--all", "--last-day", "2026-12-24")
    assert result.returncode == 0, result.stderr

    vehicles = json.loads((folder / "data" / "vehicle_data.json").read_text(encoding="utf-8"))["vehicles"]
    assert [v["vin"] for v in vehicles] == [
        "DEMO0VIN000000001",
        "DEMO0VIN000000002",
        "DEMO0VIN000000003",
    ]


def test_refuses_existing_installation(tmp_path):
    database = tmp_path / "data" / "mytoyota.db"
    database.parent.mkdir()
    database.write_text("real trips")

    result = run_script(tmp_path)

    assert result.returncode != 0
    assert "not a demo folder" in result.stderr
    assert database.read_text() == "real trips"
