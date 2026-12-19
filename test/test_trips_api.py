import datetime

import pytest

from backend import database

PLACEHOLDER = database.Trip.GEOCODING_PLACEHOLDER


def _add_trips(rows):
    db = database.SessionLocal()
    try:
        for idx, row in enumerate(rows, start=1):
            db.add(
                database.Trip(
                    id=idx,
                    vin=row.get("vin", "SORTVIN"),
                    start_timestamp=datetime.datetime(2026, 6, idx, 8, 0),
                    end_timestamp=datetime.datetime(2026, 6, idx, 9, 0),
                    start_address=row.get("start_address", "Start"),
                    end_address=row.get("end_address", "End"),
                    distance_km=row.get("distance_km", 10.0),
                    distance_mi=row.get("distance_mi"),
                    fuel_consumption_l_100km=row.get("fuel"),
                    mpg=row.get("mpg"),
                    outside_temp_c=row.get("temp"),
                )
            )
        db.commit()
    finally:
        db.close()


SORT_ROWS = [
    {"fuel": 5.0, "mpg": 47.0, "distance_km": 30.0, "distance_mi": 18.6},
    {"fuel": None, "mpg": None, "distance_km": 10.0, "distance_mi": 6.2},
    {"fuel": 7.5, "mpg": 31.4, "distance_km": 50.0, "distance_mi": 31.1},
    {"fuel": 3.2, "mpg": 0.0, "distance_km": None, "distance_mi": None},
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "direction, expected",
    [("asc", [3.2, 5.0, 7.5, None]), ("desc", [7.5, 5.0, 3.2, None])],
)
async def test_trips_sort_metric_consumption_follows_arrow_nulls_last(
    client, test_db_session, direction, expected
):
    _add_trips(SORT_ROWS)
    resp = await client.get(
        f"/api/trips?vin=SORTVIN&sort_by=fuel_consumption_l_100km&sort_direction={direction}"
    )
    assert resp.status_code == 200
    assert [t["fuel_consumption_l_100km"] for t in resp.json()] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "direction, expected_ids",
    [("asc", [3, 1, 2, 4]), ("desc", [1, 3, 2, 4])],
)
async def test_trips_sort_imperial_mpg_column(client, test_db_session, direction, expected_ids):
    """Imperial consumption sorts by the stored MPG column; NULL and 0 MPG rank last."""
    _add_trips(SORT_ROWS)
    resp = await client.get(
        "/api/trips?vin=SORTVIN&sort_by=fuel_consumption_l_100km"
        f"&sort_direction={direction}&unit_system=imperial_us"
    )
    assert resp.status_code == 200
    ids = [t["id"] for t in resp.json()]
    assert ids[:2] == expected_ids[:2]
    assert set(ids[2:]) == set(expected_ids[2:])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "direction, expected_ids",
    [("asc", [2, 1, 3, 4]), ("desc", [3, 1, 2, 4])],
)
async def test_trips_sort_imperial_distance(client, test_db_session, direction, expected_ids):
    """Imperial distance sorts by the stored distance_mi column with NULLs last."""
    _add_trips(SORT_ROWS)
    resp = await client.get(
        f"/api/trips?vin=SORTVIN&sort_by=distance_km&sort_direction={direction}&unit_system=imperial_uk"
    )
    assert resp.status_code == 200
    assert [t["id"] for t in resp.json()] == expected_ids


@pytest.mark.asyncio
async def test_trips_sort_rejects_invalid_parameters(client, test_db_session):
    bad_column = await client.get("/api/trips?vin=SORTVIN&sort_by=1;DROP TABLE trips")
    assert bad_column.status_code == 400
    bad_direction = await client.get("/api/trips?vin=SORTVIN&sort_direction=sideways")
    assert bad_direction.status_code == 400


@pytest.mark.asyncio
async def test_geocode_status_counts_pending_start_or_end(client, test_db_session):
    _add_trips(
        [
            {"start_address": PLACEHOLDER, "end_address": PLACEHOLDER},
            {"start_address": "Main St 1", "end_address": PLACEHOLDER},
            {"start_address": "Main St 1", "end_address": "Market Sq 2"},
        ]
    )
    resp = await client.get("/api/geocode_status")
    assert resp.status_code == 200
    assert resp.json() == {"pending": 2, "total": 3}


TEMP_ROWS = [
    {"temp": 4.5},
    {"temp": None},
    {"temp": -7.25},
    {"temp": 0.0},
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "direction, expected",
    [("asc", [-7.25, 0.0, 4.5, None]), ("desc", [4.5, 0.0, -7.25, None])],
)
async def test_trips_sort_by_outside_temperature_nulls_last(client, test_db_session, direction, expected):
    _add_trips(TEMP_ROWS)
    resp = await client.get(
        f"/api/trips?vin=SORTVIN&sort_by=outside_temp_c&sort_direction={direction}"
    )
    assert resp.status_code == 200
    assert [t["outside_temp_c"] for t in resp.json()] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unit_system, header, expected",
    [
        ("metric", "outside_temp_c", {"4.5", "", "-7.2", "0.0"}),
        ("imperial_uk", "outside_temp_c", {"4.5", "", "-7.2", "0.0"}),
        ("imperial_us", "outside_temp_f", {"40.1", "", "18.9", "32.0"}),
    ],
)
async def test_csv_export_includes_outside_temperature(client, test_db_session, unit_system, header, expected):
    _add_trips(TEMP_ROWS)
    resp = await client.get(f"/api/export/trips.csv?vin=SORTVIN&unit_system={unit_system}")
    assert resp.status_code == 200
    lines = [line.split(";") for line in resp.text.strip().splitlines()]
    col = lines[0].index(header)
    assert {row[col] for row in lines[1:]} == expected


def test_trips_template_and_table_support_outside_temperature():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    html = (root / "frontend" / "templates" / "trips.html").read_text(encoding="utf-8")
    assert '<input type="checkbox" data-column="outside-temp">' in html  # unchecked by default
    assert 'data-sort="outside_temp_c"' in html
    assert 'data-unit-type="temperature"' in html
    table_js = (root / "frontend" / "static" / "js" / "tripsTable.js").read_text(encoding="utf-8")
    assert 'colspan="28"' in table_js
    assert "cb.defaultChecked" in table_js
    assert table_js.count('data-column="outside-temp"') == 2


def test_trips_table_header_taps_sort_instead_of_dragging():
    """On touch screens dragging needs a hold, so a slightly moving tap still sorts."""
    import json
    import shutil
    import subprocess
    from pathlib import Path

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    table_js = Path(__file__).resolve().parent.parent / "frontend" / "static" / "js" / "tripsTable.js"
    script = f"""
    const header = {{ addEventListener() {{}}, querySelectorAll: () => [], querySelector: () => null }};
    let options = null;
    global.window = {{}};
    global.localStorage = {{ getItem: () => null }};
    global.document = {{ getElementById: (id) => (id === 'trip-table-header-row' ? header : null) }};
    global.Sortable = class {{ constructor(el, opts) {{ options = opts; }} }};
    require({json.dumps(str(table_js))});
    const table = new window.TripsTableController();
    table.init();
    console.log(JSON.stringify(options));
    """
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    options = json.loads(proc.stdout)
    assert options["delay"] >= 200
    assert options["delayOnTouchOnly"] is True
    assert options["touchStartThreshold"] >= 5
