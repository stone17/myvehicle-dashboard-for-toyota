import datetime
import json
from pathlib import Path

import pytest

from backend import database
from backend.analytics import (
    BaseRecordAggregator,
    DailyRecordAggregator,
    OverallSummaryAggregator,
    TripRecordExtractor,
)


def _insert_sample_trips():
    trips = [
        database.Trip(
            id=101,
            vin="VIN_ANALYTICS",
            start_timestamp=datetime.datetime(2026, 5, 1, 8, 0),
            end_timestamp=datetime.datetime(2026, 5, 1, 8, 30),
            distance_km=20.0,
            fuel_consumption_l_100km=5.0,
            duration_seconds=1800,
            average_speed_kmh=40.0,
            max_speed_kmh=85.0,
            ev_distance_km=10.0,
            ev_duration_seconds=900,
            length_highway_km=4.0,
            length_overspeed_km=1.0,
            hdc_eco_distance_km=12.0,
            hdc_power_distance_km=3.0,
            hdc_charge_distance_km=5.0,
            score_global=85,
            score_acceleration=80,
            score_braking=90,
            score_constant_speed=88,
            night_trip=False,
            countries=["DE"],
        ),
        # Pure-EV short trip on the same day: 0.0 L/100km over 5 km -> day total 1.0 L / 25 km = 4.0 L/100km
        database.Trip(
            id=102,
            vin="VIN_ANALYTICS",
            start_timestamp=datetime.datetime(2026, 5, 1, 18, 0),
            end_timestamp=datetime.datetime(2026, 5, 1, 18, 15),
            distance_km=5.0,
            fuel_consumption_l_100km=0.0,
            duration_seconds=900,
            average_speed_kmh=20.0,
            max_speed_kmh=50.0,
            ev_distance_km=5.0,
            ev_duration_seconds=900,
            length_highway_km=0.0,
            length_overspeed_km=0.0,
            hdc_eco_distance_km=4.0,
            hdc_power_distance_km=0.0,
            hdc_charge_distance_km=1.0,
            score_global=95,
            night_trip=False,
            countries=["DE"],
        ),
        # Highway night trip two days later (leaves 2026-05-02 as an idle zero-trip day)
        database.Trip(
            id=103,
            vin="VIN_ANALYTICS",
            start_timestamp=datetime.datetime(2026, 5, 3, 22, 30),
            end_timestamp=datetime.datetime(2026, 5, 3, 23, 30),
            distance_km=100.0,
            fuel_consumption_l_100km=6.2,
            duration_seconds=3600,
            average_speed_kmh=100.0,
            max_speed_kmh=135.0,
            ev_distance_km=15.0,
            ev_duration_seconds=600,
            length_highway_km=85.0,
            length_overspeed_km=5.0,
            score_global=78,
            night_trip=True,
            countries=["NL"],
        ),
    ]
    database.insert_trips(trips)


def test_aggregator_inheritance_and_weighted_math(test_db_session):
    """Verifies OOP hierarchy and distance-weighted derived calculations."""
    assert issubclass(TripRecordExtractor, BaseRecordAggregator)
    assert issubclass(DailyRecordAggregator, BaseRecordAggregator)
    assert issubclass(OverallSummaryAggregator, BaseRecordAggregator)

    _insert_sample_trips()
    db = database.SessionLocal()
    try:
        extractor = TripRecordExtractor()
        orm_trips = (
            db.query(database.Trip)
            .filter(database.Trip.vin == "VIN_ANALYTICS")
            .order_by(database.Trip.start_timestamp.asc())
            .all()
        )
        extracted = [extractor.extract(t) for t in orm_trips]
        assert len(extracted) == 3

        first = extracted[0]
        assert first["fuel_liters"] == pytest.approx(1.0)
        assert first["ev_ratio_pct"] == pytest.approx(50.0)
        assert first["highway_ratio_pct"] == pytest.approx(20.0)
        assert first["eco_ratio_pct"] == pytest.approx(60.0)

        daily = DailyRecordAggregator().aggregate(extracted)
        assert [d["date"] for d in daily] == ["2026-05-01", "2026-05-02", "2026-05-03"]

        # Day 1 combines 20 km @ 5.0 L/100km (1.0 L) + 5 km @ 0.0 L/100km (0.0 L) = 4.0 L/100km
        assert daily[0]["trip_count"] == 2
        assert daily[0]["distance_km"] == pytest.approx(25.0)
        assert daily[0]["fuel_consumption_l_100km"] == pytest.approx(4.0)
        assert daily[0]["ev_ratio_pct"] == pytest.approx(60.0)

        # Day 2 had 0 trips -> rate metrics must be None rather than 0.0
        assert daily[1]["trip_count"] == 0
        assert daily[1]["distance_km"] == 0.0
        assert daily[1]["fuel_consumption_l_100km"] is None
        assert daily[1]["ev_ratio_pct"] is None

        summary = OverallSummaryAggregator().summarize(extracted)
        assert summary["trip_count"] == 3
        assert summary["active_days"] == 2
        assert summary["total_distance_km"] == pytest.approx(125.0)
        assert summary["total_fuel_liters"] == pytest.approx(7.2)
        assert summary["weighted_consumption_l_100km"] == pytest.approx(5.76)
    finally:
        db.close()


@pytest.mark.asyncio
async def test_analytics_dataset_endpoint_and_filters(client, test_db_session):
    """Tests GET /api/analytics/dataset filtering and error handling."""
    _insert_sample_trips()

    resp = await client.get("/api/analytics/dataset?vin=VIN_ANALYTICS")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["trip_count"] == 3
    assert len(payload["trips"]) == 3
    assert len(payload["daily"]) == 3

    # Filter min_distance_km=10 excludes the 5 km trip
    resp_min = await client.get(
        "/api/analytics/dataset?vin=VIN_ANALYTICS&min_distance_km=10"
    )
    assert resp_min.status_code == 200
    assert resp_min.json()["trip_count"] == 2

    # Filter night trips only
    resp_night = await client.get(
        "/api/analytics/dataset?vin=VIN_ANALYTICS&time_of_day=night"
    )
    assert resp_night.status_code == 200
    night_data = resp_night.json()
    assert night_data["trip_count"] == 1
    assert night_data["trips"][0]["countries"] == ["NL"]

    # Country filter
    resp_de = await client.get(
        "/api/analytics/dataset?vin=VIN_ANALYTICS&countries=DE"
    )
    assert resp_de.status_code == 200
    assert resp_de.json()["trip_count"] == 2

    # Invalid parameters return HTTP 400
    bad_tod = await client.get(
        "/api/analytics/dataset?vin=VIN_ANALYTICS&time_of_day=midnight"
    )
    assert bad_tod.status_code == 400

    bad_dist = await client.get(
        "/api/analytics/dataset?vin=VIN_ANALYTICS&min_distance_km=50&max_distance_km=10"
    )
    assert bad_dist.status_code == 400


def test_all_locales_have_valid_analytics_translations():
    """Ensures all locale JSON files remain valid and define nav.analytics and analytics keys."""
    locales_dir = Path(__file__).resolve().parent.parent / "frontend" / "static" / "locales"
    en_data = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
    expected_keys = set(en_data["analytics"].keys())

    for locale_file in locales_dir.glob("*.json"):
        data = json.loads(locale_file.read_text(encoding="utf-8"))
        assert "analytics" in data["nav"], f"Missing nav.analytics in {locale_file.name}"
        assert "analytics" in data, f"Missing analytics section in {locale_file.name}"
        assert set(data["analytics"].keys()) == expected_keys, (
            f"Mismatched analytics keys in {locale_file.name}"
        )
