import datetime
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from backend import database
from backend import trip_routes
from backend.trip_routes import PlaceClusterer, TrackSimplifier, TripRouteService

ROOT = Path(__file__).resolve().parent.parent
JS_DIR = ROOT / "frontend" / "static" / "js"
VIN = "VIN_ROUTES"
HOME = (52.5200, 13.4050)
WORK = (52.4500, 13.3000)
SHOP = (52.6000, 13.5000)
METER_LAT = 1 / 111195.0


def _shift(place, north_m):
    """Moves a place north by the given metres."""
    return place[0] + north_m * METER_LAT, place[1]


def _add_trips(specs, vin=VIN):
    """specs: (id, start, end, overrides); one trip per day from 2026-01-01."""
    db = database.SessionLocal()
    try:
        for offset, (trip_id, start, end, overrides) in enumerate(specs):
            values = {
                "id": trip_id,
                "vin": vin,
                "start_timestamp": datetime.datetime(2026, 1, 1, 7, 0) + datetime.timedelta(days=offset),
                "start_lat": start[0] if start else None,
                "start_lon": start[1] if start else None,
                "end_lat": end[0] if end else None,
                "end_lon": end[1] if end else None,
                "distance_km": 10.0,
                "duration_seconds": 1200,
                "fuel_consumption_l_100km": 5.0,
            }
            values.update(overrides)
            db.add(database.Trip(**values))
        db.commit()
    finally:
        db.close()


@pytest.fixture
def commute(test_db_session):
    """Home→work ×3 (one parked 60 m away), work→home ×1, home→shop ×1 and one trip without position."""
    _add_trips(
        [
            (1, HOME, WORK, {"start_address": "Home St 1", "end_address": "Work St 1", "fuel_consumption_l_100km": 4.0}),
            (2, HOME, WORK, {"start_address": "Home St 1", "end_address": "Geocoding...", "distance_km": 30.0}),
            (3, _shift(HOME, 60), WORK, {"start_address": "Home St 9", "end_address": "Unavailable", "night_trip": True}),
            (4, WORK, HOME, {"start_address": "Work St 1", "end_address": "Home St 1"}),
            (5, HOME, SHOP, {}),
            (6, None, None, {}),
        ]
    )


def _list(**kwargs):
    db = database.SessionLocal()
    try:
        return TripRouteService().list_routes(db, VIN, **kwargs)
    finally:
        db.close()


# --- Place clustering ----------------------------------------------------------------


def test_cluster_empty():
    assert PlaceClusterer(100).cluster([]) == ([], [])


@pytest.mark.parametrize("distance_m, places", [(80, 1), (130, 2)])
def test_cluster_respects_radius(distance_m, places):
    _assignments, centers = PlaceClusterer(100).cluster([HOME, HOME, _shift(HOME, distance_m)])
    assert len(centers) == places


@pytest.mark.parametrize("lat", [0.0, 52.0, -52.0, 69.0])
def test_cluster_measures_metres_east_west_at_any_latitude(lat):
    """A degree of longitude shrinks towards the poles; the radius must not."""
    import math

    meter_lon = METER_LAT / math.cos(math.radians(lat))
    near = PlaceClusterer(100).cluster([(lat, 10.0), (lat, 10.0 + 80 * meter_lon)])[1]
    far = PlaceClusterer(100).cluster([(lat, 10.0), (lat, 10.0 + 130 * meter_lon)])[1]
    assert (len(near), len(far)) == (1, 2)


def test_cluster_does_not_chain_and_favours_the_busiest_spot():
    """Points every 80 m must not merge into one long place; the busy spot in the middle claims its surroundings."""
    street = [_shift(HOME, 80 * i) for i in range(5)]
    assignments, centers = PlaceClusterer(100).cluster(street + [street[2]] * 10)
    assert assignments[1] == assignments[2] == assignments[3]
    assert len({assignments[0], assignments[2], assignments[4]}) == 3
    assert centers[assignments[2]] == pytest.approx(street[2])


# --- Grouping ------------------------------------------------------------------------


def test_both_directions_are_merged_and_named_after_the_main_direction(commute):
    data = _list()
    (route,) = data["routes"]
    labels = {p["id"]: p["label"] for p in data["places"]}
    assert (labels[route["start_place"]], labels[route["end_place"]]) == ("Home St 1", "Work St 1")
    assert (route["trip_id"], route["trip_count"], route["total_count"], route["reverse_count"]) == (1, 4, 4, 1)
    assert route["average_distance_km"] == 15.0
    # Weighted by distance: (10*4 + 50*5) / 60 km
    assert route["fuel_consumption_l_100km"] == 4.83
    assert (data["single_trip_count"], data["unlocated_count"]) == (1, 1)


def test_single_direction_keeps_the_way_back_apart(commute):
    data = _list(both_directions=False)
    assert [(r["trip_count"], r["reverse_count"]) for r in data["routes"]] == [(3, 0)]
    assert data["single_trip_count"] == 2


def test_smaller_radius_splits_the_start_place(commute):
    (route,) = _list(both_directions=False, radius_m=50)["routes"]
    assert route["trip_count"] == 2


def test_equal_direction_counts_give_one_route(test_db_session):
    _add_trips([(1, WORK, HOME, {}), (2, HOME, WORK, {})])
    data = _list()
    (route,) = data["routes"]
    assert (route["trip_count"], route["reverse_count"]) == (2, 1)
    start = next(p for p in data["places"] if p["id"] == route["start_place"])
    assert start["lat"] == pytest.approx(WORK[0])  # first driven direction wins
    assert start["label"] == "52.45000, 13.30000"  # no address known


def test_round_trips_are_never_reversed(test_db_session):
    _add_trips([(1, HOME, HOME, {}), (2, HOME, HOME, {})])
    (route,) = _list()["routes"]
    assert (route["start_place"], route["trip_count"], route["reverse_count"]) == (route["end_place"], 2, 0)


def test_filters_limit_the_count_but_not_the_total(commute):
    (route,) = _list(time_of_day="night")["routes"]
    assert (route["trip_count"], route["total_count"]) == (1, 4)
    assert _list(start_date="2027-01-01")["routes"] == []


def test_selected_trip_resolves_to_its_route(commute):
    assert _list(selected_trip_id=4)["selected_route"] == 1
    assert _list(selected_trip_id=5)["selected_route"] is None  # driven only once
    assert _list(selected_trip_id=999)["selected_route"] is None


def test_other_vehicles_are_ignored_unless_all_are_selected(commute):
    _add_trips([(50, HOME, WORK, {})], vin="OTHER")
    db = database.SessionLocal()
    try:
        assert TripRouteService().list_routes(db, VIN)["routes"][0]["trip_count"] == 4
        assert TripRouteService().list_routes(db, "all")["routes"][0]["trip_count"] == 5
    finally:
        db.close()


# --- Tracks --------------------------------------------------------------------------


def _track(*points):
    return [{"lat": lat, "lon": lon} for lat, lon in points]


def test_simplify_keeps_detours_and_drops_points_on_the_line():
    line = [_shift(HOME, 100 * i) for i in range(5)]
    corner = (line[4][0], line[4][1] + 0.01)
    wobble = (line[2][0], line[2][1] + 0.00005)  # about 3 m beside the line
    track = _track(line[0], line[1], wobble, line[3], line[4], corner)
    simplified = TrackSimplifier(10).simplify(track)
    assert simplified == [pytest.approx(p, abs=1e-5) for p in (line[0], line[4], corner)]


def test_simplify_keeps_the_way_out_of_a_round_trip():
    """Start and end are the same point, so distances must not be measured against an endless line."""
    away = _shift(HOME, 5000)
    assert len(TrackSimplifier(10).simplify(_track(HOME, away, HOME))) == 3


@pytest.mark.parametrize("route", [None, [], "broken", [{"lat": 1.0, "lon": 2.0}], [{"lat": None, "lon": 1.0}, "x"]])
def test_simplify_without_usable_points(route):
    assert TrackSimplifier().simplify(route) == []


def test_tracks_are_limited_to_the_newest_trips(test_db_session, monkeypatch):
    route = _track(HOME, WORK)
    _add_trips([(i, HOME, WORK, {"route": route if i != 4 else None}) for i in range(1, 6)])
    monkeypatch.setattr(trip_routes, "MAX_TRACKS", 2)
    db = database.SessionLocal()
    try:
        service = TripRouteService()
        assert [t["trip_id"] for t in service.get_tracks(db, VIN, 1)] == [5, 3]
        assert [t["trip_id"] for t in service.get_tracks(db, VIN, 1, end_date="2026-01-02")] == [2, 1]
        assert service.get_tracks(db, VIN, 999) is None
    finally:
        db.close()


# --- API -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_routes_api(commute, viewer_client):
    response = await viewer_client.get("/api/analytics/routes", params={"vin": VIN, "selected_trip_id": 2})
    assert response.status_code == 200
    assert response.json()["selected_route"] == 1

    response = await viewer_client.get("/api/analytics/routes/4", params={"vin": VIN})
    assert response.status_code == 200
    data = response.json()
    assert (data["start"]["label"], data["end"]["label"]) == ("Home St 1", "Work St 1")
    assert [(t["id"], t["reversed"]) for t in data["trips"]] == [(1, False), (2, False), (3, False), (4, True)]
    assert data["trips"][0]["fuel_consumption_l_100km"] == 4.0

    response = await viewer_client.get("/api/analytics/routes/1", params={"vin": VIN, "end_date": "2026-01-02"})
    assert [t["id"] for t in response.json()["trips"]] == [1, 2]

    response = await viewer_client.get("/api/analytics/routes/1/tracks", params={"vin": VIN})
    assert (response.status_code, response.json()) == (200, [])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path, params, status",
    [
        ("", {"radius_m": 5}, 422),
        ("", {"radius_m": 50000}, 422),
        ("", {"time_of_day": "noon"}, 400),
        ("/1", {"start_date": "nonsense"}, 400),
        ("/6", {}, 404),
        ("/999", {}, 404),
        ("/999/tracks", {}, 404),
    ],
)
async def test_routes_api_errors(commute, client, path, params, status):
    response = await client.get(f"/api/analytics/routes{path}", params={"vin": VIN, **params})
    assert response.status_code == status


# --- Frontend ------------------------------------------------------------------------


def _run_node(body: str):
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    scripts = "".join(
        f"require({json.dumps(str(JS_DIR / name))});" for name in ("units.js", "analyticsMetrics.js", "sortableTable.js", "routeFilter.js")
    )
    script = f"""
    const assert = require('assert');
    global.window = {{ appConfig: {{ unit_system: 'metric' }} }};
    {scripts}
    const engine = window.analyticsMetrics;
    const flags = engine.getUnitFlags();
    const defs = engine.getDefinitions(flags);
    {body}
    """
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_js_route_filter():
    _run_node(
        """
        const routes = [
            { trip_id: 1, start_place: 0, end_place: 1, trip_count: 3 },
            { trip_id: 2, start_place: 2, end_place: 0, trip_count: 5 },
            { trip_id: 3, start_place: 0, end_place: 0, trip_count: 2 },
        ];
        const ids = (...args) => window.RouteFilter.visibleRoutes(routes, ...args).map((r) => r.trip_id);
        assert.deepStrictEqual(ids('', '', false), [1, 2, 3]);
        assert.deepStrictEqual(ids('0', '', false), [1, 3]);
        assert.deepStrictEqual(ids('0', '', true), [1, 2, 3]);
        assert.deepStrictEqual(ids('0', '2', false), []);
        assert.deepStrictEqual(ids('0', '2', true), [2]);
        assert.deepStrictEqual(ids('0', '0', true), [3]);

        const places = [{ id: 0, label: 'A' }, { id: 1, label: 'B' }, { id: 2, label: 'C' }];
        assert.deepStrictEqual(
            window.RouteFilter.placesByUse(places, routes).map((p) => [p.label, p.visits]),
            [['A', 10], ['C', 5], ['B', 3]]
        );
        """
    )


def test_js_sort_keeps_missing_values_last():
    _run_node(
        """
        const rows = [{ v: 2 }, { v: null }, { v: 3 }, { v: 1 }];
        const column = { value: (r) => r.v };
        const sorted = (dir) => window.SortableTable.sortRows(rows, column, dir).map((r) => r.v);
        assert.deepStrictEqual(sorted('asc'), [1, 2, 3, null]);
        assert.deepStrictEqual(sorted('desc'), [3, 2, 1, null]);
        """
    )


def test_js_spread_and_direction_breakdown():
    _run_node(
        """
        const trips = [
            { fuel_consumption_l_100km: 4, distance_km: 30, reversed: false },
            { fuel_consumption_l_100km: 8, distance_km: 10, reversed: true },
            { fuel_consumption_l_100km: null, distance_km: 10, reversed: true },
        ];
        const key = 'fuel_consumption_l_100km';
        const spread = engine.computeSpread(trips, key, defs, flags);
        assert.deepStrictEqual(spread, { count: 2, mean: 5, median: 6, p25: 5, p75: 7, min: 4, max: 8 });
        assert.strictEqual(engine.computeSpread([], key, defs, flags), null);
        const buckets = engine.computeFactorBreakdown(trips, 'direction', key, defs, flags);
        assert.deepStrictEqual(buckets.map((b) => [b.label, b.count, b.mean]), [['There', 1, 4], ['Back', 2, 8]]);
        """
    )
