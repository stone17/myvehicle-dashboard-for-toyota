import datetime

import pytest

from backend import database


class MockAPITrip:
    """A mock object that mimics the structure of a trip from the pytoyoda library."""

    def __init__(self, **kwargs):
        self.id = kwargs.get("id")
        self.vin = kwargs.get("vin")
        self.start_timestamp = kwargs.get("start_timestamp")
        self.end_timestamp = kwargs.get("end_timestamp")
        self.start_address = kwargs.get("start_address")
        self.end_address = kwargs.get("end_address")
        self.start_lat = kwargs.get("start_lat")
        self.start_lon = kwargs.get("start_lon")
        self.end_lat = kwargs.get("end_lat")
        self.end_lon = kwargs.get("end_lon")
        self.countries = kwargs.get("countries")
        self.distance_km = kwargs.get("distance_km")
        self.fuel_consumption_l_100km = kwargs.get("fuel_consumption_l_100km")
        self.route = kwargs.get("route")


def test_insert_and_get_trips(test_db_session):
    """Tests that trips can be inserted into and retrieved from the database."""
    trip_data = {
        "id": 12345,
        "vin": "TESTVIN123",
        "start_timestamp": datetime.datetime.now(datetime.timezone.utc),
        "end_timestamp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=10),
        "distance_km": 15.5,
        "fuel_consumption_l_100km": 5.5,
    }
    trips_to_insert = [MockAPITrip(**trip_data)]

    database.insert_trips(trips_to_insert)
    retrieved_trips = database.get_all_trips()

    assert len(retrieved_trips) == 1
    assert retrieved_trips[0]["vin"] == "TESTVIN123"
    assert retrieved_trips[0]["distance_km"] == 15.5


@pytest.mark.asyncio
async def test_heatmap_endpoint_with_filters(client, test_db_session):
    """Tests that GET /api/vehicles/{vin}/heatmap aggregates route coordinates with filters."""
    trip_data = {
        "id": 999,
        "vin": "TESTVIN123",
        "start_timestamp": datetime.datetime(2026, 6, 1, 8, 0, tzinfo=datetime.timezone.utc),
        "end_timestamp": datetime.datetime(2026, 6, 1, 8, 30, tzinfo=datetime.timezone.utc),
        "start_lat": 52.52,
        "start_lon": 13.405,
        "end_lat": 52.40,
        "end_lon": 13.06,
        "countries": ["DE"],
        "distance_km": 25.0,
        "fuel_consumption_l_100km": 4.8,
        "route": [{"lat": 52.52, "lon": 13.405}, {"lat": 52.40, "lon": 13.06}],
    }
    database.insert_trips([MockAPITrip(**trip_data)])

    resp = await client.get(
        "/api/vehicles/TESTVIN123/heatmap?countries=DE&area_bounds=52.0,13.0,53.0,14.0"
    )
    assert resp.status_code == 200
    coords = resp.json()
    assert coords == [[52.52, 13.405], [52.4, 13.06]]

    empty_resp = await client.get("/api/vehicles/TESTVIN123/heatmap?countries=FR")
    assert empty_resp.status_code == 200
    assert empty_resp.json() == []
