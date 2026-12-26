"""Export and import of the whole database, through the API and against real SQLite files."""

import datetime
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import pytest_asyncio
from sqlalchemy.orm import sessionmaker

from backend import database, database_transfer as transfer_module
from backend.cache_manager import vehicle_cache
from backend.config import config_manager
from backend.database_copies import database_copies
from backend.database_transfer import database_transfer
from backend.fetcher import fetcher_service
from backend.main import app
from backend.mqtt_insights import InsightFormatter, NewTripTracker

VIN = "VIN1"
HEADERS = {"Content-Type": "application/octet-stream"}


@pytest.fixture
def live_db(test_data_dir):
    """A file database like in production (test_db_session is in memory)."""
    engine = database.create_sqlite_engine(f"sqlite:///{test_data_dir / 'mytoyota.db'}")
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


async def saved_copies(client):
    return (await client.get("/api/database/copies")).json()["copies"]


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

    assert response.status_code == 200 and response.json() == {"trips": 3, "readings": 1, "service_records": 0}
    assert trip_days() == [1, 2, 3]
    add_trips(1, start_day=9)  # The dashboard can keep writing.
    assert trip_days() == [1, 2, 3, 9]
    assert [copy["trips"] for copy in await saved_copies(client)] == [1]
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
    assert (await upload(client, old)).json() == {"trips": 1, "readings": 0, "service_records": 0}
    with closing(database.SessionLocal()) as db:
        assert db.query(database.Trip).one().outside_temp_c is None
        assert db.query(database.ServiceHistory).count() == 0


@pytest.mark.asyncio
async def test_wal_file_and_statistics_tables_are_accepted(client, live_db, tmp_path):
    """The journal mode is stored in the file, but must not become the one of the live database."""
    add_trips(2)
    path = tmp_path / "wal.db"
    path.write_bytes((await client.get("/api/database/export")).content)
    content = make_file(path, "ANALYZE", "PRAGMA journal_mode=WAL")
    assert content[18] == 2  # The file really asks for WAL.

    assert (await upload(client, content)).status_code == 200
    with closing(sqlite3.connect(live_db)) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    assert leftovers(live_db.parent) == [] and trip_days() == [1, 2]


def test_connections_do_not_trust_the_schema(live_db):
    with database.engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA trusted_schema").scalar() == 0


# --- Saved copies ------------------------------------------------------------------------------


@pytest_asyncio.fixture
async def exports(client, live_db):
    """Exports with 1, 2, 3... trips; the live database holds the last one."""
    files = []
    for day in range(1, 6):
        add_trips(1, start_day=day)
        files.append((await client.get("/api/database/export")).content)
    return files


@pytest.mark.asyncio
async def test_newest_copies_are_kept(client, live_db, exports, monkeypatch):
    monkeypatch.setitem(config_manager.settings, "database", {"copies_to_keep": 2})
    for content in exports[:3]:
        assert (await upload(client, content)).status_code == 200
    status = (await client.get("/api/database/copies")).json()
    assert [copy["trips"] for copy in status["copies"]] == [2, 1]  # The one with 5 trips was the oldest.
    assert status["size_bytes"] == live_db.stat().st_size
    assert all(copy["size_bytes"] > 0 and copy["saved_at"].endswith("+00:00") for copy in status["copies"])


@pytest.mark.asyncio
async def test_restore_swaps_and_can_be_undone(client, live_db, exports, monkeypatch):
    monkeypatch.setitem(config_manager.settings, "database", {"copies_to_keep": 2})
    await upload(client, exports[0])
    await upload(client, exports[1])
    assert [copy["trips"] for copy in await saved_copies(client)] == [1, 5]

    for expected_live, expected_copies in ((5, [2, 1]), (2, [5, 1])):
        copy = next(copy for copy in await saved_copies(client) if copy["trips"] == expected_live)
        response = await client.put(f"/api/database/copies/{copy['name']}/restore")
        assert response.status_code == 200 and response.json()["trips"] == expected_live
        assert len(trip_days()) == expected_live
        assert [copy["trips"] for copy in await saved_copies(client)] == expected_copies


@pytest.mark.asyncio
async def test_copy_with_an_additional_table_can_be_restored(client, live_db, exports):
    """A file with such a table is refused, but the user's own database must always come back."""
    make_file(live_db, "CREATE TABLE notes (id INTEGER)")
    await upload(client, exports[0])
    (copy,) = await saved_copies(client)
    assert (await client.put(f"/api/database/copies/{copy['name']}/restore")).status_code == 200
    assert len(trip_days()) == 5


@pytest.mark.asyncio
async def test_no_copy_of_an_empty_database(client, live_db, exports):
    with closing(database.SessionLocal()) as db:
        db.query(database.Trip).delete()
        db.query(database.VehicleReading).delete()
        db.commit()
    assert (await upload(client, exports[0])).status_code == 200
    assert await saved_copies(client) == []


@pytest.mark.asyncio
async def test_copy_can_be_deleted_but_no_other_file(client, live_db, exports):
    await upload(client, exports[0])
    (copy,) = await saved_copies(client)
    foreign = live_db.parent / "database_copies" / "mine.db"
    foreign.write_bytes(b"x")
    for name in ("mine", "..%2Fmytoyota", "2026-01-01_00-00-00-000000"):
        assert (await client.delete(f"/api/database/copies/{name}")).status_code == 404
        assert (await client.put(f"/api/database/copies/{name}/restore")).status_code in (404, 405)
    assert (await client.delete(f"/api/database/copies/{copy['name']}")).status_code == 200
    assert await saved_copies(client) == [] and foreign.exists() and live_db.exists()


@pytest.mark.asyncio
async def test_unusable_result_goes_back_to_the_previous_database(client, live_db, exports, tmp_path):
    """The file passes all checks, but the dashboard cannot read its dates."""
    path = tmp_path / "bad.db"
    path.write_bytes(exports[0])
    bad = make_file(path, "UPDATE trips SET start_timestamp = 'yesterday'")
    response = await upload(client, bad)
    assert response.status_code == 400 and "previous one was kept" in response.json()["detail"]
    assert trip_days() == [1, 2, 3, 4, 5] and await saved_copies(client) == []


@pytest.mark.asyncio
async def test_copy_stays_if_going_back_fails(client, live_db, exports, monkeypatch):
    write_live, calls = database_transfer._write_live, []

    def fail_second_time(path):
        calls.append(path)
        if len(calls) == 2:
            raise OSError("disk full")
        write_live(path)

    def fail():
        raise ValueError("upgrade failed")

    monkeypatch.setattr(database_transfer, "_write_live", fail_second_time)
    monkeypatch.setattr(database_transfer, "_upgrade_live", fail)
    response = await upload(client, exports[0])
    assert response.status_code == 500 and "Restore the newest saved copy" in response.json()["detail"]
    assert [copy["trips"] for copy in await saved_copies(client)] == [5]


def test_overview_waits_for_a_running_import(live_db):
    """Otherwise it could list a copy that the import is about to delete."""
    with ThreadPoolExecutor() as pool:
        with database_transfer._lock:
            overview = pool.submit(database_transfer.overview)
            with pytest.raises(TimeoutError):
                overview.result(timeout=0.2)
        assert overview.result(timeout=10)["copies"] == []


@pytest.mark.parametrize("value, expected", [(None, 3), ("x", 3), (0, 1), ("5", 5), (99, 10)])
def test_copies_to_keep_is_limited(test_data_dir, monkeypatch, value, expected):
    monkeypatch.setitem(config_manager.settings, "database", {"copies_to_keep": value})
    assert database_copies.copies_to_keep() == expected


# --- What follows an import --------------------------------------------------------------------


SERVICE = {"service_history_id": "s1", "service_date": "2026-01-10", "mileage": 15000}


@pytest.mark.asyncio
async def test_imported_vehicle_is_listed_before_the_first_poll(client, live_db):
    add_trips(2)
    database.insert_service_history(VIN, [SERVICE])
    assert not (live_db.parent / "vehicle_data.json").exists()

    (vehicle,) = (await client.get("/api/vehicles")).json()
    assert (vehicle["vin"], vehicle["alias"], vehicle["last_updated"]) == (VIN, VIN, "Never")
    assert vehicle["statistics"]["overall"]["total_distance_km"] == 3
    assert vehicle["service_history"][0]["service_history_id"] == "s1"


@pytest.mark.asyncio
async def test_vehicle_with_live_data_is_listed_once_and_first(client, live_db):
    add_trips(1)
    database.insert_service_history("AAA", [SERVICE])  # Sorts before the vehicle with live data.
    await vehicle_cache.write_vehicles([{"vin": VIN, "alias": "Yaris"}], "2026-01-11T10:00:00")

    vehicles = (await client.get("/api/vehicles")).json()
    assert [(v["vin"], v["alias"]) for v in vehicles] == [(VIN, "Yaris"), ("AAA", "AAA")]
    assert vehicles[0]["last_updated"].startswith("2026-01-11") and vehicles[1]["last_updated"] == "Never"


@pytest.mark.asyncio
async def test_service_history_alone_can_be_imported_and_replaces_the_cached_one(client, live_db):
    database.insert_service_history(VIN, [SERVICE])
    content = (await client.get("/api/database/export")).content
    old = {"service_history_id": "old", "service_date": "2025-01-10"}
    await vehicle_cache.write_vehicles([{"vin": VIN, "alias": "Yaris", "service_history": [old]}], None)
    fetcher_service._service_history_refreshed[VIN] = datetime.datetime.max

    assert (await upload(client, content)).json() == {"trips": 0, "readings": 0, "service_records": 1}
    (vehicle,) = (await client.get("/api/vehicles")).json()
    assert [entry["service_history_id"] for entry in vehicle["service_history"]] == ["s1"]
    assert vehicle["alias"] == "Yaris"
    assert fetcher_service._service_history_due(VIN)


@pytest.mark.asyncio
@pytest.mark.parametrize("running", [True, False])
async def test_imported_trips_are_not_announced(client, live_db, monkeypatch, running):
    add_trips(5)
    content = (await client.get("/api/database/export")).content
    with closing(database.SessionLocal()) as db:
        db.query(database.Trip).filter(database.Trip.start_timestamp > datetime.datetime(2026, 1, 2)).delete()
        db.commit()
    tracker, sent = NewTripTracker(), []

    def announce():
        tracker.announce(VIN, InsightFormatter("metric"), lambda message: sent.append(message) or True)

    announce()  # The first run only stores the position.
    if running:
        monkeypatch.setattr(app.state, "mqtt_handler", SimpleNamespace(trip_tracker=tracker), raising=False)
    assert (await upload(client, content)).status_code == 200
    announce()
    assert sent == []
    add_trips(1, start_day=6)
    announce()
    assert len(sent) == 1


# --- Refused files -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unusable_files_change_nothing(client, live_db, tmp_path):
    empty = (await client.get("/api/database/export")).content
    add_trips(4)
    good = (await client.get("/api/database/export")).content

    def altered(statement):
        copy = tmp_path / "altered.db"
        copy.write_bytes(good)
        return make_file(copy, statement)

    cases = {
        b"": "not an SQLite database",
        b"id;distance\n1;5\n": "not an SQLite database",
        good[: len(good) // 2]: "",
        empty: "no trips, readings or service records",
        altered("CREATE TRIGGER evil AFTER INSERT ON trips BEGIN DELETE FROM trips; END"): "unexpected trigger 'evil'",
        altered("CREATE VIEW evil AS SELECT * FROM trips"): "unexpected view 'evil'",
        altered("CREATE VIRTUAL TABLE evil USING fts5(text)"): "unexpected virtual table 'evil'",
        altered("CREATE TABLE songs (id INTEGER)"): "unexpected table 'songs'",
        make_file(tmp_path / "blank.db", "CREATE TABLE trips (id INTEGER)", "DROP TABLE trips"): "'trips' is missing",
        make_file(tmp_path / "wrong.db", "CREATE TABLE trips (id INTEGER)"): "'trips' lacks start_timestamp, vin",
    }
    for content, message in cases.items():
        response = await upload(client, content)
        assert response.status_code == 400 and message in response.json()["detail"], response.text
    assert trip_days() == [1, 2, 3, 4]
    assert leftovers(live_db.parent) == [] and await saved_copies(client) == []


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
    assert trip_days() == [1, 2, 5] and await saved_copies(client) == []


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
        assert (await client.get("/api/database/copies")).status_code == status
        assert (await client.put("/api/database/copies/x/restore")).status_code == status
        assert (await client.delete("/api/database/copies/x")).status_code == status


@pytest.mark.asyncio
@pytest.mark.parametrize("headers", [{}, {"Content-Type": "text/plain"}, {"Content-Type": "multipart/form-data"}])
async def test_other_websites_cannot_import_without_a_login_wall(unauth_client, live_db, monkeypatch, headers):
    """These requests need no CORS preflight, so any website could send them."""
    monkeypatch.setenv("ALLOW_UNSECURE", "true")
    add_trips(1)
    content = (await unauth_client.get("/api/database/export")).content
    assert (await upload(unauth_client, content, headers=headers)).status_code == 415
    assert (await upload(unauth_client, content)).status_code == 200
