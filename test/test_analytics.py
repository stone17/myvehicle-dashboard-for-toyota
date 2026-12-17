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


def _extract_sample_records():
    db = database.SessionLocal()
    try:
        extractor = TripRecordExtractor()
        orm_trips = (
            db.query(database.Trip)
            .filter(database.Trip.vin == "VIN_ANALYTICS")
            .order_by(database.Trip.start_timestamp.asc())
            .all()
        )
        return [extractor.extract(t) for t in orm_trips]
    finally:
        db.close()


def test_daily_aggregator_pads_explicit_bounds(test_db_session):
    """Explicit start/end bounds pad idle zero-trip days before the first and after the last trip."""
    _insert_sample_trips()
    records = _extract_sample_records()
    aggregator = DailyRecordAggregator()

    default_days = aggregator.aggregate(records)
    assert [d["date"] for d in default_days] == ["2026-05-01", "2026-05-02", "2026-05-03"]

    padded = aggregator.aggregate(records, start_date="2026-04-29", end_date="2026-05-05")
    assert [d["date"] for d in padded] == [
        "2026-04-29", "2026-04-30", "2026-05-01", "2026-05-02",
        "2026-05-03", "2026-05-04", "2026-05-05",
    ]
    for idle in (padded[0], padded[1], padded[-1]):
        assert idle["trip_count"] == 0
        assert idle["distance_km"] == 0.0
        assert idle["fuel_consumption_l_100km"] is None
        assert idle["score_global"] is None
    assert sum(d["trip_count"] for d in padded) == 3
    assert padded[2]["weekday"] == datetime.date(2026, 5, 1).weekday()

    only_start = aggregator.aggregate(records, start_date="2026-04-30")
    assert only_start[0]["date"] == "2026-04-30"
    assert only_start[-1]["date"] == "2026-05-03"

    assert aggregator.aggregate([], start_date="2026-04-29", end_date="2026-05-05") == []


@pytest.mark.asyncio
async def test_analytics_dataset_endpoint_date_bounds(client, test_db_session):
    """GET /api/analytics/dataset spans the requested range and combines bounds with filters."""
    from backend import time_utils
    from backend.config import config_manager

    _insert_sample_trips()

    resp = await client.get(
        "/api/analytics/dataset?vin=VIN_ANALYTICS&start_date=2026-04-28&end_date=2026-05-06"
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["trip_count"] == 3
    assert len(payload["daily"]) == 9
    assert payload["daily"][0]["date"] == "2026-04-28"
    assert payload["daily"][-1]["date"] == "2026-05-06"

    resp_filtered = await client.get(
        "/api/analytics/dataset?vin=VIN_ANALYTICS&start_date=2026-05-01&end_date=2026-05-02&countries=DE"
    )
    filtered = resp_filtered.json()
    assert filtered["trip_count"] == 2
    assert [d["date"] for d in filtered["daily"]] == ["2026-05-01", "2026-05-02"]

    # start_date without end_date pads up to "today" in the configured timezone
    resp_open = await client.get("/api/analytics/dataset?vin=VIN_ANALYTICS&start_date=2026-05-01")
    open_daily = resp_open.json()["daily"]
    assert open_daily[0]["date"] == "2026-05-01"
    assert open_daily[-1]["date"] == time_utils.get_local_today(config_manager).isoformat()

    bad_date = await client.get("/api/analytics/dataset?vin=VIN_ANALYTICS&start_date=05/01/2026")
    assert bad_date.status_code == 400


def test_mobile_drawer_opens_from_left_side():
    """Ensures the mobile navigation drawer slides in from the left side, not the right."""
    layout_css = (
        Path(__file__).resolve().parent.parent / "frontend" / "static" / "css" / "layout.css"
    ).read_text(encoding="utf-8")
    mobile_section = layout_css.split("@media (max-width: 768px)", 1)[1]
    assert "left: 0;" in mobile_section
    assert "transform: translateX(-100%);" in mobile_section
    assert "transform: translateX(100%);" not in mobile_section


def test_analytics_metrics_include_ev_time_and_single_axis_histogram():
    """Verifies EV Time metrics and single-axis histogram binning via Node."""
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")

    js_dir = Path(__file__).resolve().parent.parent / "frontend" / "static" / "js"
    charts_src = (js_dir / "analyticsCharts.js").read_text(encoding="utf-8")
    # DistributionChart must never define a secondary y1 axis
    dist_section = charts_src.split("class DistributionChart", 1)[1]
    assert "y1" not in dist_section

    script = f"""
    global.window = {{ appConfig: {{ unit_system: 'metric', timezone: 'UTC' }} }};
    require({json.dumps(str(js_dir / "units.js"))});
    require({json.dumps(str(js_dir / "analyticsMetrics.js"))});
    const engine = global.window.analyticsMetrics;
    const flags = engine.getUnitFlags();
    const defs = engine.getDefinitions(flags);
    if (!defs.ev_time_ratio_pct || !defs.ev_duration_min) {{
        throw new Error('Missing EV Time metrics');
    }}
    const trips = [
        {{ fuel_consumption_l_100km: 3.8, ev_time_ratio_pct: 62, ev_duration_min: 18, duration_min: 30, weekday: 0 }},
        {{ fuel_consumption_l_100km: 4.2, ev_time_ratio_pct: 55, ev_duration_min: 11, duration_min: 20, weekday: 0 }},
        {{ fuel_consumption_l_100km: 4.5, ev_time_ratio_pct: 48, ev_duration_min: 14, duration_min: 30, weekday: 2 }},
        {{ fuel_consumption_l_100km: 4.7, ev_time_ratio_pct: 45, ev_duration_min: 9, duration_min: 20, weekday: 3 }},
        {{ fuel_consumption_l_100km: 5.1, ev_time_ratio_pct: 38, ev_duration_min: 8, duration_min: 21, weekday: 4 }},
        {{ fuel_consumption_l_100km: 4.1, ev_time_ratio_pct: 58, ev_duration_min: 15, duration_min: 26, weekday: 5 }},
        {{ fuel_consumption_l_100km: 4.4, ev_time_ratio_pct: 52, ev_duration_min: 13, duration_min: 25, weekday: 6 }},
        {{ fuel_consumption_l_100km: 4.6, ev_time_ratio_pct: 50, ev_duration_min: 10, duration_min: 20, weekday: 1 }},
        {{ fuel_consumption_l_100km: 4.3, ev_time_ratio_pct: 54, ev_duration_min: 12, duration_min: 22, weekday: 1 }},
        {{ fuel_consumption_l_100km: 19.5, ev_time_ratio_pct: 5, ev_duration_min: 0.2, duration_min: 4, weekday: 2 }},
    ];
    const hist = engine.computeHistogram(trips, 'fuel_consumption_l_100km', defs, flags);
    const counted = hist.bins.reduce((s, b) => s + b.count, 0);
    if (hist.total !== 10 || counted !== 10) {{
        throw new Error(`Expected all 10 trips counted, got total=${{hist.total}}, sum=${{counted}}`);
    }}
    if (!hist.bins[hist.bins.length - 1].label.startsWith('≥')) {{
        throw new Error(`Expected upper outlier overflow bin, got ${{JSON.stringify(hist.bins)}}`);
    }}
    const evTimeAvg = engine.weightedMean(trips, 'ev_time_ratio_pct', defs, flags);
    if (!(evTimeAvg > 45 && evTimeAvg < 55)) {{
        throw new Error(`Unexpected weighted EV time share: ${{evTimeAvg}}`);
    }}
    """
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, f"Node test failed: {proc.stderr or proc.stdout}"


# --- Outdoor temperature analytics -------------------------------------------------------


def test_outside_temperature_extraction_and_duration_weighting(test_db_session):
    """outside_temp_c is extracted (0.0 kept), duration-weighted per day and overall, None when idle."""
    rows = [
        (201, datetime.datetime(2026, 1, 5, 8, 0), 1800, 0.0),
        (202, datetime.datetime(2026, 1, 5, 17, 0), 900, -6.0),
        (203, datetime.datetime(2026, 1, 7, 9, 0), 3600, 10.04),
        (204, datetime.datetime(2026, 1, 7, 12, 0), 600, None),
    ]
    database.insert_trips([
        database.Trip(
            id=trip_id, vin="VIN_TEMP", start_timestamp=start,
            end_timestamp=start + datetime.timedelta(seconds=dur), duration_seconds=dur,
            distance_km=10.0, outside_temp_c=temp,
        )
        for trip_id, start, dur, temp in rows
    ])
    db = database.SessionLocal()
    try:
        extractor = TripRecordExtractor()
        orm_trips = db.query(database.Trip).filter_by(vin="VIN_TEMP").order_by(database.Trip.start_timestamp).all()
        extracted = [extractor.extract(t) for t in orm_trips]
    finally:
        db.close()

    assert [t["outside_temp_c"] for t in extracted] == [0.0, -6.0, 10.0, None]

    daily = DailyRecordAggregator().aggregate(extracted)
    by_date = {d["date"]: d for d in daily}
    assert by_date["2026-01-05"]["outside_temp_c"] == pytest.approx(-2.0)  # (0*30 - 6*15) / 45
    assert by_date["2026-01-06"]["trip_count"] == 0
    assert by_date["2026-01-06"]["outside_temp_c"] is None
    assert by_date["2026-01-07"]["outside_temp_c"] == pytest.approx(10.0)

    summary = OverallSummaryAggregator().summarize(extracted)
    assert summary["weighted_outside_temp_c"] == pytest.approx(round(510 / 105, 2))
    assert OverallSummaryAggregator().summarize([])["weighted_outside_temp_c"] is None


@pytest.mark.parametrize(
    "unit_system, temp_c, expected",
    [
        ("metric", 0.0, 0.0),
        ("metric", -12.34, -12.3),
        ("imperial_uk", -5.0, -5.0),
        ("imperial_us", 0.0, 32.0),
        ("imperial_us", -40.0, -40.0),
        ("imperial_us", 21.5, 70.7),
        ("imperial_us", None, None),
    ],
)
def test_unit_converter_temperature(unit_system, temp_c, expected):
    from backend.units import UnitConverter

    result = UnitConverter.convert_temperature(temp_c, unit_system, round_digits=1)
    assert result == (pytest.approx(expected) if expected is not None else None)


def _run_node(script: str):
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, f"Node test failed: {proc.stderr or proc.stdout}"
    return proc.stdout


JS_DIR = Path(__file__).resolve().parent.parent / "frontend" / "static" / "js"


def _engine_prelude(unit_system: str) -> str:
    return f"""
    global.window = {{ appConfig: {{ unit_system: '{unit_system}', timezone: 'UTC' }} }};
    require({json.dumps(str(JS_DIR / "units.js"))});
    require({json.dumps(str(JS_DIR / "analyticsMetrics.js"))});
    const engine = global.window.analyticsMetrics;
    const flags = engine.getUnitFlags();
    const defs = engine.getDefinitions(flags);
    const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};
    """


@pytest.mark.parametrize(
    "unit_system, unit, expected",
    [("metric", "°C", 0.0), ("imperial_uk", "°C", 0.0), ("imperial_us", "°F", 32.0)],
)
def test_js_outdoor_temperature_metric_units(unit_system, unit, expected):
    _run_node(_engine_prelude(unit_system) + f"""
    const spec = defs.outside_temp_c;
    assert(spec && spec.category === 'environment', 'outside_temp_c metric missing');
    assert(spec.unit === '{unit}', `unexpected unit ${{spec.unit}}`);
    assert(engine.getCategoryLabel('environment') === 'Environment', 'environment category missing');
    const converted = engine.convertCanonicalValue(0.0, spec, flags);
    assert(converted === {expected}, `0 °C converted to ${{converted}}`);
    assert(engine.convertCanonicalValue(null, spec, flags) === null, 'null must stay null');
    assert(window.unitFormatter.convertTemperature(undefined) === null, 'undefined must stay null');
    """)


def test_js_histogram_bins_sub_zero_temperatures():
    _run_node(_engine_prelude("metric") + """
    const temps = [-10, -8, -6.5, -5, -3, -2, -1, 0, 1, 2.5, 3, 5];
    const trips = temps.map((t) => ({ outside_temp_c: t, duration_min: 20 }));
    const hist = engine.computeHistogram(trips, 'outside_temp_c', defs, flags);
    const counted = hist.bins.reduce((s, b) => s + b.count, 0);
    assert(hist.total === temps.length && counted === temps.length, `lost values: ${JSON.stringify(hist.bins)}`);
    assert(parseFloat(hist.bins[0].label) <= -10, `first bin does not reach -10: ${hist.bins[0].label}`);
    assert(!hist.bins[0].label.startsWith('<'), `no underflow bin expected: ${hist.bins[0].label}`);

    // Lower outliers below zero must not be clamped to 0
    const outlierTrips = [-30, ...Array.from({ length: 12 }, (_v, i) => -2 + i * 0.5)]
        .map((t) => ({ outside_temp_c: t }));
    const h2 = engine.computeHistogram(outlierTrips, 'outside_temp_c', defs, flags);
    assert(h2.bins[0].label.startsWith('<'), `expected an underflow bin: ${JSON.stringify(h2.bins)}`);
    assert(parseFloat(h2.bins[0].label.slice(1)) < 0, `underflow edge clamped to zero: ${h2.bins[0].label}`);
    assert(h2.bins.reduce((s, b) => s + b.count, 0) === 13, 'outlier histogram lost values');
    """)


def test_js_spearman_ranks_with_ties():
    _run_node(_engine_prelude("metric") + """
    const near = (a, b) => Math.abs(a - b) < 1e-9;
    assert(near(engine.spearman([1, 2, 3, 4], [1, 4, 9, 16]), 1), 'monotonic should be +1');
    assert(near(engine.spearman([1, 2, 3, 4], [10, 5, 2, 1]), -1), 'reverse should be -1');
    const ranks = engine.rankValues([10, 20, 20, 30]);
    assert(JSON.stringify(ranks) === '[1,2.5,2.5,4]', `average ties wrong: ${ranks}`);
    assert(engine.spearman([1, 2], [2, 1]) === null, 'n < 3 must be null');
    """)


CORRELATION_TRIPS_JS = """
    const trips = Array.from({ length: 12 }, (_v, i) => ({
        fuel_consumption_l_100km: 7 - i * 0.3 + (i % 2 ? 0.05 : 0),
        average_speed_kmh: 20 + i * 5,
        outside_temp_c: i % 3 === 0 ? null : i - 4,
        duration_min: 10 + (i % 4),
        distance_km: 5 + i,
        score_global: i < 2 ? 80 : null,
    }));
"""


def test_js_compute_correlations_single_target_default_fuel():
    _run_node(_engine_prelude("metric") + CORRELATION_TRIPS_JS + """
    const rows = engine.computeCorrelations(trips, 'fuel_consumption_l_100km', defs, flags);
    const keys = Object.keys(defs);
    assert(rows.length === keys.length - 1, `expected ${keys.length - 1} rows, got ${rows.length}`);
    assert(rows.every((r) => r.yKey === 'fuel_consumption_l_100km' && r.xKey !== r.yKey), 'target must be Y');
    const speed = rows.find((r) => r.xKey === 'average_speed_kmh');
    assert(speed.n === 12 && speed.pearsonR < -0.95, `speed r unexpected: ${speed.pearsonR}`);
    assert(Math.abs(speed.rSquared - speed.pearsonR ** 2) < 1e-12, 'rSquared mismatch');
    assert(speed.spearmanRho !== null && speed.slope < 0, 'rho/slope missing');
    assert(speed.strength.key === 'strong', 'strength should be strong');
    assert(speed.xSpec === defs.average_speed_kmh && speed.ySpec === defs.fuel_consumption_l_100km, 'specs missing');
    const temp = rows.find((r) => r.xKey === 'outside_temp_c');
    assert(temp.n === 8, `temperature pairs should skip nulls, got n=${temp.n}`);

    // Valid rows sorted by |r| desc, insufficient (n < 3) rows last
    const firstNull = rows.findIndex((r) => r.pearsonR === null);
    assert(firstNull > 0, 'expected some null rows at the end');
    assert(rows.slice(firstNull).every((r) => r.pearsonR === null), 'null rows must be at the bottom');
    const valid = rows.slice(0, firstNull).map((r) => Math.abs(r.pearsonR));
    assert(valid.every((v, i) => i === 0 || valid[i - 1] >= v), `not sorted by |r|: ${valid}`);
    const score = rows.find((r) => r.xKey === 'score_global');
    assert(score.n === 2 && score.pearsonR === null && score.rSquared === null && score.strength === null, 'n<3 row wrong');
    """)


def test_js_compute_correlations_all_pairs():
    _run_node(_engine_prelude("metric") + CORRELATION_TRIPS_JS + """
    const n = Object.keys(defs).length;
    const rows = engine.computeCorrelations(trips, 'all', defs, flags);
    assert(rows.length === n * (n - 1) / 2, `expected ${n * (n - 1) / 2} pairs, got ${rows.length}`);
    const seen = new Set(rows.map((r) => [r.xKey, r.yKey].sort().join('|')));
    assert(seen.size === rows.length, 'duplicate pairs');
    assert(rows.every((r) => r.xKey !== r.yKey), 'self pairs');
    assert(engine.computeCorrelations(trips, 'unknown_metric', defs, flags).length === 0, 'unknown target');
    """)


def test_correlation_panel_markup_and_script():
    root = Path(__file__).resolve().parent.parent
    html = (root / "frontend" / "templates" / "analytics.html").read_text(encoding="utf-8")
    assert 'id="correlation-target-metric"' in html
    assert 'id="compute-correlations-btn"' in html
    assert 'id="correlations-results-wrap"' in html
    assert "analyticsCorrelations.js" in html
    assert html.index("analytics-bottom-grid") < html.index("analytics-correlations-panel")
    page_js = (JS_DIR / "analytics.js").read_text(encoding="utf-8")
    assert "corrTarget: 'fuel_consumption_l_100km'" in page_js
    assert "corrTarget: [this.el.corrTarget, 'value']" in page_js
    assert "this.correlations.markStale()" in page_js


def test_menu_toggles_sit_on_left_side():
    root = Path(__file__).resolve().parent.parent
    base = (root / "frontend" / "templates" / "base.html").read_text(encoding="utf-8")
    topbar = base.split('id="mobile-topbar"', 1)[1]
    assert topbar.index('id="mobile-menu-toggle"') < topbar.index('class="mobile-topbar-title"')
    sidebar_top = base.split('class="sidebar-top"', 1)[1]
    assert sidebar_top.index('id="sidebar-toggle"') < sidebar_top.index('class="header-title"')

    css = (root / "frontend" / "static" / "css" / "layout.css").read_text(encoding="utf-8")
    desktop, mobile = css.split("@media (max-width: 768px)", 1)
    sidebar_rule = desktop.split(".sidebar-top {", 1)[1].split("}", 1)[0]
    assert "justify-content: flex-start;" in sidebar_rule
    collapsed_rule = desktop.split(".main-header.collapsed .sidebar-top {", 1)[1].split("}", 1)[0]
    assert "justify-content: center;" in collapsed_rule
    topbar_rule = mobile.split(".mobile-topbar {", 1)[1].split("}", 1)[0]
    assert "justify-content: flex-start;" in topbar_rule
    drawer_toggle = mobile.split(".main-header .sidebar-toggle-btn {", 1)[1].split("}", 1)[0]
    assert "display: flex;" in drawer_toggle and "display: none;" not in drawer_toggle

    utils_js = (JS_DIR / "utils.js").read_text(encoding="utf-8")
    handler = utils_js.split("this.desktopToggle?.addEventListener('click'", 1)[1].split("});", 1)[0]
    assert "this.mobileQuery.matches" in handler and "this.setMobileOpen(false)" in handler


SEEDED_RANDOM_JS = """
    let seed = 42;
    const rnd = () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; };
"""


def test_js_scatter_outliers_screenshot_scenario():
    """~3,000 trips at 0–12 L/100km plus cold-start micro-trips up to 222 L/100km vs EV Time Share."""
    _run_node(_engine_prelude("metric") + SEEDED_RANDOM_JS + """
    const xSpec = defs.fuel_consumption_l_100km;
    const ySpec = defs.ev_time_ratio_pct;
    const pts = [];
    for (let i = 0; i < 2980; i++) {
        const x = rnd() * 12;
        pts.push({ x, y: Math.min(100, Math.max(0, 95 - x * 7.5 + (rnd() - 0.5) * 30)) });
    }
    [45, 68, 123, 150, 188, 222].forEach((x) => pts.push({ x, y: 0 }));

    // Backward compatible call: nothing filtered, outliers collapse the binned curve
    const raw = engine.analyzeScatter(pts);
    assert(raw.n === pts.length && raw.totalCount === pts.length && raw.excludedCount === 0, 'raw must keep all');
    assert(raw.binnedCurve.length < 4, `raw curve expected collapsed: ${raw.binnedCurve.length}`);
    assert(raw.regression.predict(222) < -100, 'scenario must reproduce the runaway trendline');

    // Unclipped trend would reach -380 %: the clipped segment stays inside [0, 100]
    const seg = engine.clipTrendlineSegment(raw.regression, raw.points, xSpec, ySpec);
    assert(seg.length === 2, 'expected a visible trend segment');
    assert(seg.every((p) => p.y >= 0 && p.y <= 100), `trend escaped 0–100 %: ${JSON.stringify(seg)}`);
    assert(seg[0].x < seg[1].x && seg[1].x < 222, `segment must stop at y = 0: ${JSON.stringify(seg)}`);

    const fenced = engine.analyzeScatter(pts, { excludeOutliers: true, xSpec, ySpec });
    assert(fenced.excludedCount >= 2 && fenced.totalCount === pts.length, `excluded ${fenced.excludedCount}`);
    assert(fenced.n === pts.length - fenced.excludedCount, 'n must count inliers only');
    assert(fenced.points.every((p) => p.x <= 12), 'a micro-trip outlier survived');
    assert(fenced.n >= 2980, `normal trips were dropped: n=${fenced.n}`);
    assert(fenced.binnedCurve.length >= 4, `curve still collapsed: ${fenced.binnedCurve.length}`);
    assert(Math.abs(fenced.pearsonR) > Math.abs(raw.pearsonR) + 0.2, `r did not recover: ${raw.pearsonR} -> ${fenced.pearsonR}`);
    assert(fenced.spearmanRho !== null, 'spearman missing');
    const fSeg = engine.clipTrendlineSegment(fenced.regression, fenced.points, xSpec, ySpec);
    assert(fSeg.length === 2 && fSeg.every((p) => p.y >= 0 && p.y <= 100), 'fenced trend escaped bounds');
    """)


def test_js_trendline_clipping_edge_cases():
    _run_node(_engine_prelude("metric") + """
    const pct = defs.ev_time_ratio_pct;
    const temp = defs.outside_temp_c;
    const pts = [{ x: 0, y: 10 }, { x: 5, y: 20 }, { x: 10, y: 30 }];
    const reg = engine.linearRegression(pts.map((p) => p.x), pts.map((p) => p.y));
    const seg = engine.clipTrendlineSegment(reg, pts, temp, temp);
    assert(seg.length === 2 && seg[0].x === 0 && seg[1].x === 10, `in-box line must span X: ${JSON.stringify(seg)}`);
    assert(Math.abs(seg[0].y - 10) < 1e-9 && Math.abs(seg[1].y - 30) < 1e-9, 'in-box line must be untouched');
    assert(engine.clipTrendlineSegment(null, pts, pct, pct).length === 0, 'null regression');
    assert(engine.clipTrendlineSegment(reg, [{ x: 1, y: 1 }, { x: 1, y: 2 }], pct, pct).length === 0, 'zero X span');
    const flat = { slope: 0, intercept: 500, predict: () => 500 };
    assert(engine.clipTrendlineSegment(flat, pts, pct, pct).length === 0, 'line outside box must vanish');

    // Large arrays must not overflow the call stack (no spread into Math.min/max)
    const big = Array.from({ length: 200000 }, (_v, i) => ({ x: i % 97, y: (i % 89) + 1 }));
    const bigSeg = engine.clipTrendlineSegment({ slope: 1, intercept: 0 }, big, pct, pct);
    assert(bigSeg.length === 2 && bigSeg[1].y <= 100, 'large array clip failed');

    const b = (spec) => JSON.stringify(engine.getPhysicalBounds(spec));
    assert(b(defs.ev_ratio_pct) === '{"min":0,"max":100}', 'percent bounds');
    assert(b(defs.score_global) === '{"min":0,"max":100}', 'points bounds');
    assert(engine.getPhysicalBounds(defs.distance_km).max === Infinity && engine.getPhysicalBounds(defs.distance_km).min === 0, 'distance');
    assert(engine.getPhysicalBounds(temp).min === -Infinity, 'temperature unbounded');
    assert(engine.getPhysicalBounds(null).max === Infinity, 'default unbounded');
    """)


def test_js_axis_fence_distribution_shapes():
    _run_node(_engine_prelude("metric") + SEEDED_RANDOM_JS + """
    const inside = (vals, f) => vals.filter((v) => v >= f.lo && v <= f.hi).length;

    // Zero-inflated percentage: 85 % zeros, 15 % highway trips at 70–95 % are all kept
    const hw = [...Array(170).fill(0), ...Array.from({ length: 30 }, (_v, i) => 70 + (i % 26))];
    const hwFence = engine.computeAxisFence(hw, defs.highway_ratio_pct);
    assert(hwFence.lo === 0 && hwFence.hi === 100, `percent must not be trimmed: ${JSON.stringify(hwFence)}`);

    // Zero-inflated distance: IQR = 0, decile guard keeps 1–20 km trips but drops 180 km spikes
    const ev = [...Array(300).fill(0), ...Array.from({ length: 100 }, (_v, i) => 1 + (i % 20)), 180, 180];
    const evFence = engine.computeAxisFence(ev, defs.ev_distance_km);
    assert(evFence.lo === 0, `distance fence below physical min: ${evFence.lo}`);
    assert(evFence.hi >= 20 && evFence.hi < 180, `EV distance fence wrong: ${JSON.stringify(evFence)}`);

    // Clean temperatures -10 .. +30 °C: nothing excluded
    const temps = Array.from({ length: 400 }, () => -10 + rnd() * 40);
    assert(inside(temps, engine.computeAxisFence(temps, defs.outside_temp_c)) === temps.length, 'temps trimmed');

    // Clean normal-ish distribution: nothing excluded
    const normal = Array.from({ length: 2000 }, () => 50 + (rnd() + rnd() + rnd() + rnd() - 2) * 10);
    assert(inside(normal, engine.computeAxisFence(normal, defs.average_speed_kmh)) === normal.length, 'normal trimmed');

    // Small sample with a single spike: spike excluded
    const small = [5.0, 5.2, 5.4, 5.5, 5.6, 5.7, 5.8, 5.9, 6.0, 19.5];
    const sFence = engine.computeAxisFence(small, defs.fuel_consumption_l_100km);
    assert(inside(small, sFence) === 9 && sFence.hi < 19.5, `spike kept: ${JSON.stringify(sFence)}`);

    // Skewed consumption sample with 45–222 L/100km spikes keeps >= 98 % of normal trips
    const skewed = Array.from({ length: 3000 }, () => 3 + Math.pow(rnd(), 2) * 9 + rnd() * 2);
    const spiky = [...skewed, 45, 80, 123, 222];
    const kFence = engine.computeAxisFence(spiky, defs.fuel_consumption_l_100km);
    assert(kFence.hi < 45, `spikes kept: ${JSON.stringify(kFence)}`);
    assert(inside(skewed, kFence) >= 0.98 * skewed.length, 'too many normal trips excluded');

    // Fewer than 8 values or zero spread: physical bounds only
    const few = engine.computeAxisFence([1, 2, 300], defs.distance_km);
    assert(few.lo === 0 && few.hi === Infinity, 'n < 8 must not fence');
    const constant = engine.computeAxisFence(Array(20).fill(4), defs.distance_km);
    assert(constant.lo === 0 && constant.hi === Infinity, 'zero spread must not fence');

    // filterPairOutliers falls back when fewer than 3 points survive
    const tiny = [{ x: 1, y: 1 }, { x: 2, y: 2 }];
    const fb = engine.filterPairOutliers(tiny, defs.distance_km, defs.distance_km);
    assert(fb.points === tiny && fb.excludedCount === 0, 'fallback expected');
    """)


def test_js_compute_correlations_exclude_outliers():
    _run_node(_engine_prelude("metric") + SEEDED_RANDOM_JS + """
    const trips = Array.from({ length: 400 }, (_v, i) => {
        const fuel = 3 + rnd() * 6;
        return {
            fuel_consumption_l_100km: fuel,
            average_speed_kmh: 120 - fuel * 10 + (rnd() - 0.5) * 8,
            distance_km: 10 + rnd() * 20,
            duration_min: 15 + rnd() * 20,
        };
    });
    trips.push({ fuel_consumption_l_100km: 222, average_speed_kmh: 5, distance_km: 0.3, duration_min: 3 });
    trips.push({ fuel_consumption_l_100km: 150, average_speed_kmh: 4, distance_km: 0.2, duration_min: 2 });

    const target = 'fuel_consumption_l_100km';
    const plain = engine.computeCorrelations(trips, target, defs, flags);
    const off = engine.computeCorrelations(trips, target, defs, flags, { excludeOutliers: false });
    const on = engine.computeCorrelations(trips, target, defs, flags, { excludeOutliers: true });
    const speed = (rows) => rows.find((r) => r.xKey === 'average_speed_kmh');
    assert(speed(plain).n === 402 && speed(plain).excludedCount === 0, 'default must not filter');
    assert(speed(off).pearsonR === speed(plain).pearsonR, 'explicit false must match default');
    assert(speed(on).excludedCount >= 2 && speed(on).n === 402 - speed(on).excludedCount, 'outliers not excluded');
    assert(Math.abs(speed(on).pearsonR) > Math.abs(speed(off).pearsonR), 'fenced r should be stronger');

    // Row r/n must equal what Factor Comparison computes for the same pair
    const pts = trips.map((t) => ({
        x: engine.extractDisplayValue(t, 'average_speed_kmh', defs, flags),
        y: engine.extractDisplayValue(t, target, defs, flags),
    }));
    const scatter = engine.analyzeScatter(pts, {
        excludeOutliers: true, xSpec: defs.average_speed_kmh, ySpec: defs[target],
    });
    assert(scatter.n === speed(on).n && Math.abs(scatter.pearsonR - speed(on).pearsonR) < 1e-12, 'panel/scatter mismatch');
    """)


def test_outlier_toggle_markup_and_wiring():
    root = Path(__file__).resolve().parent.parent
    html = (root / "frontend" / "templates" / "analytics.html").read_text(encoding="utf-8")
    scatter_toggles = html.split('id="scatter-show-trendline"', 1)[1].split("factor-scatter-chart", 1)[0]
    assert '<input type="checkbox" id="scatter-exclude-outliers" checked>' in scatter_toggles
    corr_controls = html.split('id="correlation-target-metric"', 1)[1].split("correlations-results-wrap", 1)[0]
    assert '<input type="checkbox" id="correlation-exclude-outliers" checked>' in corr_controls
    assert html.count('data-i18n="analytics.hide_outliers"') == 2

    page_js = (JS_DIR / "analytics.js").read_text(encoding="utf-8")
    assert "excludeOutliers: true," in page_js and "corrExcludeOutliers: true," in page_js
    assert "excludeOutliers: [this.el.excludeOutliers, 'checked']" in page_js
    assert "corrExcludeOutliers: [this.el.corrExcludeOutliers, 'checked']" in page_js
    assert "excludeOutliers: this.el.excludeOutliers.checked" in page_js
    assert "analytics.outliers_hidden" in page_js
    pair = page_js.split("plotCorrelationPair(row) {", 1)[1].split("renderAll()", 1)[0]
    assert pair.index("this.el.excludeOutliers.checked = this.el.corrExcludeOutliers.checked") < pair.index("this.saveState()")

    corr_js = (JS_DIR / "analyticsCorrelations.js").read_text(encoding="utf-8")
    assert "excludeOutliersCheckbox" in corr_js
    assert "excludeOutliers: Boolean(this.excludeOutliersCheckbox?.checked)" in corr_js

    charts_js = (JS_DIR / "analyticsCharts.js").read_text(encoding="utf-8")
    scatter = charts_js.split("class FactorScatterChart", 1)[1].split("class DistributionChart", 1)[0]
    assert "clipTrendlineSegment" in scatter and "afterDataLimits" in scatter
    assert "legend: { display: false }" in scatter
    assert "Math.min(..." not in scatter and "Math.max(..." not in scatter

    for lang in ("en", "de", "es", "fr", "nl"):
        data = json.loads((root / "frontend" / "static" / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
        assert data["analytics"]["hide_outliers"]
        assert "{count}" in data["analytics"]["outliers_hidden"]
