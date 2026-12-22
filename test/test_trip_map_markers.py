import datetime
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from pytoyoda.api import Api
from pytoyoda.controller import Controller
from pytoyoda.models.vehicle import Vehicle

import backend.toyota_interceptor  # noqa: F401 - ensures pytoyoda patches are active
from backend import database
from backend.route_events import BehaviourLocator
from backend.trip_analyzer import TripAnalyzer
from toyota_fakes import FULL_CAPABILITIES, vehicle_info

ROOT = Path(__file__).resolve().parent.parent
START = datetime.datetime(2026, 6, 1, 8, 0)
END = datetime.datetime(2026, 6, 1, 9, 0)
TRIP_UUID = "11111111-2222-3333-4444-555555555555"

# Straight east-west line of two equal-length segments along the equator.
ROUTE = [
    {"lat": 0.0, "lon": 0.0, "overspeed": False, "highway": False},
    {"lat": 0.0, "lon": 1.0, "overspeed": False, "highway": True},
    {"lat": 0.0, "lon": 2.0, "overspeed": True, "highway": True, "is_ev": True},
]


def _behaviour(minutes, event_type="HARSH_BRAKING", **extra):
    return {
        "ts": (START + datetime.timedelta(minutes=minutes)).isoformat(),
        "type": event_type,
        "params": [{"name": "speed", "unit": "km/h", "value": 80}],
        **extra,
    }


# --- BehaviourLocator --------------------------------------------------------------------------


def test_locator_prefers_direct_gps_tags_even_without_route():
    event = {
        "lat": 55.7047,
        "lon": 13.1910,
        "ts": "2026-12-21T13:22:10Z",
        "type": "B",
        "good": False,
        "params": [{"name": "distance", "unit": "meter", "value": 94}],
    }
    located = BehaviourLocator(None).locate([event], None, None)
    assert located == [
        {
            "lat": pytest.approx(55.7047),
            "lon": pytest.approx(13.1910),
            "estimated": False,
            "ts": "2026-12-21T13:22:10+00:00",
            "type": "B",
            "good": False,
            "params": [{"name": "distance", "unit": "meter", "value": 94}],
        }
    ]


def test_locator_uses_route_index_in_points_preserving_raw_indices():
    route_with_gap = [
        {"lat": None, "lon": None, "overspeed": False, "highway": False},
        {"lat": 55.70, "lon": 13.18, "overspeed": False, "highway": False},
        {"lat": 55.71, "lon": 13.20, "overspeed": False, "highway": True},
    ]
    located = BehaviourLocator(route_with_gap).locate(
        [{"index_in_points": 2, "type": "A", "good": True, "ts": None}], None, None
    )
    assert len(located) == 1
    assert located[0]["lat"] == pytest.approx(55.71)
    assert located[0]["lon"] == pytest.approx(13.20)
    assert located[0]["estimated"] is False
    assert located[0]["good"] is True


@pytest.mark.parametrize(
    "minutes, expected_lon",
    [(0, 0.0), (15, 0.5), (30, 1.0), (45, 1.5), (60, 2.0), (-10, 0.0), (90, 2.0)],
)
def test_locator_fallback_maps_elapsed_time_share_onto_route_length(minutes, expected_lon):
    located = BehaviourLocator(ROUTE).locate([_behaviour(minutes)], START, END)
    assert len(located) == 1
    assert located[0]["lat"] == pytest.approx(0.0)
    assert located[0]["lon"] == pytest.approx(expected_lon, abs=1e-6)
    assert located[0]["estimated"] is True
    assert located[0]["type"] == "HARSH_BRAKING"
    assert located[0]["params"] == [{"name": "speed", "unit": "km/h", "value": 80}]


def test_locator_accepts_utc_z_timestamps_and_returns_local_iso():
    behaviour = {"ts": "2026-06-01T08:30:00Z", "type": "X", "params": None}
    located = BehaviourLocator(ROUTE).locate([behaviour], START, END)
    assert located[0]["lon"] == pytest.approx(1.0, abs=1e-6)
    assert located[0]["estimated"] is True
    assert located[0]["ts"] == "2026-06-01T08:30:00+00:00"
    assert located[0]["params"] == []


def test_locator_preserves_none_vs_empty_list():
    assert BehaviourLocator(ROUTE).locate(None, START, END) is None
    assert BehaviourLocator(ROUTE).locate([], START, END) == []


@pytest.mark.parametrize(
    "route, behaviours, start, end",
    [
        (None, [_behaviour(10)], START, END),
        (ROUTE[:1], [_behaviour(10)], START, END),
        (ROUTE, [_behaviour(10)], None, END),
        (ROUTE, [_behaviour(10)], END, START),
    ],
)
def test_locator_skips_timestamp_only_events_without_usable_route_or_duration(route, behaviours, start, end):
    assert BehaviourLocator(route).locate(behaviours, start, end) == []


def test_locator_skips_events_without_coords_or_timestamp():
    behaviours = [{"ts": None, "type": "A"}, {"ts": "not-a-date", "type": "B"}, _behaviour(30, "C")]
    located = BehaviourLocator(ROUTE).locate(behaviours, START, END)
    assert [e["type"] for e in located] == ["C"]


# --- pytoyoda interceptor + TripAnalyzer extraction --------------------------------------------


@pytest.mark.asyncio
async def test_interceptor_preserves_behaviour_gps_tags_from_list_and_detail_endpoints():
    list_json = {
        "status": {"messages": []},
        "payload": {
            "from": "2026-12-20",
            "to": "2026-12-21",
            "_metadata": {"pagination": {"limit": 5, "offset": 0, "nextOffset": None}},
            "trips": [
                {
                    "id": TRIP_UUID,
                    "summary": {
                        "length": 2744,
                        "duration": 339,
                        "fuelConsumption": 94.0,
                        "startLat": 55.71,
                        "startLon": 13.19,
                        "startTs": "2026-12-21T13:21:17Z",
                        "endLat": 55.70,
                        "endLon": 13.21,
                        "endTs": "2026-12-21T13:26:56Z",
                    },
                    # Simulate list endpoint omitting behaviours while detail endpoint supplies them.
                    "behaviours": None,
                }
            ],
        },
    }
    detail_json = {
        "status": {"messages": []},
        "payload": {
            "id": TRIP_UUID,
            "route": [
                {"lat": 55.71, "lon": 13.19, "overspeed": False, "highway": False, "isEv": True, "mode": 1},
                {"lat": 55.70, "lon": 13.21, "overspeed": True, "highway": False, "isEv": False, "mode": 2},
            ],
            "behaviours": [
                {
                    "lat": 55.705,
                    "lon": 13.201,
                    "ts": "2026-12-21T13:23:00Z",
                    "type": "B",
                    "good": False,
                    "diagnosticMsg": 5,
                    "coachingMsg": 5,
                    "coachingMsgParams": [{"name": "distance", "unit": "meter", "value": 94}],
                    "severity": 10000.0,
                },
                {
                    "lat": 55.708,
                    "lon": 13.195,
                    "ts": "2026-12-21T13:22:00Z",
                    "type": "A",
                    "good": True,
                },
            ],
        },
    }

    controller = AsyncMock(spec=Controller)
    controller.request_json = AsyncMock(
        side_effect=lambda method, endpoint, **kw: (
            detail_json if endpoint.endswith(TRIP_UUID) else list_json
        )
    )
    api = Api(controller)
    vehicle = Vehicle(api=api, vehicle_info=vehicle_info(FULL_CAPABILITIES, "SB1VIN"))

    trips = await vehicle.get_trips(
        datetime.date(2026, 12, 20), datetime.date(2026, 12, 21), full_route=True
    )
    assert len(trips) == 1

    coords = SimpleNamespace(start_lat=55.71, start_lon=13.19, end_lat=55.70, end_lon=13.21)
    extracted = TripAnalyzer(SimpleNamespace(vin="SB1VIN"), None)._extract_trip_data(
        trips[0], coords, fetch_full_route=True
    )
    assert extracted["route"] == [
        {"lat": 55.71, "lon": 13.19, "overspeed": False, "highway": False, "is_ev": True, "mode": 1},
        {"lat": 55.70, "lon": 13.21, "overspeed": True, "highway": False, "is_ev": False, "mode": 2},
    ]
    assert extracted["behaviours"] == [
        {
            "lat": 55.705,
            "lon": 13.201,
            "ts": "2026-12-21T13:23:00",
            "type": "B",
            "good": False,
            "severity": 10000.0,
            "coaching_msg": 5,
            "diagnostic_msg": 5,
            "params": [{"name": "distance", "unit": "meter", "value": 94}],
        },
        {
            "lat": 55.708,
            "lon": 13.195,
            "ts": "2026-12-21T13:22:00",
            "type": "A",
            "good": True,
            "params": [],
        },
    ]
    assert UUID(str(extracted["api_id"])) == UUID(TRIP_UUID)


@pytest.mark.asyncio
async def test_real_v1_trips_list_payload_with_hybrid_pulse_behaviours():
    """Matches the live /v1/trips payload structure (behaviours with lat/lon/good/context/severity, no coachingMsgParams)."""
    raw_list_json = {
        "payload": {
            "from": "2026-12-21",
            "to": "2026-12-21",
            "trips": [
                {
                    "id": TRIP_UUID,
                    "processedIn": 513,
                    "category": 0,
                    "summary": {
                        "length": 2744,
                        "duration": 339,
                        "averageSpeed": 29.14,
                        "fuelConsumption": 94.0,
                        "startLat": 55.718,
                        "startLon": 13.219,
                        "startTs": "2026-12-21T13:21:17Z",
                        "endLat": 55.705,
                        "endLon": 13.234,
                        "endTs": "2026-12-21T13:26:56Z",
                    },
                    "scores": {"acceleration": 85, "braking": 71, "global": 78},
                    "behaviours": [
                        {
                            "lat": 55.7097,
                            "lon": 13.2285,
                            "ts": "2026-12-21T13:25:17Z",
                            "type": "A",
                            "good": True,
                            "context": {"slope": 0.0},
                            "priority": True,
                            "severity": 27.37,
                        },
                        {
                            "lat": 55.7102,
                            "lon": 13.2224,
                            "ts": "2026-12-21T13:24:19Z",
                            "type": "B",
                            "good": False,
                            "context": {"slope": 0.0},
                            "priority": True,
                            "severity": 10000.0,
                        },
                    ],
                    "hdc": {"evTime": 212, "evDistance": 1633},
                }
            ],
            "_metadata": {"pagination": {"limit": 5, "offset": 0, "nextOffset": None}},
        },
        "status": {"messages": [{"responseCode": "ONE-DA-200", "description": "OK"}]},
    }
    controller = AsyncMock(spec=Controller)
    controller.request_json = AsyncMock(return_value=raw_list_json)
    vehicle = Vehicle(api=Api(controller), vehicle_info=vehicle_info(FULL_CAPABILITIES, "SB1VIN"))

    trips = await vehicle.get_trips(
        datetime.date(2026, 12, 21), datetime.date(2026, 12, 21), full_route=False
    )
    coords = SimpleNamespace(start_lat=55.718, start_lon=13.219, end_lat=55.705, end_lon=13.234)
    extracted = TripAnalyzer(SimpleNamespace(vin="SB1VIN"), None)._extract_trip_data(
        trips[0], coords, fetch_full_route=False
    )
    assert len(extracted["behaviours"]) == 2
    assert extracted["behaviours"][0]["context"] == {"slope": 0.0}
    assert extracted["behaviours"][0]["severity"] == pytest.approx(27.37)
    assert extracted["behaviours"][0]["priority"] is True

    located = BehaviourLocator(extracted["route"]).locate(
        extracted["behaviours"], extracted["start_timestamp"], extracted["end_timestamp"]
    )
    assert [(e["type"], e["good"], e["estimated"]) for e in located] == [
        ("A", True, False),
        ("B", False, False),
    ]


def test_extract_behaviours_normalizes_toyota_payload_and_string_timestamps():
    behaviour = SimpleNamespace(
        ts=datetime.datetime(2026, 6, 1, 10, 15, tzinfo=datetime.timezone(datetime.timedelta(hours=2))),
        type="HARSH_ACCELERATION",
        coaching_msg_params=[SimpleNamespace(name="speed", unit="km/h", value=55)],
    )
    dict_behaviour = {
        "ts": "2026-06-01T08:20:00Z",
        "type": "A",
        "lat": 55.7,
        "lon": 13.2,
        "indexInPoints": 0,
        "good": True,
        "coachingMsgParams": [],
    }
    trip = SimpleNamespace(_trip=SimpleNamespace(behaviours=[behaviour, dict_behaviour]))
    assert TripAnalyzer._extract_behaviours(trip) == [
        {
            "ts": "2026-06-01T08:15:00",
            "type": "HARSH_ACCELERATION",
            "params": [{"name": "speed", "unit": "km/h", "value": 55}],
        },
        {
            "ts": "2026-06-01T08:20:00",
            "type": "A",
            "lat": 55.7,
            "lon": 13.2,
            "index_in_points": 0,
            "good": True,
            "params": [],
        },
    ]


def test_extract_behaviours_distinguishes_absent_from_empty_list():
    assert TripAnalyzer._extract_behaviours(SimpleNamespace()) is None
    assert TripAnalyzer._extract_behaviours(SimpleNamespace(_trip=SimpleNamespace(behaviours=None))) is None
    assert TripAnalyzer._extract_behaviours(SimpleNamespace(_trip=SimpleNamespace(behaviours=[]))) == []


def test_extract_trip_data_keeps_tri_state_ev_and_normalizes_null_flags():
    pt_with_ev = SimpleNamespace(
        model_dump=lambda **_: {"lat": 1.0, "lon": 2.0, "overspeed": None, "highway": None, "isEv": False, "mode": 3}
    )
    pt_without_ev = SimpleNamespace(
        model_dump=lambda **_: {"lat": 1.1, "lon": 2.1, "overspeed": True, "highway": True, "isEv": None, "mode": None}
    )
    trip = SimpleNamespace(
        id="trip-1",
        distance=12.0,
        duration=datetime.timedelta(minutes=20),
        _trip=SimpleNamespace(summary=None, scores=None, hdc=None, route=[pt_with_ev, pt_without_ev], behaviours=[]),
    )
    coords = SimpleNamespace(start_lat=1.0, start_lon=2.0, end_lat=1.1, end_lon=2.1)
    data = TripAnalyzer(SimpleNamespace(vin="V"), None)._extract_trip_data(trip, coords, fetch_full_route=True)
    assert data["route"] == [
        {"lat": 1.0, "lon": 2.0, "overspeed": False, "highway": False, "is_ev": False, "mode": 3},
        {"lat": 1.1, "lon": 2.1, "overspeed": True, "highway": True, "is_ev": None, "mode": None},
    ]
    assert data["behaviours"] == []


def test_upsert_trip_preserves_existing_behaviours_against_empty_list(test_db_session):
    db = database.SessionLocal()
    try:
        analyzer = TripAnalyzer(SimpleNamespace(vin="UPVIN"), db)
        counts = {"new": 0, "updated": 0, "skipped": 0}
        base = {
            "api_id": "t1",
            "start_timestamp": START,
            "end_timestamp": END,
            "start_lat": 0.0,
            "start_lon": 0.0,
            "end_lat": 0.0,
            "end_lon": 1.0,
            "distance_km": 5.0,
            "route": ROUTE,
            "behaviours": [{"lat": 0.0, "lon": 0.5, "type": "B", "good": False, "params": []}],
        }
        trip_id = analyzer._upsert_trip(dict(base), counts)
        # A subsequent summary-only poll returning behaviours=[] and route=None must not wipe stored blobs.
        analyzer._upsert_trip({**base, "route": None, "behaviours": []}, counts)
        stored = db.query(database.Trip).filter_by(id=trip_id).one()
        assert len(stored.behaviours) == 1
        assert stored.route == ROUTE
    finally:
        db.close()


# --- API ---------------------------------------------------------------------------------------


def _add_trip(route, behaviours, trip_id=1):
    db = database.SessionLocal()
    try:
        db.add(database.Trip(
            id=trip_id, vin="MAPVIN", start_timestamp=START, end_timestamp=END,
            start_lat=0.0, start_lon=0.0, end_lat=0.0, end_lon=2.0,
            route=route, behaviours=behaviours,
        ))
        db.commit()
    finally:
        db.close()


@pytest.mark.asyncio
async def test_route_endpoint_returns_route_and_positioned_behaviours(client, test_db_session):
    _add_trip(
        ROUTE,
        [
            {"lat": 55.7, "lon": 13.2, "ts": "2026-06-01T08:10:00", "type": "A", "good": True, "params": []},
            _behaviour(30),
        ],
    )
    response = await client.get("/api/trips/1/route")
    assert response.status_code == 200
    body = response.json()
    assert body["route"] == ROUTE
    assert len(body["behaviours"]) == 2
    assert body["behaviours"][0]["lat"] == pytest.approx(55.7)
    assert body["behaviours"][0]["estimated"] is False
    assert body["behaviours"][0]["good"] is True
    assert body["behaviours"][1]["lon"] == pytest.approx(1.0, abs=1e-6)
    assert body["behaviours"][1]["estimated"] is True
    assert body["behaviours"][1]["type"] == "HARSH_BRAKING"


@pytest.mark.asyncio
async def test_route_endpoint_distinguishes_null_from_empty_behaviours_and_unknown_trip(client, test_db_session):
    _add_trip(ROUTE, None, trip_id=1)
    _add_trip(ROUTE, [], trip_id=2)
    assert (await client.get("/api/trips/1/route")).json()["behaviours"] is None
    assert (await client.get("/api/trips/2/route")).json()["behaviours"] == []
    assert (await client.get("/api/trips/999/route")).status_code == 404


@pytest.mark.asyncio
async def test_trip_list_and_metrics_reject_heavy_json_columns(client, test_db_session):
    _add_trip(ROUTE, [_behaviour(30)])
    trips = (await client.get("/api/trips", params={"vin": "MAPVIN"})).json()
    assert len(trips) == 1
    assert "route" not in trips[0]
    assert "behaviours" not in trips[0]

    for col in ("route", "behaviours"):
        assert (await client.get("/api/trips", params={"vin": "MAPVIN", "sort_by": col})).status_code == 400
        assert (await client.get("/api/vehicles/MAPVIN/trip_data", params={"metric": col})).status_code == 400


# --- Frontend toggle layers (run under node with a minimal Leaflet stand-in) --------------------


def _run_layer_toggles(script_body):
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    layers_js = ROOT / "frontend" / "static" / "js" / "tripsMapLayers.js"
    script = f"""
    const store = {{}};
    global.localStorage = {{ getItem: (k) => store[k] ?? null, setItem: (k, v) => {{ store[k] = v; }}, removeItem: (k) => delete store[k] }};
    const makeButton = (layer) => {{
        const classes = new Set(); const attrs = {{}}; let handler = null;
        return {{ dataset: {{ layer }}, disabled: false, title: '',
            classList: {{ toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c) }},
            setAttribute: (k, v) => {{ attrs[k] = v; }}, attrs,
            addEventListener: (_e, fn) => {{ handler = fn; }}, click: () => handler() }};
    }};
    const buttons = ['highway', 'overspeed', 'ev', 'events'].map(makeButton);
    const countEl = {{ textContent: '' }};
    const container = {{ querySelectorAll: () => buttons, querySelector: () => countEl }};
    const makeEl = (tag) => ({{
        tag, textContent: '', className: '', children: [],
        appendChild(child) {{ this.children.push(child); return child; }},
    }});
    global.document = {{
        getElementById: (id) => (id === 'map-layer-toggles' ? container : null),
        createElement: makeEl,
    }};
    class Group {{
        constructor(children) {{ this.children = children; }}
        getLayers() {{ return this.children; }}
        addTo(map) {{ map.layers.add(this); map.order.push(this); return this; }}
        bringToFront() {{ map.order = map.order.filter((l) => l !== this).concat(this); }}
        bringToBack() {{ map.order = [this].concat(map.order.filter((l) => l !== this)); }}
    }}
    global.L = {{
        polyline: (latLngs, style) => ({{ latLngs, style }}),
        circleMarker: (latLng, style) => ({{
            latLng, style, popupFn: null,
            bindPopup(fn) {{ this.popupFn = fn; return this; }},
        }}),
        featureGroup: (children) => new Group(children),
    }};
    global.window = {{
        hasCoordinates: (a, b) => typeof a === 'number' && typeof b === 'number' && Number.isFinite(a) && Number.isFinite(b),
        safeLocaleTimeString: (ts) => `time:${{ts}}`,
    }};
    const map = {{ layers: new Set(), order: [], hasLayer(l) {{ return this.layers.has(l); }},
        removeLayer(l) {{ this.layers.delete(l); this.order = this.order.filter((x) => x !== l); }} }};
    require({json.dumps(str(layers_js))});
    const toggles = new window.TripMapLayerToggles(map);
    const byName = Object.fromEntries(buttons.map((b) => [b.dataset.layer, b]));
    {script_body}
    """
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_layer_toggles_build_flagged_runs_and_distinguish_none_vs_unavailable():
    result = _run_layer_toggles(f"""
    const route = {json.dumps(ROUTE + [{"lat": 0.0, "lon": 3.0, "highway": False}, {"lat": 0.0, "lon": 4.0, "highway": "true"}])};
    toggles.setTripData(route, []);
    const runs = (name) => toggles.layers[name] ? toggles.layers[name].getLayers().map((p) => p.latLngs) : null;
    const first = {{
        highway: runs('highway'), overspeed: runs('overspeed'), ev: runs('ev'), events: runs('events'),
        titles: Object.fromEntries(buttons.map((b) => [b.dataset.layer, b.title])),
    }};

    // Legacy trip with route lacking is_ev and null behaviours, plus 0 highway segments.
    const legacyRoute = [
        {{ lat: 0.0, lon: 0.0, overspeed: false, highway: false }},
        {{ lat: 0.0, lon: 1.0, overspeed: false, highway: false }},
    ];
    toggles.setTripData(legacyRoute, null);
    const legacyTitles = Object.fromEntries(buttons.map((b) => [b.dataset.layer, b.title]));

    console.log(JSON.stringify({{ ...first, legacyTitles }}));
    """)
    assert result["highway"] == [[[0, 0], [0, 1], [0, 2]], [[0, 3], [0, 4]]]
    assert result["overspeed"] == [[[0, 1], [0, 2]]]
    assert result["ev"] == [[[0, 1], [0, 2]]]
    assert result["events"] is None
    assert result["titles"]["events"] == "None on this trip"
    assert result["legacyTitles"] == {
        "highway": "None on this trip",
        "overspeed": "None on this trip",
        "ev": "Not available for this trip",
        "events": "Not available for this trip",
    }


def test_layer_toggles_format_toyota_codes_good_flag_and_exact_vs_estimated_popups():
    result = _run_layer_toggles("""
    toggles.setTripData(null, [
        {
            lat: 55.70, lon: 13.19, estimated: false, type: 'B', good: false,
            ts: '2026-12-21T14:22:10+01:00',
            params: [{ name: 'distance', unit: 'meter', value: 94 }],
        },
        {
            lat: 55.71, lon: 13.20, estimated: true, type: 'A', good: true,
            ts: '2026-12-21T14:23:00+01:00',
            params: [],
        },
    ]);
    const markers = toggles.layers.events.getLayers();
    const serializePopup = (m) => {
        const el = m.popupFn();
        return el.children.filter((c) => c.tag !== 'br').map((c) => ({ tag: c.tag, text: c.textContent, cls: c.className }));
    };
    console.log(JSON.stringify({
        disabled: Object.fromEntries(buttons.map((b) => [b.dataset.layer, b.disabled])),
        colors: markers.map((m) => m.style.fillColor),
        popups: markers.map(serializePopup),
    }));
    """)
    # Even without a GPS route polyline, GPS-tagged driving events enable the Driving events toggle!
    # Positive markers (#17a2b8) are drawn first so coaching warnings (#f0ad4e) stack on top when close together.
    assert result["disabled"] == {"highway": True, "overspeed": True, "ev": True, "events": False}
    assert result["colors"] == ["#17a2b8", "#f0ad4e"]
    assert result["popups"][0] == [
        {"tag": "b", "text": "Acceleration", "cls": ""},
        {"tag": "span", "text": "Positive driving", "cls": ""},
        {"tag": "span", "text": "time:2026-12-21T14:23:00+01:00", "cls": ""},
        {"tag": "span", "text": "Approximate position", "cls": "map-event-note"},
    ]
    assert result["popups"][1] == [
        {"tag": "b", "text": "Braking", "cls": ""},
        {"tag": "span", "text": "Coaching tip", "cls": ""},
        {"tag": "span", "text": "time:2026-12-21T14:22:10+01:00", "cls": ""},
        {"tag": "span", "text": "Distance: 94 meter", "cls": ""},
    ]


def test_layer_toggles_skip_invalid_route_coordinates_without_crashing():
    result = _run_layer_toggles("""
    toggles.setTripData([
        { lat: 0, lon: 0, highway: false },
        { lat: null, lon: 1, highway: true },
        { lat: 0, lon: 2, highway: true },
        { lat: 0, lon: 3, highway: true },
    ], []);
    const runs = toggles.layers.highway ? toggles.layers.highway.getLayers().map((p) => p.latLngs) : null;
    console.log(JSON.stringify({ runs }));
    """)
    assert result["runs"] == [[[0, 2], [0, 3]]]


def test_layer_toggles_persist_state_and_keep_overspeed_above_ev():
    result = _run_layer_toggles(f"""
    toggles.setTripData({json.dumps(ROUTE)}, [{{ lat: 0, lon: 1, type: 'HARSH_BRAKING' }}]);
    byName.overspeed.click();
    byName.ev.click();
    byName.highway.click();
    byName.events.click();
    const order = map.order.map((g) => Object.keys(toggles.layers).find((k) => toggles.layers[k] === g));
    const shown = Object.keys(toggles.layers).filter((k) => map.hasLayer(toggles.layers[k]));
    byName.events.click();
    console.log(JSON.stringify({{
        order, shown, saved: JSON.parse(store.trip_map_layers), count: countEl.textContent,
        pressed: byName.overspeed.attrs['aria-pressed'], eventsShownAfterOff: map.hasLayer(toggles.layers.events),
    }}));
    """)
    assert result["order"] == ["highway", "ev", "overspeed", "events"]
    assert sorted(result["shown"]) == ["ev", "events", "highway", "overspeed"]
    assert result["saved"] == {"overspeed": True, "ev": True, "highway": True, "events": False}
    assert result["count"] == " (1)"
    assert result["pressed"] == "true"
    assert result["eventsShownAfterOff"] is False


def test_layer_toggles_restore_saved_state_on_next_trip():
    result = _run_layer_toggles(f"""
    store.trip_map_layers = JSON.stringify({{ highway: true }});
    const restored = new window.TripMapLayerToggles(map);
    restored.setTripData({json.dumps(ROUTE)}, []);
    console.log(JSON.stringify({{ highwayShown: map.hasLayer(restored.layers.highway), overspeedShown: map.hasLayer(restored.layers.overspeed) }}));
    """)
    assert result == {"highwayShown": True, "overspeedShown": False}
