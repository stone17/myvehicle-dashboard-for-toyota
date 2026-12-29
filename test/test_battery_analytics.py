"""Battery use per trip, charging sessions, the drive mode filter and faster polling while charging."""

import csv
import datetime
import io
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from backend import database
from backend.analytics import AnalyticsService
from backend.battery_analytics import BatteryAnalyticsService, BatteryConfig, TripBatteryMatcher, summarize_usage
from backend.config import config_manager
from backend.polling_service import PollingService
from backend.units import UnitConverter

VIN = "BATTERYVIN"
CAPACITY_KWH = 50.0
DAY = datetime.datetime(2026, 6, 10)
JS_DIR = Path(__file__).resolve().parent.parent / "frontend" / "static" / "js"


def at(time, day=0):
    """'08:30' on the test day (UTC), or the given number of days later."""
    hours, minutes = map(int, time.split(":"))
    return DAY + datetime.timedelta(days=day, hours=hours, minutes=minutes)


def trip(trip_id, start, end, distance_km=10.0, fuel=0.0, day=0, vin=VIN, **values):
    return database.Trip(
        id=trip_id, vin=vin, start_timestamp=at(start, day), end_timestamp=at(end, day),
        distance_km=distance_km, fuel_consumption_l_100km=fuel, **values,
    )


def reading(time, level, odometer, status="none", day=0, vin=VIN, **values):
    return database.VehicleReading(
        vin=vin, timestamp=at(time, day), battery_level=level, odometer=odometer, charging_status=status, **values
    )


def store(*rows):
    with database.SessionLocal() as db:
        db.add_all(rows)
        db.commit()


@pytest.fixture
def capacity(test_db_session):
    with patch.dict(config_manager.settings, {"battery": {"vehicles": {VIN: {"capacity_kwh": CAPACITY_KWH}}}}):
        yield


def match(trip_ids=None):
    with database.SessionLocal() as db:
        query = db.query(database.Trip)
        if trip_ids is not None:
            query = query.filter(database.Trip.id.in_(trip_ids))
        return TripBatteryMatcher(config_manager).match(db, query.all())


def battery(vin=VIN, **dates):
    with database.SessionLocal() as db:
        return BatteryAnalyticsService(config_manager).build(db, vin, **dates)


def dataset(vin=VIN, **filters):
    with database.SessionLocal() as db:
        return AnalyticsService(config_manager).build_dataset(db, vin, **filters)


# --- Matching readings to trips ------------------------------------------------


def test_single_trip_gets_percent_and_kwh(capacity):
    store(reading("07:50", 80, 1000), trip(1, "08:00", "08:30", 20.0), reading("08:40", 72, 1020))
    assert match().by_trip == {
        1: {
            "battery_start_pct": 80.0,
            "battery_end_pct": 72.0,
            "battery_used_pct": 8.0,
            "battery_consumption_pct_100km": 40.0,
            "battery_kwh": 4.0,
            "battery_consumption_kwh_100km": 20.0,
        }
    }


def test_without_a_capacity_only_percent_is_known(test_db_session):
    store(reading("07:50", 80, 1000), trip(1, "08:00", "08:30", 20.0), reading("08:40", 72, 1020))
    fields = match().fields(1)
    assert fields["battery_used_pct"] == 8.0 and fields["battery_consumption_pct_100km"] == 40.0
    assert fields["battery_kwh"] is None and fields["battery_consumption_kwh_100km"] is None


@pytest.mark.parametrize("value", [None, "abc", 0, -5, float("nan")])
def test_unusable_capacity_is_ignored(test_data_dir, value):
    with patch.dict(config_manager.settings, {"battery": {"vehicles": {VIN: {"capacity_kwh": value}}}}):
        assert BatteryConfig().capacity_kwh(VIN) is None


def test_trips_without_surrounding_readings_have_no_values(capacity):
    store(trip(1, "08:00", "08:30"), reading("08:40", 72, 1020), trip(2, "10:00", "10:30"))
    matches = match()
    assert matches.by_trip == {} and matches.intervals == []
    assert set(matches.fields(1).values()) == {None}


def test_several_trips_between_readings_are_only_summed_up(capacity):
    store(
        reading("07:50", 80, 1000),
        trip(1, "08:00", "08:30", 20.0), trip(2, "09:00", "09:30", 30.0),
        reading("09:40", 60, 1050),
    )
    matches = match()
    assert matches.by_trip == {}
    assert matches.intervals == [
        {
            "date": "2026-06-10", "vin": VIN, "distance_km": 50.0,
            "battery_used_pct": 20.0, "battery_kwh": 10.0, "pure_ev": True,
        }
    ]

    data = dataset()
    assert all(t["battery_used_pct"] is None and t["battery_kwh"] is None for t in data["trips"])
    day = next(d for d in data["daily"] if d["date"] == "2026-06-10")
    assert (day["battery_used_pct"], day["battery_kwh"]) == (20.0, 10.0)
    assert (day["battery_consumption_pct_100km"], day["battery_consumption_kwh_100km"]) == (40.0, 20.0)
    summary = data["summary"]
    assert summary["has_battery_data"] is True and summary["has_kwh_data"] is True
    assert (summary["total_battery_used_pct"], summary["total_battery_kwh"]) == (20.0, 10.0)
    assert summary["weighted_battery_consumption_kwh_100km"] == 20.0
    assert summary["implied_full_ev_range_km"] == pytest.approx(250.0)


def test_a_filtered_out_trip_is_not_charged_to_its_neighbour(capacity):
    store(
        reading("07:50", 80, 1000),
        trip(1, "08:00", "08:30", 20.0), trip(2, "09:00", "09:30", 21.0),
        reading("09:40", 60, 1041),
    )
    matches = match([1])
    assert matches.by_trip == {} and matches.intervals == []


def test_trips_of_two_days_between_readings_belong_to_neither_day(capacity):
    store(
        reading("07:50", 80, 1000),
        trip(1, "08:00", "08:30", 20.0), trip(2, "08:00", "08:30", 20.0, day=1),
        reading("09:40", 60, 1040, day=1),
    )
    matches = match()
    assert matches.by_trip == {} and matches.intervals == []


@pytest.mark.parametrize(
    "distance_km, odometer, matches_trip",
    [
        (1.4, 1002, True),  # Whole km: up to 2 km of rounding.
        (3.0, 1006, False),
        (50.0, 1058, True),  # Up to 20 % on longer trips.
        (50.0, 1065, False),  # A trip is missing.
        (50.0, 995, False),
        (50.0, None, True),
    ],
)
def test_odometer_tolerance(capacity, distance_km, odometer, matches_trip):
    store(reading("07:50", 80, 1000), trip(1, "08:00", "08:30", distance_km), reading("08:40", 70, odometer))
    assert (1 in match().by_trip) is matches_trip


@pytest.mark.parametrize(
    "before, after, matches_trip",
    [
        (("07:50", 100, "chargeComplete"), ("08:40", 90, "none"), True),
        (("07:58", 80, "charging"), ("08:40", 70, "none"), True),  # Unplugged right before departure.
        (("06:00", 80, "charging"), ("08:40", 78, "none"), False),  # Kept charging until departure.
        (("07:50", 80, "none"), ("08:33", 70, "charging"), True),  # Plugged in right after arrival.
        (("07:50", 80, "none"), ("09:30", 75, "charging"), False),
        (("07:50", 80, "none"), ("12:00", 80, "chargeComplete"), False),
        (("07:50", 80, "none"), ("08:40", 85, "none"), False),  # Level rose.
        (("07:50", 80, "none"), ("08:40", 80, "none"), True),  # Used less than 1 %.
    ],
)
def test_readings_that_may_hide_a_charge_are_rejected(capacity, before, after, matches_trip):
    (time_a, level_a, status_a), (time_b, level_b, status_b) = before, after
    store(
        reading(time_a, level_a, 1000, status_a), trip(1, "08:00", "08:30", 20.0),
        reading(time_b, level_b, 1020, status_b),
    )
    fields = match().fields(1)
    assert fields["battery_used_pct"] == (level_a - level_b if matches_trip else None)


def test_a_reading_during_a_trip_leaves_the_trip_out(capacity):
    store(
        reading("07:50", 80, 1000), trip(1, "08:00", "09:00", 60.0),
        reading("08:30", 70, 1030), reading("09:10", 60, 1060),
    )
    assert match().by_trip == {}


def test_clocks_may_differ_by_three_minutes(capacity):
    store(reading("08:02", 80, 1000), trip(1, "08:00", "08:30", 20.0), reading("08:28", 72, 1020))
    assert match().fields(1)["battery_used_pct"] == 8.0


def test_readings_outside_the_filtered_dates_are_used(capacity):
    store(
        reading("20:00", 80, 1000, day=-1), trip(1, "08:00", "08:30", 20.0), reading("07:00", 72, 1020, day=1),
        trip(2, "08:00", "08:30", 20.0, day=1), reading("08:40", 60, 1040, day=1),
    )
    data = dataset(start_date="2026-06-10", end_date="2026-06-10")
    assert [t["battery_used_pct"] for t in data["trips"]] == [8.0]
    assert data["summary"]["total_battery_kwh"] == 4.0


def test_vehicles_are_matched_separately(capacity):
    store(
        reading("07:50", 80, 1000), trip(1, "08:00", "08:30", 20.0), reading("08:40", 72, 1020),
        reading("07:55", 50, 5000, vin="OTHER"), trip(2, "08:00", "08:30", 20.0, vin="OTHER"),
        reading("08:35", 40, 5020, vin="OTHER"),
    )
    matches = match()
    assert (matches.fields(1)["battery_used_pct"], matches.fields(1)["battery_kwh"]) == (8.0, 4.0)
    assert (matches.fields(2)["battery_used_pct"], matches.fields(2)["battery_kwh"]) == (10.0, None)


def test_rates_only_count_the_matched_distance():
    usage = summarize_usage([
        {"distance_km": 20.0, "battery_used_pct": 8.0, "battery_kwh": 4.0},
        {"distance_km": 80.0, "battery_used_pct": None, "battery_kwh": None},
        {"distance_km": 20.0, "battery_used_pct": 4.0, "battery_kwh": None},
    ])
    assert usage == {
        "battery_used_pct": 12.0, "battery_kwh": 4.0,
        "battery_consumption_pct_100km": 30.0, "battery_consumption_kwh_100km": 20.0,
        "battery_matched_distance_km": 40.0, "battery_kwh_distance_km": 20.0,
    }
    empty = summarize_usage([])
    assert empty.pop("battery_matched_distance_km") == 0
    assert empty.pop("battery_kwh_distance_km") == 0
    assert set(empty.values()) == {None}


def test_idle_days_only_get_zeros_with_battery_data(capacity):
    store(trip(1, "08:00", "08:30", 20.0, fuel=5.0), trip(2, "08:00", "08:30", 20.0, fuel=5.0, day=2))
    data = dataset()
    assert all(d["battery_used_pct"] is None and d["battery_kwh"] is None for d in data["daily"])
    assert data["summary"]["has_battery_data"] is False and data["summary"]["has_fuel_data"] is True
    assert data["summary"]["total_battery_used_pct"] is None
    assert data["summary"]["implied_full_ev_range_km"] is None

    store(reading("07:50", 80, 1000), reading("08:40", 72, 1020))
    by_date = {d["date"]: d for d in dataset()["daily"]}
    assert (by_date["2026-06-11"]["battery_used_pct"], by_date["2026-06-11"]["battery_kwh"]) == (0.0, 0.0)
    assert by_date["2026-06-11"]["battery_consumption_kwh_100km"] is None
    assert by_date["2026-06-12"]["battery_used_pct"] is None  # Driven, but not matched.


def test_full_range_needs_trips_without_fuel_and_enough_use(capacity):
    store(
        reading("07:50", 80, 1000), trip(1, "08:00", "08:30", 20.0, fuel=3.0), reading("08:40", 60, 1020),
        trip(2, "09:00", "09:30", 12.0), reading("09:40", 56, 1032),
    )
    summary = dataset()["summary"]
    assert summary["pure_ev_trip_count"] == 1
    assert summary["implied_full_ev_range_km"] is None  # Only 4 % used without fuel.

    store(trip(3, "10:00", "10:30", 18.0), reading("10:40", 50, 1050))
    assert dataset()["summary"]["implied_full_ev_range_km"] == pytest.approx(300.0)


# --- Charging sessions -----------------------------------------------------------


def test_readings_are_grouped_into_charging_sessions(capacity):
    store(
        reading("08:40", 40, 1000, battery_range=100.0),
        reading("18:00", 41, 1000, "charging", battery_range=102.5),
        reading("19:00", 70, 1000, "charging", battery_range=175.0),
        reading("20:00", 100, 1000, "chargeComplete", battery_range=250.0),
        reading("23:00", 100, 1000, "chargeComplete", battery_range=250.0),
        reading("09:00", 60, 1080, day=1),
        reading("10:00", 60, 1080, "plugged", day=1),
        reading("11:00", 80, 1080, "charging", day=1),
        reading("12:00", 80, 1080, "none", day=1),
    )
    data = battery()
    second, first = data["sessions"]
    assert first == {
        "vin": VIN,
        "start_timestamp": first["start_timestamp"], "end_timestamp": first["end_timestamp"],
        "duration_minutes": 122,
        "start_soc_pct": 40.0, "end_soc_pct": 100.0, "added_soc_pct": 60.0,
        "start_range_km": 100.0, "end_range_km": 250.0, "added_range_km": 150.0,
        "added_kwh": 30.0, "status": "completed",
    }
    assert first["start_timestamp"].startswith("2026-06-10T17:57:56")
    assert (second["start_soc_pct"], second["end_soc_pct"], second["added_kwh"]) == (60.0, 80.0, 10.0)
    assert (second["duration_minutes"], second["status"]) == (60, "unplugged")
    assert data["charging_summary"] == {
        "session_count": 2, "total_added_soc_pct": 80.0, "total_added_kwh": 40.0,
        "avg_added_soc_pct": 40.0, "avg_added_kwh": 20.0, "avg_start_soc_pct": 50.0, "avg_end_soc_pct": 90.0,
    }


@pytest.mark.parametrize(
    "rows, statuses",
    [
        ([("08:00", 40, "charging"), ("09:00", 60, "charging")], ["charging"]),
        ([("08:00", 40, "charging"), ("09:00", 60, "charging"), ("10:00", 60, "none")], ["unplugged"]),
        ([("08:00", 40, "none"), ("09:00", 60, "none")], ["unplugged"]),  # Charged between two polls.
        ([("08:00", 40, "none"), ("09:00", 41, "none"), ("10:00", 40, "none")], []),  # Level jitter.
        ([("08:00", 80, "none"), ("09:00", 80, "chargeComplete")], []),
        ([("08:00", 60, "none"), ("09:00", 40, "none")], []),
        ([("08:00", None, None), ("09:00", None, None)], []),
    ],
)
def test_session_status(test_db_session, rows, statuses):
    store(*(reading(time, level, 1000, status) for time, level, status in rows))
    assert [s["status"] for s in battery()["sessions"]] == statuses


def test_a_higher_level_after_driving_is_not_one_session(capacity):
    store(reading("08:00", 40, 1000), reading("12:00", 70, 1050))
    assert battery()["sessions"] == []


def test_single_post_charge_poll_after_long_parked_idle_omits_unknown_duration(capacity):
    store(reading("08:00", 40, 1000, day=0), reading("07:00", 100, 1000, "chargeComplete", day=2))
    sessions = battery()["sessions"]
    assert len(sessions) == 1
    assert sessions[0]["start_soc_pct"] == 40.0 and sessions[0]["end_soc_pct"] == 100.0
    assert sessions[0]["added_kwh"] == 30.0 and sessions[0]["duration_minutes"] is None
    assert sessions[0]["start_timestamp"].startswith("2026-06-12T07:00")
    assert battery(start_date="2026-06-10", end_date="2026-06-10")["sessions"] == []
    assert len(battery(start_date="2026-06-12", end_date="2026-06-12")["sessions"]) == 1


def test_battery_data_follows_the_date_range(capacity):
    store(
        reading("08:00", 40, 1000), reading("09:00", 60, 1000, "charging"),
        reading("08:00", 50, 1020, day=2), reading("09:00", 90, 1020, "charging", day=2),
    )
    data = battery(start_date="2026-06-12", end_date="2026-06-12")
    assert [r["battery_level"] for r in data["readings"]] == [50, 90]
    assert [s["added_soc_pct"] for s in data["sessions"]] == [40.0]
    # Outside of any reading the section stays, but is empty.
    data = battery(start_date="2025-01-01", end_date="2025-01-31")
    assert data["has_battery_data"] is True
    assert data["readings"] == [] and data["charging_summary"]["session_count"] == 0
    assert data["charging_summary"]["total_added_kwh"] is None


# --- API ---------------------------------------------------------------------------


@pytest.fixture
def cached_vehicles():
    vehicles = []
    with patch("backend.routers.analytics.vehicle_cache.get_vehicles", AsyncMock(return_value=vehicles)):
        yield vehicles


@pytest.mark.asyncio
async def test_battery_endpoint(client, viewer_client, capacity, cached_vehicles):
    store(reading("08:00", 40, 1000, battery_range=100.0), reading("09:00", 60, 1000, "charging"))
    data = (await viewer_client.get("/api/analytics/battery", params={"vin": VIN})).json()
    assert data["has_battery_data"] is True
    assert data["capacity_kwh"] == CAPACITY_KWH and data["any_capacity_configured"] is True
    assert data["readings"][0]["battery_range"] == 100.0
    assert [r["is_charging"] for r in data["readings"]] == [False, True]

    data = (await client.get("/api/analytics/battery", params={"vin": "all"})).json()
    assert data["capacity_kwh"] is None and data["any_capacity_configured"] is True
    assert data["sessions"][0]["added_kwh"] == 10.0

    response = await client.get("/api/analytics/battery", params={"vin": VIN, "start_date": "junk"})
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_battery_endpoint_without_battery_data(client, test_db_session, cached_vehicles):
    store(reading("08:00", None, 1000, None))
    cached_vehicles.append({"vin": VIN, "dashboard": {"battery_level": None}})
    data = (await client.get("/api/analytics/battery", params={"vin": VIN})).json()
    assert data["has_battery_data"] is False
    assert data["readings"] == [] and data["sessions"] == []

    cached_vehicles[0]["dashboard"]["battery_level"] = 55  # Known live, but no reading stored yet.
    data = (await client.get("/api/analytics/battery", params={"vin": VIN})).json()
    assert data["has_battery_data"] is True


@pytest.mark.asyncio
async def test_battery_config_is_saved_and_cleared(client, viewer_client, test_db_session, cached_vehicles):
    store(reading("08:00", 40, 1000), reading("09:00", 60, 1000, "charging"))
    url = f"/api/analytics/battery_config/{VIN}"
    assert (await viewer_client.post(url, json={"capacity_kwh": 50})).status_code == 403

    response = await client.post(url, json={"capacity_kwh": 50})
    assert response.status_code == 200
    assert response.json()["capacity_kwh"] == 50.0
    assert response.json()["charging_summary"]["total_added_kwh"] == 10.0
    assert config_manager.settings["battery"]["vehicles"][VIN]["capacity_kwh"] == 50.0
    # Another vehicle does not overwrite the first one.
    await client.post("/api/analytics/battery_config/OTHER", json={"capacity_kwh": 18.1})
    assert BatteryConfig().capacity_kwh(VIN) == 50.0

    for invalid in (0, -1, 301, "abc"):
        assert (await client.post(url, json={"capacity_kwh": invalid})).status_code == 422
    assert (await client.post("/api/analytics/battery_config/all", json={"capacity_kwh": 50})).status_code == 400

    response = await client.post(url, json={"capacity_kwh": None})
    assert response.json()["capacity_kwh"] is None
    assert response.json()["charging_summary"]["total_added_kwh"] is None


@pytest.mark.asyncio
async def test_viewers_can_read_the_battery_config(viewer_client, capacity):
    config = (await viewer_client.get("/api/config")).json()
    assert config["battery"]["vehicles"][VIN]["capacity_kwh"] == CAPACITY_KWH


# --- Drive mode -----------------------------------------------------------------------


@pytest.fixture
def mixed_trips(capacity):
    """A repeated route: two trips without fuel (0 and unknown consumption), two with fuel; all with a track."""
    values = {
        "start_lat": 48.1, "start_lon": 11.5, "end_lat": 48.2, "end_lon": 11.6, "countries": ["DE"],
        "route": [{"lat": 48.1, "lon": 11.5}, {"lat": 48.2, "lon": 11.6}],
    }
    store(
        reading("07:50", 80, 1000),
        trip(1, "08:00", "08:30", 20.0, fuel=0.0, **values), reading("08:40", 72, 1020),
        trip(2, "09:00", "09:30", 20.0, fuel=None, **values), reading("09:40", 60, 1040),
        trip(3, "10:00", "10:30", 20.0, fuel=5.0, **values), reading("10:40", 59, 1060),
        trip(4, "11:00", "11:30", 20.0, fuel=6.0, **values),
    )


DRIVE_MODES = [("all", {1, 2, 3, 4}), ("ev_only", {1, 2}), ("fuel_only", {3, 4})]


@pytest.mark.parametrize("drive_mode, ids", DRIVE_MODES)
@pytest.mark.asyncio
async def test_drive_mode_filter(client, mixed_trips, drive_mode, ids):
    params = {"vin": VIN, "drive_mode": drive_mode}
    data = (await client.get("/api/analytics/dataset", params=params)).json()
    assert {t["id"] for t in data["trips"]} == ids

    data = (await client.get("/api/analytics/routes", params=params)).json()
    assert [r["trip_count"] for r in data["routes"]] == [len(ids)]
    details = (await client.get("/api/analytics/routes/1", params=params)).json()
    assert {t["id"] for t in details["trips"]} == ids

    trips = (await client.get("/api/trips", params=params)).json()
    assert {t["id"] for t in trips} == ids

    exported = await client.get("/api/export/trips.csv", params=params)
    assert len(list(csv.DictReader(io.StringIO(exported.text), delimiter=";"))) == len(ids)

    assert (await client.get(f"/api/vehicles/{VIN}/heatmap", params={"drive_mode": drive_mode})).status_code == 200


@pytest.mark.parametrize(
    "url",
    ["/api/analytics/dataset", "/api/analytics/routes", "/api/trips", "/api/export/trips.csv",
     f"/api/vehicles/{VIN}/heatmap"],
)
@pytest.mark.asyncio
async def test_invalid_drive_mode_is_rejected(client, mixed_trips, url):
    response = await client.get(url, params={"vin": VIN, "drive_mode": "diesel"})
    assert response.status_code == 400
    assert "Use 'all', 'ev_only', or 'fuel_only'." in response.json()["detail"]


# --- Routes, trips, CSV and dashboard -------------------------------------------------------


@pytest.mark.asyncio
async def test_routes_summarize_electric_consumption(client, mixed_trips):
    params = {"vin": VIN, "drive_mode": "ev_only"}
    route = (await client.get("/api/analytics/routes", params=params)).json()["routes"][0]
    assert route["battery_consumption_kwh_100km"] == 25.0
    assert route["battery_consumption_pct_100km"] == 50.0
    details = (await client.get("/api/analytics/routes/1", params=params)).json()
    assert {t["id"]: t["battery_kwh"] for t in details["trips"]} == {1: 4.0, 2: 6.0}


@pytest.mark.parametrize(
    "unit_system, sort_by, direction, order",
    [
        ("metric", "battery_used_pct", "asc", [3, 1, 2, 4]),
        ("metric", "battery_used_pct", "desc", [2, 1, 3, 4]),
        ("metric", "battery_consumption_kwh_100km", "desc", [2, 1, 3, 4]),
        ("imperial_us", "battery_consumption_kwh_100km", "desc", [3, 1, 2, 4]),  # mi/kWh: a higher value is less use.
    ],
)
@pytest.mark.asyncio
async def test_trips_are_sorted_by_battery_use(client, mixed_trips, unit_system, sort_by, direction, order):
    params = {"vin": VIN, "sort_by": sort_by, "sort_direction": direction, "unit_system": unit_system}
    trips = (await client.get("/api/trips", params=params)).json()
    assert [t["id"] for t in trips] == order  # The trip without values is always last.


@pytest.mark.asyncio
async def test_csv_contains_battery_use(client, mixed_trips):
    async def first_trip(unit_system):
        response = await client.get("/api/export/trips.csv", params={"vin": VIN, "unit_system": unit_system})
        rows = csv.DictReader(io.StringIO(response.text), delimiter=";")
        return next(row for row in rows if row["battery_used_pct"] == "8.0")

    row = await first_trip("metric")
    assert float(row["battery_kwh"]) == 4.0
    assert float(row["battery_consumption_kwh_100km"]) == 20.0
    row = await first_trip("imperial_us")
    assert float(row["battery_consumption_mi_per_kwh"]) == pytest.approx(3.11, abs=0.01)
    assert float(row["battery_consumption_pct_100mi"]) == pytest.approx(64.37, abs=0.01)


@pytest.mark.asyncio
async def test_dashboard_history_contains_battery_values(client, mixed_trips):
    now = DAY + datetime.timedelta(days=1)
    with patch("backend.routers.vehicles.time_utils.get_naive_utc_now", return_value=now):
        days = (await client.get(f"/api/vehicles/{VIN}/daily_summary", params={"period": "30"})).json()
        values = {}
        for metric in ("battery_used_pct", "battery_kwh", "battery_consumption_kwh_100km", "battery_consumption_pct_100km"):
            response = await client.get(f"/api/vehicles/{VIN}/trip_data", params={"period": "30", "metric": metric})
            values[metric] = response.json()["values"]
        invalid = await client.get(f"/api/vehicles/{VIN}/trip_data", params={"period": "30", "metric": "battery_level"})

    day = next(d for d in days if d["date"] == "2026-06-10")
    assert day["battery_level"] == pytest.approx((80 + 72 + 60 + 59) / 4, abs=0.1)
    assert (day["battery_used_pct"], day["battery_kwh"], day["battery_matched_distance_km"]) == (21.0, 10.5, 60.0)
    assert day["battery_consumption_kwh_100km"] == 17.5
    assert day["distance_km"] == 80.0
    idle = next(d for d in days if d["date"] == "2026-06-11")
    assert idle["battery_level"] is None and idle["battery_kwh"] is None

    assert values["battery_used_pct"] == [8.0, 12.0, 1.0]
    assert values["battery_kwh"] == [4.0, 6.0, 0.5]
    assert values["battery_consumption_kwh_100km"] == [20.0, 30.0, 2.5]
    assert values["battery_consumption_pct_100km"] == [40.0, 60.0, 5.0]
    assert invalid.status_code == 400


@pytest.mark.asyncio
async def test_history_accepts_a_date_range(client, test_db_session):
    store(reading("08:00", 40, 1000), reading("08:00", 50, 1020, day=2), reading("08:00", 60, 1040, day=4))
    url = f"/api/vehicles/{VIN}/history"
    rows = (await client.get(url, params={"start_date": "2026-06-11", "end_date": "2026-06-13"})).json()
    assert [r["battery_level"] for r in rows] == [50]
    assert (await client.get(url, params={"start_date": "junk"})).status_code == 400


@pytest.mark.parametrize(
    "unit_system, electric, soc_rate",
    [("metric", 20.0, 40.0), ("imperial_us", 3.11, 64.37), ("imperial_uk", 3.11, 64.37)],
)
def test_electric_units(unit_system, electric, soc_rate):
    assert UnitConverter.convert_electric_consumption(20.0, unit_system) == pytest.approx(electric, abs=0.01)
    assert UnitConverter.convert_soc_rate(40.0, unit_system) == pytest.approx(soc_rate, abs=0.01)
    assert UnitConverter.convert_electric_consumption(None, unit_system) is None
    assert UnitConverter.convert_soc_rate(None, unit_system) is None


# --- Faster polling while charging -------------------------------------------------------------


CHARGING = [{"vin": "A", "dashboard": {"charging_status": "none"}}, {"vin": "B", "dashboard": {"charging_status": "charging"}}]
IDLE = [{"vin": "A", "dashboard": {"charging_status": "chargeComplete"}}, {"vin": "B", "dashboard": None}]


@pytest.fixture
def polling(test_data_dir):
    def configure(**settings):
        config_manager.settings["web_server"]["polling"].update(settings)

    yield configure
    config_manager.load()


@pytest.mark.parametrize(
    "settings, vehicles, expected",
    [
        ({}, CHARGING, 3600),  # Off by default.
        ({"charging_poll_enabled": True}, CHARGING, 900),
        ({"charging_poll_enabled": True}, IDLE, 3600),
        ({"charging_poll_enabled": True}, [], 3600),
        ({"charging_poll_enabled": True, "charging_interval_seconds": 300}, CHARGING, 300),
        ({"charging_poll_enabled": True, "charging_interval_seconds": 5}, CHARGING, 60),
        ({"charging_poll_enabled": True, "charging_interval_seconds": None}, CHARGING, 900),
        ({"charging_poll_enabled": True, "charging_interval_seconds": "abc"}, CHARGING, 900),
        ({"charging_poll_enabled": True, "charging_interval_seconds": 7200}, CHARGING, 3600),  # Never slower.
    ],
)
def test_polling_interval_while_charging(polling, settings, vehicles, expected):
    polling(mode="interval", interval_seconds=3600, **settings)
    assert PollingService.calculate_next_sleep_seconds(vehicles) == expected


def test_fixed_time_polling_while_charging(polling):
    now = datetime.datetime.now(datetime.timezone.utc)
    later = (now + datetime.timedelta(hours=6)).strftime("%H:%M")
    polling(mode="fixed_time", fixed_time=later, charging_poll_enabled=True)
    config_manager.settings["timezone"] = "UTC"
    assert PollingService.calculate_next_sleep_seconds(CHARGING) == 900
    assert PollingService.calculate_next_sleep_seconds(IDLE) == pytest.approx(6 * 3600, abs=120)


@pytest.mark.asyncio
async def test_vehicle_cache_is_only_read_with_the_option_on(polling):
    service = PollingService()
    with patch("backend.polling_service.vehicle_cache.get_vehicles", AsyncMock(return_value=CHARGING)) as cache:
        assert await service._charging_candidates() == []
        cache.assert_not_awaited()
        polling(charging_poll_enabled=True)
        assert await service._charging_candidates() == CHARGING
        cache.side_effect = OSError("unreadable")
        assert await service._charging_candidates() == []


# --- Frontend ---------------------------------------------------------------------------------------


def run_js(files, script, unit_system="metric"):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    prelude = f"""
    global.window = {{ appConfig: {{ unit_system: '{unit_system}', timezone: 'UTC' }}, addEventListener() {{}} }};
    global.document = {{ documentElement: {{}} }};
    global.getComputedStyle = () => ({{ getPropertyValue: () => '' }});
    {"".join(f"require({json.dumps(str(JS_DIR / name))});" for name in files)}
    """
    result = subprocess.run([node, "-e", f"{prelude}\nconsole.log(JSON.stringify({script}))"], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    "unit_system, expected",
    [
        ("metric", {"electric": [20, 0, "kWh/100km"], "rate": [40, "%/100km"], "energy": [4, "kWh"]}),
        ("imperial_us", {"electric": [3.107, None, "mi/kWh"], "rate": [64.374, "%/100mi"], "energy": [4, "kWh"]}),
        ("imperial_uk", {"electric": [3.107, None, "mi/kWh"], "rate": [64.374, "%/100mi"], "energy": [4, "kWh"]}),
    ],
)
def test_js_electric_metrics(unit_system, expected):
    result = run_js(["units.js", "analyticsMetrics.js"], """(() => {
        const e = window.analyticsMetrics;
        const flags = e.getUnitFlags();
        const d = e.getDefinitions(flags);
        const v = (key, value) => {
            const shown = e.convertCanonicalValue(value, d[key], flags);
            return shown === null ? null : Number(shown.toFixed(3));
        };
        const [cons, rate, kwh] = ['battery_consumption_kwh_100km', 'battery_consumption_pct_100km', 'battery_kwh'];
        return {
            electric: [v(cons, 20), v(cons, 0), d[cons].unit],
            rate: [v(rate, 40), d[rate].unit],
            energy: [v(kwh, 4), d[kwh].unit],
            bounds: e.getPhysicalBounds(d.battery_used_pct).max === Infinity,
            ratios: ['eco', 'power', 'charge', 'overspeed'].every((r) => d[`${r}_ratio_pct`].unit === '%'),
        };
    })()""", unit_system)
    assert result == {**expected, "bounds": True, "ratios": True}


def test_js_electric_metric_defaults():
    """Electric cars show electric consumption, unless fuel consumption was picked on purpose."""
    assert run_js(["units.js", "analyticsMetrics.js"], """(() => {
        const fuel = 'fuel_consumption_l_100km';
        const selects = { a: { value: fuel }, b: { value: 'distance_km' }, c: { value: fuel } };
        const defaults = new window.ElectricMetricDefaults(selects, ['c']);
        const shown = () => Object.values(selects).map((s) => s.value);
        const steps = [];
        defaults.apply(true, true); steps.push(shown(), defaults.chosenValue('a'));
        defaults.apply(true, false); steps.push(shown());
        defaults.apply(false, false); steps.push(shown());
        defaults.apply(true, true); selects.a.value = fuel; defaults.onUserChoice('a');
        defaults.apply(true, true); steps.push(shown(), [...defaults.kept].sort());
        return steps;
    })()""") == [
        ["battery_consumption_kwh_100km", "distance_km", "fuel_consumption_l_100km"],
        "fuel_consumption_l_100km",
        ["battery_consumption_pct_100km", "distance_km", "fuel_consumption_l_100km"],
        ["fuel_consumption_l_100km", "distance_km", "fuel_consumption_l_100km"],
        ["fuel_consumption_l_100km", "distance_km", "fuel_consumption_l_100km"],
        ["a", "c"],
    ]


def test_js_dashboard_rolling_average_is_weighted():
    days = [
        {
            "battery_kwh": 2, "battery_kwh_distance_km": 10, "battery_matched_distance_km": 30,
            "fuel_total_l": 1, "distance_km": 40,
        },
        {
            "battery_kwh": None, "battery_kwh_distance_km": 0, "battery_matched_distance_km": 0,
            "fuel_total_l": 0, "distance_km": 0,
        },
        {
            "battery_kwh": 9, "battery_kwh_distance_km": 30, "battery_matched_distance_km": 30,
            "fuel_total_l": 1, "distance_km": 10,
        },
    ]
    assert run_js(["units.js", "dashboardCharts.js"], f"""(() => {{
        const days = {json.dumps(days)};
        const average = (rows, size, metric) => window.dashboardCharts.calculateWeightedRollingAverage(rows, size, metric);
        return [
            average(days, 3, 'battery_consumption_kwh_100km'),
            average([days[1]], 1, 'battery_consumption_kwh_100km'),
            average(days, 3),
        ];
    }})()""") == [[None, None, pytest.approx(27.5)], [None], [None, None, 4]]


def test_js_daily_and_trip_weighted_means_agree_when_a_day_is_partially_matched(capacity):
    store(
        reading("07:50", 80, 1000),
        trip(1, "08:00", "08:30", 20.0),  # 4 kWh -> 20 kWh/100km
        reading("08:40", 72, 1020),
        trip(2, "10:00", "11:00", 80.0),  # Unmatched: car recharged before next morning's reading!
        reading("07:50", 90, 1100, day=1),
        trip(3, "08:00", "08:30", 20.0, day=1),  # 2 kWh -> 10 kWh/100km
        reading("08:40", 86, 1120, day=1),
    )
    data = dataset()
    assert data["summary"]["weighted_battery_consumption_kwh_100km"] == 15.0
    means = run_js(["units.js", "analyticsMetrics.js"], f"""(() => {{
        const e = window.analyticsMetrics;
        const flags = e.getUnitFlags();
        const defs = e.getDefinitions(flags);
        const data = {json.dumps(data)};
        return [
            e.weightedMean(data.trips, 'battery_consumption_kwh_100km', defs, flags),
            e.weightedMean(data.daily, 'battery_consumption_kwh_100km', defs, flags),
            e.weightedMean(data.trips, 'battery_consumption_pct_100km', defs, flags),
            e.weightedMean(data.daily, 'battery_consumption_pct_100km', defs, flags),
        ];
    }})()""")
    assert means == [15.0, 15.0, 30.0, 30.0]


def test_js_minutes_format():
    assert run_js(["units.js"], "[0, 42, 59.6, 85, null].map((m) => window.unitFormatter.formatMinutes(m))") == [
        "0 min", "42 min", "1h 0m", "1h 25m", "N/A",
    ]
