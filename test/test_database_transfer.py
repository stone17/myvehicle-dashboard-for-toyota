"""Export and import of the whole database, through the API and against real SQLite files."""

import datetime
import os
import sqlite3
import time
from contextlib import closing
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import database, database_transfer as transfer_module
from backend.database_transfer import database_transfer

VIN = "VIN1"
HEADERS = {"Content-Type": "application/octet-stream"}


@pytest.fixture
def live_db(test_data_dir):
    """A file database like in production (test_db_session is in memory)."""
    engine = create_engine(f"sqlite:///{test_data_dir / 'mytoyota.db'}", connect_args={"check_same_thread": False})
    with patch("backend.database.engine", engine), patch("backend.database.SessionLocal", sessionmaker(bind=engine)):
        database.db_manager.init_db()
        yield test_data_dir / "mytoyota.db"
    engine.dispose()


def add_trips(count, start_day=1):
    with closing(database.SessionLocal()) as db:
        for day in range(start_day, start_day + count):
            db.add(database.Trip(vin=VIN, start_timestamp=datetime.datetime(2026, 1, day), distance_km=day, countries=["DE"]))
        db.add(database.VehicleReading(vin=VIN, odometer=1000))
        db.commit()


def trip_days():
    with closing(database.SessionLocal()) as db:
        return [trip.start_timestamp.day for trip in db.query(database.Trip).order_by(database.Trip.start_timestamp)]


def make_file(path, *statements):
    with closing(sqlite3.connect(path)) as connection:
        for statement in statements:
            connection.execute(statement)
        connection.commit()
    return path.read_bytes()


def leftovers(data_dir):
    return list(data_dir.glob("db_transfer_*"))


async def upload(client, content, **kwargs):
    return await client.post("/api/database/import", content=content, headers=kwargs.get("headers", HEADERS))


# --- Round trip --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_export_and_import_restore_the_database(client, live_db, tmp_path):
    add_trips(3)
    exported = await client.get("/api/database/export")
    assert exported.status_code == 200
    assert 'filename="toyota_dashboard_' in exported.headers["content-disposition"]
    copy = tmp_path / "copy.db"
    copy.write_bytes(exported.content)
    with closing(sqlite3.connect(copy)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM trips").fetchone() == (3,)

    with closing(database.SessionLocal()) as db:
        db.query(database.Trip).delete()
        db.commit()
    add_trips(1, start_day=20)
    response = await upload(client, exported.content)

    assert response.status_code == 200 and response.json() == {"trips": 3, "readings": 1}
    assert trip_days() == [1, 2, 3]
    add_trips(1, start_day=9)  # The dashboard can keep writing.
    assert trip_days() == [1, 2, 3, 9]
    with closing(sqlite3.connect(live_db.parent / "before_import.db")) as connection:
        assert connection.execute("SELECT COUNT(*) FROM trips").fetchone() == (1,)
    assert leftovers(live_db.parent) == []


@pytest.mark.asyncio
async def test_import_works_while_other_connections_are_open(client, live_db):
    add_trips(2)
    content = (await client.get("/api/database/export")).content
    with closing(database.SessionLocal()) as other:
        other.query(database.Trip).delete()
        other.commit()
        assert (await upload(client, content)).status_code == 200
        assert other.query(database.Trip).count() == 2


@pytest.mark.asyncio
async def test_database_of_an_older_version_is_upgraded(client, live_db, tmp_path):
    old = make_file(
        tmp_path / "old.db",
        "CREATE TABLE trips (id INTEGER PRIMARY KEY, vin VARCHAR, start_timestamp DATETIME, distance_km FLOAT)",
        "CREATE TABLE readings (id INTEGER PRIMARY KEY, timestamp DATETIME, vin VARCHAR, odometer FLOAT,"
        " fuel_level FLOAT, total_range FLOAT, daily_distance FLOAT, daily_fuel_consumed FLOAT)",
        "INSERT INTO trips VALUES (1, 'VIN1', '2026-01-05 00:00:00.000000', 5)",
    )
    assert (await upload(client, old)).json() == {"trips": 1, "readings": 0}
    with closing(database.SessionLocal()) as db:
        assert db.query(database.Trip).one().outside_temp_c is None
        assert db.query(database.ServiceHistory).count() == 0


# --- Refused files -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unusable_files_change_nothing(client, live_db, tmp_path):
    empty = (await client.get("/api/database/export")).content
    add_trips(4)
    good = (await client.get("/api/database/export")).content
    copy = tmp_path / "trigger.db"
    copy.write_bytes(good)
    with_trigger = make_file(copy, "CREATE TRIGGER evil AFTER INSERT ON trips BEGIN DELETE FROM trips; END")
    cases = {
        b"": "not an SQLite database",
        b"id;distance\n1;5\n": "not an SQLite database",
        good[: len(good) // 2]: "",
        empty: "no trips and no readings",
        with_trigger: "unexpected trigger 'evil'",
        make_file(tmp_path / "other.db", "CREATE TABLE songs (id INTEGER)"): "'trips' is missing",
        make_file(tmp_path / "wrong.db", "CREATE TABLE trips (id INTEGER)"): "'trips' lacks start_timestamp, vin",
    }
    for content, message in cases.items():
        response = await upload(client, content)
        assert response.status_code == 400 and message in response.json()["detail"], response.text
    assert trip_days() == [1, 2, 3, 4]
    assert leftovers(live_db.parent) == [] and not (live_db.parent / "before_import.db").exists()


@pytest.mark.asyncio
async def test_too_large_upload_is_refused(client, live_db, monkeypatch):
    from backend.routers import database_transfer as router_module

    add_trips(1)
    content = (await client.get("/api/database/export")).content
    monkeypatch.setattr(router_module, "MAX_UPLOAD_BYTES", 1000)
    assert (await upload(client, content)).status_code == 413
    assert trip_days() == [1] and leftovers(live_db.parent) == []


@pytest.mark.asyncio
async def test_locked_database_is_reported_and_kept(client, live_db, monkeypatch):
    add_trips(2)
    content = (await client.get("/api/database/export")).content
    add_trips(1, start_day=5)
    monkeypatch.setattr(transfer_module, "LOCK_TIMEOUT_SECONDS", 0)
    with closing(sqlite3.connect(live_db)) as writer:
        writer.execute("BEGIN IMMEDIATE")  # Reading still works, so only the import itself is blocked.
        response = await upload(client, content)
        writer.rollback()
    assert response.status_code == 503 and "busy" in response.json()["detail"]
    assert trip_days() == [1, 2, 5]


def test_old_leftovers_are_deleted(live_db):
    old, recent = live_db.parent / "db_transfer_old.db", live_db.parent / "db_transfer_new.db"
    old.touch(), recent.touch()
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    database_transfer.export().unlink()
    assert leftovers(live_db.parent) == [recent]


# --- Access ------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_only_full_access_accounts_may_transfer(viewer_client, unauth_client, live_db):
    add_trips(1)
    for client, status in ((viewer_client, 403), (unauth_client, 401)):
        assert (await client.get("/api/database/export")).status_code == status
        assert (await upload(client, b"x")).status_code == status


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"Content-Type": "text/plain"}, {"Content-Type": "multipart/form-data"}])
async def test_other_websites_cannot_import_without_a_login_wall(unauth_client, live_db, monkeypatch, headers):
    """These requests need no CORS preflight, so any website could send them."""
    monkeypatch.setenv("ALLOW_UNSECURE", "true")
    add_trips(1)
    content = (await unauth_client.get("/api/database/export")).content
    assert (await upload(unauth_client, content, headers=headers)).status_code == 415
    assert (await upload(unauth_client, content)).status_code == 200
