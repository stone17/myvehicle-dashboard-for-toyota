import datetime
import json
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from backend import database
from backend.mileage import (
    DailyDistanceSeries,
    MileageService,
    PaceCalculator,
    SeasonalProfile,
    ServiceForecaster,
    ServicePlanResolver,
    add_months,
    normalize_categories,
)

TODAY = datetime.date(2026, 6, 30)
ROOT = Path(__file__).resolve().parent.parent
JS_DIR = ROOT / "frontend" / "static" / "js"


def _daily(start: datetime.date, km_per_day, days: int):
    """Calendar-filled series; km_per_day is a number or a callable(date) -> km."""
    rows = []
    for i in range(days):
        day = start + datetime.timedelta(days=i)
        km = km_per_day(day) if callable(km_per_day) else km_per_day
        rows.append({"date": day.isoformat(), "distance_km": float(km)})
    return rows


def _plan(**overrides):
    plan = {
        "interval_km": 15000.0,
        "interval_months": 12,
        "warn_days": 30,
        "warn_km": 1000.0,
        "notify": True,
        "anchor_km": None,
        "anchor_date": None,
        "anchor_source": None,
        "configured": {},
        "defaults": {},
        "history_categories": ["MNT"],
        "history_anchor": None,
    }
    plan.update(overrides)
    return plan


def _driving(windows, seasonal=None):
    return {"windows": windows, "seasonal": seasonal}


def _add_trip(trip_id, vin, start, distance_km):
    db = database.SessionLocal()
    try:
        db.add(database.Trip(id=trip_id, vin=vin, start_timestamp=start, distance_km=distance_km))
        db.commit()
    finally:
        db.close()


def _add_reading(vin, odometer, timestamp=datetime.datetime(2026, 6, 30, 7, 0)):
    db = database.SessionLocal()
    try:
        db.add(database.VehicleReading(vin=vin, odometer=odometer, timestamp=timestamp))
        db.commit()
    finally:
        db.close()


# --- Pure helpers ------------------------------------------------------------------


@pytest.mark.parametrize(
    "start, months, expected",
    [
        (datetime.date(2026, 1, 31), 1, datetime.date(2026, 2, 28)),
        (datetime.date(2028, 1, 31), 1, datetime.date(2028, 2, 29)),
        (datetime.date(2026, 3, 15), 12, datetime.date(2027, 3, 15)),
        (datetime.date(2026, 11, 30), 3, datetime.date(2027, 2, 28)),
    ],
)
def test_add_months_clamps_to_month_end(start, months, expected):
    assert add_months(start, months) == expected


def test_pace_windows_use_available_history_and_need_two_weeks():
    daily = _daily(TODAY - datetime.timedelta(days=99), 10.0, 60) + _daily(
        TODAY - datetime.timedelta(days=39), 40.0, 40
    )
    pace = PaceCalculator.compute(daily, TODAY)
    assert pace["30"] == pytest.approx(40.0)
    assert pace["90"] == pytest.approx((50 * 10 + 40 * 40) / 90, abs=0.01)
    # Only 100 days exist: the 365-day pace averages over what is there.
    assert pace["365"] == pytest.approx((60 * 10 + 40 * 40) / 100, abs=0.01)
    assert PaceCalculator.primary(pace) == {"window_days": 90, "km_per_day": pace["90"]}

    short = PaceCalculator.compute(_daily(TODAY - datetime.timedelta(days=9), 50.0, 10), TODAY)
    assert short == {"30": None, "90": None, "365": None}
    assert PaceCalculator.primary(short) is None


def test_seasonal_profile_needs_a_year_and_captures_summer():
    def summer_heavy(day):
        return 80.0 if day.month in (6, 7, 8) else 20.0

    assert SeasonalProfile.compute(_daily(TODAY - datetime.timedelta(days=199), summer_heavy, 200), TODAY) is None

    daily = _daily(TODAY - datetime.timedelta(days=729), summer_heavy, 730)
    profile = SeasonalProfile.compute(daily, TODAY)
    mean_rate = (3 * 80 + 9 * 20) / 12
    assert profile["factors"][6] == pytest.approx(80 / mean_rate, abs=0.01)
    assert profile["factors"][0] == pytest.approx(20 / mean_rate, abs=0.01)
    assert profile["km_per_day_by_month"][7] == pytest.approx(80.0)


def test_seasonal_projection_reaches_threshold_sooner_in_summer():
    factors = [0.5] * 12
    for month_idx in (5, 6, 7):  # June, July, August
        factors[month_idx] = 2.5
    start = datetime.date(2026, 5, 31)
    seasonal = SeasonalProfile.project_date(3000, 30.0, factors, start)
    flat = ServiceForecaster.project_date(3000, 30.0, start)
    assert flat == start + datetime.timedelta(days=100)
    # 75 km/day in June: 3000 km take 40 days instead of 100.
    assert seasonal == start + datetime.timedelta(days=40)
    assert SeasonalProfile.project_date(0, 30.0, factors, start) == start
    assert SeasonalProfile.project_date(100, None, factors, start) is None


# --- Forecast rules ------------------------------------------------------------------


def test_forecast_without_anchor_uses_interval_multiples():
    pace = {"30": 50.0, "90": 40.0, "365": 30.0}
    result = ServiceForecaster().forecast(_plan(), 41000.0, _driving(pace), TODAY)
    assert result["next_due_km"] == 45000.0
    assert result["remaining_km"] == 4000.0
    assert result["projection_method"] == "flat"
    assert result["projected_date"] == (TODAY + datetime.timedelta(days=100)).isoformat()
    assert result["projected_earliest"] == (TODAY + datetime.timedelta(days=80)).isoformat()
    assert result["projected_latest"] == (TODAY + datetime.timedelta(days=134)).isoformat()
    assert result["time_due_date"] is None
    assert result["due_reason"] == "distance"
    assert result["status"] == "ok"


def test_forecast_prefers_seasonal_expectation_and_warns_on_earliest_date():
    factors = [1.0] * 12
    factors[6] = 3.0  # July is three times as busy as an average month
    pace = {"30": 20.0, "90": 20.0, "365": 20.0}
    result = ServiceForecaster().forecast(
        _plan(warn_days=20), 44000.0, _driving(pace, {"factors": factors}), TODAY
    )
    assert result["projection_method"] == "seasonal"
    # 1000 km at 60 km/day in July -> 17 days instead of 50 at the flat pace.
    assert result["projected_seasonal"] == (TODAY + datetime.timedelta(days=17)).isoformat()
    assert result["projected_date"] == result["projected_seasonal"]
    assert result["projected_by_window"]["90"] == (TODAY + datetime.timedelta(days=50)).isoformat()
    assert result["status"] == "due_soon"


def test_forecast_time_limit_and_overdue_rules():
    pace = {"30": 10.0, "90": 10.0, "365": 10.0}
    forecaster = ServiceForecaster()

    by_time = forecaster.forecast(
        _plan(anchor_km=40000.0, anchor_date=datetime.date(2025, 8, 15), warn_days=10),
        45000.0,
        _driving(pace),
        TODAY,
    )
    assert by_time["next_due_km"] == 55000.0
    assert by_time["time_due_date"] == "2026-08-15"
    assert by_time["due_date"] == "2026-08-15"
    assert by_time["due_reason"] == "time"
    assert by_time["days_until_due"] == 46
    assert by_time["status"] == "ok"

    overdue_km = forecaster.forecast(_plan(anchor_km=30000.0), 45200.0, _driving(pace), TODAY)
    assert overdue_km["remaining_km"] == -200.0
    assert overdue_km["status"] == "overdue"

    overdue_time = forecaster.forecast(
        _plan(anchor_date=datetime.date(2025, 6, 1)), None, _driving(pace), TODAY
    )
    assert overdue_time["status"] == "overdue"

    near_km = forecaster.forecast(_plan(), 44100.0, _driving({"30": None, "90": None, "365": None}), TODAY)
    assert near_km["projected_date"] is None
    assert near_km["status"] == "due_soon"

    unknown = forecaster.forecast(_plan(), None, _driving(pace), TODAY)
    assert unknown["status"] == "unknown"


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, ["MNT"]),
        ("mnt, Tyr ,,MNT", ["MNT", "TYR"]),
        (["mnt", " ins "], ["MNT", "INS"]),
        ([], []),
        (42, ["MNT"]),
    ],
)
def test_normalize_categories(value, expected):
    assert normalize_categories(value) == expected


# --- Database backed pieces -------------------------------------------------------------


def test_daily_series_fills_calendar_and_sums_vehicles(test_db_session):
    _add_trip(1, "VIN_A", datetime.datetime(2026, 6, 25, 8, 0), 12.0)
    _add_trip(2, "VIN_A", datetime.datetime(2026, 6, 25, 18, 0), 8.0)
    _add_trip(3, "VIN_A", datetime.datetime(2026, 6, 28, 9, 0), 30.0)
    _add_trip(4, "VIN_B", datetime.datetime(2026, 6, 26, 9, 0), 5.0)

    db = database.SessionLocal()
    try:
        series = DailyDistanceSeries()
        vin_a = series.build(db, "VIN_A", TODAY)
        both = series.build(db, "all", TODAY)
        none = series.build(db, "VIN_MISSING", TODAY)
    finally:
        db.close()

    assert [d["date"] for d in vin_a] == [f"2026-06-{day}" for day in range(25, 31)]
    assert [d["distance_km"] for d in vin_a] == [20.0, 0.0, 0.0, 30.0, 0.0, 0.0]
    assert [d["distance_km"] for d in both] == [20.0, 5.0, 0.0, 30.0, 0.0, 0.0]
    assert none == []


def test_plan_resolver_prefers_config_then_service_history(test_db_session):
    db = database.SessionLocal()
    try:
        db.add(database.ServiceHistory(
            id="old", vin="VIN_S", service_date=datetime.datetime(2025, 1, 10), mileage=10000, unit="km",
            service_category="MNT",
        ))
        db.add(database.ServiceHistory(
            id="new", vin="VIN_S", service_date=datetime.datetime(2025, 9, 1), mileage=18641.0, unit="mi",
            service_category=" mnt ",
        ))
        # Newest record, but not a periodic service: must be ignored with the default categories.
        db.add(database.ServiceHistory(
            id="tyres", vin="VIN_S", service_date=datetime.datetime(2025, 11, 2), mileage=32500, unit="km",
            service_category="TYR",
        ))
        db.commit()

        resolver = ServicePlanResolver()
        plan = resolver.resolve(db, "VIN_S")
        assert plan["history_categories"] == ["MNT"]
        assert plan["anchor_source"] == "service_history"
        assert plan["anchor_km"] == pytest.approx(30000.0, abs=1.0)
        assert plan["anchor_date"] == datetime.date(2025, 9, 1)
        assert plan["history_anchor"]["category"] == " mnt "
        assert plan["interval_km"] == 15000.0

        with patch.object(resolver.config_mgr, "settings", {"service_reminder": {"history_categories": []}}):
            any_record = resolver.resolve(db, "VIN_S")
        assert any_record["anchor_km"] == 32500.0

        with patch.object(resolver.config_mgr, "settings", {"service_reminder": {"history_categories": "XYZ"}}):
            no_match = resolver.resolve(db, "VIN_S")
        assert no_match["anchor_source"] is None and no_match["history_anchor"] is None

        summary = resolver.history_category_summary(db)
        assert {row["category"]: row["count"] for row in summary} == {"MNT": 1, " mnt ": 1, "TYR": 1}

        settings = {"service_reminder": {
            "interval_km": 15000,
            "vehicles": {"VIN_S": {"interval_km": 10000, "last_service_km": 31000, "last_service_date": "2026-01-05"}},
        }}
        with patch.object(resolver.config_mgr, "settings", settings):
            configured = resolver.resolve(db, "VIN_S")
        assert configured["anchor_source"] == "config"
        assert configured["anchor_km"] == 31000.0
        assert configured["anchor_date"] == datetime.date(2026, 1, 5)
        assert configured["interval_km"] == 10000.0
        assert configured["interval_months"] == 12
    finally:
        db.close()


def test_mileage_service_builds_series_pace_and_forecast(test_db_session):
    for i in range(30):
        _add_trip(100 + i, "VIN_M", datetime.datetime(2026, 6, 1 + i, 9, 0), 50.0)
    _add_reading("VIN_M", 44000.0)

    db = database.SessionLocal()
    try:
        with patch("backend.mileage.time_utils.get_local_today", return_value=TODAY):
            data = MileageService().build(db, "VIN_M")
            combined = MileageService().build(db, "all")
            forecasts = MileageService().all_forecasts(db)
    finally:
        db.close()

    assert len(data["daily"]) == 30
    assert data["pace_km_per_day"]["30"] == pytest.approx(50.0)
    assert data["seasonal"] is None
    service = data["service"]
    assert service["next_due_km"] == 45000.0
    assert service["pace"] == {"window_days": 90, "km_per_day": 50.0}
    assert service["projected_date"] == "2026-07-20"
    assert service["status"] == "due_soon"
    assert combined["service"] is None
    assert [f["vin"] for f in forecasts] == ["VIN_M"]


# --- API -------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mileage_api_and_service_plan_roundtrip(client, test_db_session, test_data_dir):
    _add_trip(1, "VIN_API", datetime.datetime(2026, 6, 1, 9, 0), 40.0)
    _add_reading("VIN_API", 12000.0)

    with patch("backend.mileage.time_utils.get_local_today", return_value=TODAY):
        resp = await client.get("/api/analytics/mileage?vin=VIN_API")
        assert resp.status_code == 200
        assert resp.json()["service"]["next_due_km"] == 15000.0

        resp = await client.post(
            "/api/analytics/service_plan/VIN_API",
            json={"interval_km": 20000, "last_service_km": 10000, "last_service_date": "2026-03-01", "warn_days": 45},
        )
        assert resp.status_code == 200
        service = resp.json()["service"]
        assert service["next_due_km"] == 30000.0
        assert service["anchor_source"] == "config"
        assert service["time_due_date"] == "2027-03-01"
        assert service["warn_days"] == 45

        saved = yaml.safe_load((test_data_dir / "user_config.yaml").read_text())
        vehicle_cfg = saved["service_reminder"]["vehicles"]["VIN_API"]
        assert vehicle_cfg["interval_km"] == 20000
        assert vehicle_cfg["interval_months"] is None

        # Clearing an override falls back to the default interval again.
        resp = await client.post("/api/analytics/service_plan/VIN_API", json={"interval_km": None})
        assert resp.json()["service"]["interval_km"] == 15000.0

        categories = await client.get("/api/analytics/service_categories")
        assert categories.status_code == 200
        assert categories.json() == {"selected": ["MNT"], "available": []}

        bad = await client.post("/api/analytics/service_plan/VIN_API", json={"last_service_date": "01.03.2026"})
        assert bad.status_code == 422
        rejected = await client.post("/api/analytics/service_plan/all", json={})
        assert rejected.status_code == 400

        with patch("backend.routers.analytics.vehicle_cache.get_vehicles", return_value=[{"vin": "VIN_API", "alias": "My Car"}]):
            forecasts = await client.get("/api/analytics/service_forecasts")
    assert forecasts.status_code == 200
    assert forecasts.json()[0]["alias"] == "My Car"


# --- Frontend --------------------------------------------------------------------------


def _run_node(script: str):
    import shutil
    import subprocess

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    proc = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
    assert proc.returncode == 0, f"Node test failed: {proc.stderr or proc.stdout}"
    return proc.stdout


def _js_prelude(unit_system="metric"):
    return f"""
    global.window = {{ appConfig: {{ unit_system: '{unit_system}', timezone: 'UTC' }},
        safeLocaleDateString: (d, l, o) => new Date(d).toLocaleDateString('en-GB', o) }};
    global.document = {{ addEventListener: () => {{}} }};
    require({json.dumps(str(JS_DIR / "units.js"))});
    require({json.dumps(str(JS_DIR / "analyticsMileage.js"))});
    require({json.dumps(str(JS_DIR / "serviceForecast.js"))});
    const M = window.MileageMath;
    const assert = (cond, msg) => {{ if (!cond) throw new Error(msg); }};
    const near = (a, b) => Math.abs(a - b) < 1e-9;
    const series = (start, values) => values.map((km, i) => {{
        const d = new Date(Date.parse(start + 'T00:00:00Z') + i * 86400000);
        return {{ date: d.toISOString().slice(0, 10), distance_km: km }};
    }});
    """


def test_js_mileage_rolling_and_trailing_totals():
    _run_node(_js_prelude() + """
    const daily = series('2026-01-01', [10, 20, 30, 40, 50]);
    const rolling = M.rollingPerDay(daily, 3);
    assert(rolling[0] === null && rolling[1] === null, 'incomplete windows must be null');
    assert(near(rolling[2], 20) && near(rolling[4], 40), `rolling ${JSON.stringify(rolling)}`);
    const partial = M.rollingPerDay(daily, 3, undefined, { allowIncomplete: true });
    assert(near(partial[0], 10) && near(partial[1], 15), `incomplete windows average the days so far ${JSON.stringify(partial)}`);
    assert(near(partial[2], 20) && near(partial[4], 40), 'full windows are unchanged by allowIncomplete');
    const long = M.rollingPerDay(daily, 365, undefined, { allowIncomplete: true });
    assert(near(long[4], 30), 'window longer than the series averages all of it');
    assert(M.trailingTotal(daily, 2) === 90, 'trailing total of the last two days');
    assert(M.trailingTotal(daily, 6) === null, 'window longer than the series');
    const clip = M.clipIndices(daily, '2026-01-02', '2026-01-04');
    assert(clip.from === 1 && clip.to === 3, `clip ${JSON.stringify(clip)}`);
    assert(M.clipIndices(daily, '2027-01-01', null) === null, 'range after the data');
    const open = M.clipIndices(daily, null, null);
    assert(open.from === 0 && open.to === 4, 'open range keeps everything');
    """)


def test_js_mileage_calendar_buckets_mark_partial_periods():
    _run_node(_js_prelude() + """
    // 2026-01-28 (Wed) .. 2026-02-10 (Tue), 1 km per day
    const daily = series('2026-01-28', new Array(14).fill(1));
    const weeks = M.bucketTotals(daily, 0, daily.length - 1, 'week');
    assert(weeks.map((w) => w.start).join() === '2026-01-26,2026-02-02,2026-02-09', `weeks ${JSON.stringify(weeks)}`);
    assert(weeks[0].partial && weeks[0].total === 5, 'first week starts mid-week');
    assert(!weeks[1].partial && weeks[1].total === 7, 'full week');
    const months = M.bucketTotals(daily, 0, daily.length - 1, 'month');
    assert(months.length === 2 && months[0].total === 4 && months[1].total === 10, `months ${JSON.stringify(months)}`);
    assert(months.every((m) => m.partial), 'both months are cut by the range');
    assert(M.bucketLength('2028-02-01', 'month') === 29 && M.bucketLength('2028-01-01', 'year') === 366, 'leap year lengths');
    """)


def test_js_service_reminder_texts_and_dismissal():
    _run_node(_js_prelude() + """
    const store = {};
    window.localStorage = { getItem: (k) => store[k] ?? null, setItem: (k, v) => { store[k] = String(v); } };
    window.sessionStorage = { getItem: () => null, setItem: () => {} };
    const forecast = { vin: 'V1', alias: 'Yaris', status: 'due_soon', notify: true, remaining_km: 1234,
        next_due_km: 45000, time_due_date: null, due_date: '2026-07-20', due_reason: 'distance' };
    const msg = window.ServiceForecastText.reminderMessage(forecast);
    assert(msg.includes('Yaris') && msg.includes('1,234 km to go') && msg.includes('Expected around'), msg);
    assert(window.ServiceForecastText.remaining({ remaining_km: -50 }) === 'Overdue by 50 km', 'overdue text');

    const notifier = new window.ServiceReminderNotifier();
    assert(notifier.shouldNotify(forecast, notifier.readDismissed(), []), 'due soon must notify');
    assert(!notifier.shouldNotify({ ...forecast, status: 'ok' }, {}, []), 'ok must not notify');
    assert(!notifier.shouldNotify({ ...forecast, notify: false }, {}, []), 'muted vehicle must not notify');
    notifier.dismiss(forecast);
    assert(!notifier.shouldNotify(forecast, notifier.readDismissed(), []), 'dismissed reminder stays hidden');
    assert(notifier.shouldNotify({ ...forecast, status: 'overdue' }, notifier.readDismissed(), []), 'escalation shows again');
    """)


def test_js_service_reminder_uses_imperial_units():
    _run_node(_js_prelude("imperial_us") + """
    const text = window.ServiceForecastText.remaining({ remaining_km: 1609.344 });
    assert(text === '1,000 mi to go', text);
    assert(near(window.MileageFormat.toKm(1000), 1609.3444978925634), 'miles back to km');
    """)


def test_mileage_and_service_markup_wiring():
    template = (ROOT / "frontend" / "templates" / "analytics.html").read_text(encoding="utf-8")
    for element_id in (
        "mileage-chart", "mileage-unit", "mileage-show-bars", "mileage-show-7", "mileage-show-30", "mileage-show-90",
        "mileage-show-365", "mileage-allow-incomplete", "mileage-footer", "service-forecast-panel",
        "service-status-badge",
        "service-edit-btn", "service-plan-form", "service-seasonal-chart", "service-notify",
    ):
        assert f'id="{element_id}"' in template, element_id
    assert "analyticsMileage.js" in template and "serviceForecastCard.js" in template
    base = (ROOT / "frontend" / "templates" / "base.html").read_text(encoding="utf-8")
    assert "serviceForecast.js" in base

    page_js = (JS_DIR / "analytics.js").read_text(encoding="utf-8")
    assert "new window.MileagePanel" in page_js and "new window.ServiceForecastCard" in page_js
    card_js = (JS_DIR / "serviceForecastCard.js").read_text(encoding="utf-8")
    for element_id in ("service-interval-km", "service-interval-months", "service-last-km",
                       "service-last-date", "service-warn-days", "service-warn-km"):
        assert element_id in card_js and f'id="{element_id}"' in template, element_id


def test_settings_page_service_section_wiring():
    template = (ROOT / "frontend" / "templates" / "settings.html").read_text(encoding="utf-8")
    for element_id in (
        "service-settings-form", "service-default-interval-km", "service-default-interval-months",
        "service-default-warn-days", "service-default-warn-km", "service-default-notify",
        "service-history-categories", "service-categories-found", "service-settings-status",
    ):
        assert f'id="{element_id}"' in template, element_id
    assert "serviceSettings.js" in template
    settings_js = (JS_DIR / "settings.js").read_text(encoding="utf-8")
    assert "new window.ServiceSettingsPanel" in settings_js
    assert "service_distance:" in settings_js and "service_due_date:" in settings_js


def test_js_service_settings_parse_categories():
    _run_node(_js_prelude() + f"""
    require({json.dumps(str(JS_DIR / "serviceSettings.js"))});
    const parsed = window.parseServiceCategories(' mnt, tyr,,MNT ');
    assert(JSON.stringify(parsed) === '["MNT","TYR"]', JSON.stringify(parsed));
    assert(window.parseServiceCategories('').length === 0, 'empty means every record');
    """)
