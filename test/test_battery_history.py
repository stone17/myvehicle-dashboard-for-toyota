"""The battery history: readings of parked cars, and databases from before it was stored."""

import datetime
import sqlite3
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine

from backend import database
from backend.fetcher import ToyotaFetcherService

VIN = "BATTERYVIN"


@pytest.fixture
def poll(test_db_session):
    """Runs one poll with the given dashboard values; returns the mocked trip fetch."""
    with database.SessionLocal() as db:
        db.add(database.Trip(vin=VIN, start_timestamp=datetime.datetime(2026, 12, 1, 8)))
        db.commit()

    async def run(**dashboard):
        info = {"vin": VIN, "dashboard": dashboard, "statistics": {"daily": {}, "overall": {}}}
        parser = SimpleNamespace(
            build_info_dict=AsyncMock(return_value=info), update_daily_statistics=AsyncMock()
        )
        vehicle = SimpleNamespace(vin=VIN, alias="Car", update=AsyncMock())
        with patch("backend.fetcher.VehicleParser", return_value=parser), patch(
            "backend.fetcher.TripAnalyzer"
        ) as analyzer:
            analyzer.return_value.fetch_and_process = AsyncMock()
            await ToyotaFetcherService()._process_vehicle(vehicle)
        return analyzer.return_value.fetch_and_process

    return run


def readings():
    with database.SessionLocal() as db:
        rows = db.query(database.VehicleReading).order_by(database.VehicleReading.id).all()
        return [(row.odometer, row.battery_level, row.charging_status) for row in rows]


@pytest.mark.asyncio
async def test_charging_while_parked_is_recorded_without_fetching_trips(poll):
    (await poll(odometer=100, battery_level=40, battery_range=30.5, charging_status="none")).assert_awaited_once()
    (await poll(odometer=100, battery_level=40, charging_status="charging")).assert_not_awaited()
    (await poll(odometer=100, battery_level=55, charging_status="charging")).assert_not_awaited()
    (await poll(odometer=100, battery_level=55, charging_status="charging")).assert_not_awaited()

    assert readings() == [(100, 40, "none"), (100, 40, "charging"), (100, 55, "charging")]
    with database.SessionLocal() as db:
        assert db.query(database.VehicleReading).first().battery_range == 30.5

    (await poll(odometer=110, battery_level=50, charging_status="none")).assert_awaited_once()
    assert readings()[-1] == (110, 50, "none")


@pytest.mark.asyncio
async def test_missing_battery_data_or_a_lower_odometer_adds_no_reading(poll):
    await poll(odometer=100, battery_level=40, charging_status="none")
    await poll(odometer=100, battery_level=None, charging_status=None)
    await poll(odometer=100)
    await poll(odometer=90, battery_level=41, charging_status="none")
    assert readings() == [(100, 40, "none")]


def test_existing_database_gets_the_battery_columns(tmp_path):
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE readings (id INTEGER PRIMARY KEY, vin VARCHAR, odometer FLOAT)")
        connection.execute("INSERT INTO readings VALUES (1, 'VIN', 1000)")
        connection.commit()
    engine = create_engine(f"sqlite:///{path}")
    for _ in range(2):  # Also runs at every later start.
        database._add_missing_columns(engine, database.VehicleReading)
    engine.dispose()
    with closing(sqlite3.connect(path)) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(readings)")}
        assert {"battery_level", "battery_range", "charging_status"} <= columns
        assert connection.execute("SELECT odometer, battery_level FROM readings").fetchall() == [(1000, None)]
