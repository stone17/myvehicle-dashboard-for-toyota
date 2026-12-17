import asyncio
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from backend import database
from backend.config import REDACTED_VALUE, config_manager
from backend.geocoder import redact_secrets
from backend.trip_analyzer import TripAnalyzer
from backend.weather import (
    BaseWeatherProvider,
    OpenMeteoWeatherProvider,
    OpenWeatherMapProvider,
    VisualCrossingWeatherProvider,
    WeatherProviderFactory,
)

DAY = datetime.date(2025, 1, 15)


@pytest.fixture(autouse=True)
def _isolate_weather_state():
    """Clears the shared hourly cache and restores the weather config mutated by tests."""
    saved_weather = config_manager.settings.get("weather")
    BaseWeatherProvider.clear_cache()
    yield
    BaseWeatherProvider.clear_cache()
    if saved_weather is None:
        config_manager.settings.pop("weather", None)
    else:
        config_manager.settings["weather"] = saved_weather


def _open_meteo_payload(day, temps_by_hour):
    return {
        "hourly": {
            "time": [f"{day.isoformat()}T{h:02d}:00" for h in temps_by_hour],
            "temperature_2m": list(temps_by_hour.values()),
        }
    }


class RecordingProvider(OpenMeteoWeatherProvider):
    """Open-Meteo provider with a scripted, recorded _fetch_json."""

    rate_limit_seconds = 0.0

    def __init__(self, responder):
        self.responder = responder
        self.calls = []

    async def _fetch_json(self, url, params=None):
        self.calls.append((url, dict(params or {})))
        return self.responder(url, params or {})


def _day_provider(temps_by_hour):
    return RecordingProvider(lambda _url, params: _open_meteo_payload(
        datetime.date.fromisoformat(params["start_date"]), temps_by_hour
    ))


# --- OOP hierarchy & factory ---------------------------------------------------------


def test_weather_provider_hierarchy_and_abstract_base():
    for cls in (OpenMeteoWeatherProvider, VisualCrossingWeatherProvider, OpenWeatherMapProvider):
        assert issubclass(cls, BaseWeatherProvider)
    with pytest.raises(TypeError):
        BaseWeatherProvider()
    assert OpenMeteoWeatherProvider.provider_name == "Open-Meteo"
    assert VisualCrossingWeatherProvider.provider_name == "Visual Crossing"
    assert OpenWeatherMapProvider.provider_name == "OpenWeatherMap"


@pytest.mark.parametrize(
    "weather_cfg, expected_cls, expected_key",
    [
        ({}, OpenMeteoWeatherProvider, None),
        ({"provider": "open_meteo"}, OpenMeteoWeatherProvider, None),
        ({"provider": "visual_crossing", "visual_crossing_api_key": "vc"}, VisualCrossingWeatherProvider, "vc"),
        ({"provider": "openweathermap", "openweathermap_api_key": "owm"}, OpenWeatherMapProvider, "owm"),
        ({"provider": "bogus"}, OpenMeteoWeatherProvider, None),
    ],
)
def test_weather_provider_factory(weather_cfg, expected_cls, expected_key):
    provider = WeatherProviderFactory.get_provider(SimpleNamespace(settings={"weather": weather_cfg}))
    assert type(provider) is expected_cls
    if expected_key is not None:
        assert provider.api_key == expected_key


def test_redact_secrets_masks_weather_api_keys():
    text = (
        "GET https://x/timeline/1,2/2025-01-01?unitGroup=metric&key=SECRET1&contentType=json "
        "https://api.openweathermap.org/data/3.0/onecall/timemachine?lat=1&appid=SECRET2 "
        "https://h/?apikey=SECRET3"
    )
    redacted = redact_secrets(text)
    for secret in ("SECRET1", "SECRET2", "SECRET3"):
        assert secret not in redacted
    assert "key=***REDACTED***" in redacted
    assert "appid=***REDACTED***" in redacted


# --- Open-Meteo endpoint selection ----------------------------------------------------


def _today():
    return datetime.datetime.now(datetime.timezone.utc).date()


def test_open_meteo_endpoint_order_recent_vs_historical():
    provider = OpenMeteoWeatherProvider()
    forecast, archive = provider.FORECAST_URL, provider.ARCHIVE_URL
    assert provider.endpoint_order(_today()) == [forecast, archive]
    assert provider.endpoint_order(_today() - datetime.timedelta(days=3)) == [forecast, archive]
    assert provider.endpoint_order(_today() - datetime.timedelta(days=30)) == [archive, forecast]
    assert provider.endpoint_order(_today() - datetime.timedelta(days=400)) == [archive]


@pytest.mark.asyncio
async def test_open_meteo_recent_day_falls_back_to_archive():
    day = _today() - datetime.timedelta(days=2)

    def responder(url, params):
        assert params["hourly"] == "temperature_2m"
        assert params["timezone"] == "UTC"
        assert params["start_date"] == params["end_date"] == day.isoformat()
        if url == OpenMeteoWeatherProvider.FORECAST_URL:
            return {"hourly": {"time": [f"{day}T10:00"], "temperature_2m": [None]}}
        return _open_meteo_payload(day, {10: 4.0, 11: 4.0})

    provider = RecordingProvider(responder)
    start = datetime.datetime.combine(day, datetime.time(10, 10))
    temp = await provider.get_trip_temperature_c(48.1, 11.6, start, end_utc=start + datetime.timedelta(minutes=10))
    assert temp == 4.0
    assert [url for url, _ in provider.calls] == [
        OpenMeteoWeatherProvider.FORECAST_URL,
        OpenMeteoWeatherProvider.ARCHIVE_URL,
    ]


@pytest.mark.asyncio
async def test_open_meteo_historical_day_queries_archive_first():
    day = _today() - datetime.timedelta(days=200)
    provider = _day_provider({9: 12.0, 10: 12.0})
    start = datetime.datetime.combine(day, datetime.time(9, 30))
    assert await provider.get_trip_temperature_c(48.1, 11.6, start) == 12.0
    assert [url for url, _ in provider.calls] == [OpenMeteoWeatherProvider.ARCHIVE_URL]


# --- Interpolation / averaging --------------------------------------------------------


@pytest.mark.asyncio
async def test_zero_degrees_is_a_valid_temperature():
    provider = _day_provider({10: 0.0, 11: 0.0})
    start = datetime.datetime(2025, 1, 15, 10, 10)
    temp = await provider.get_trip_temperature_c(48.1, 11.6, start, 48.1, 11.6, start + datetime.timedelta(minutes=10))
    assert temp == 0.0


@pytest.mark.asyncio
async def test_negative_temperatures_interpolate_at_trip_midpoint():
    provider = _day_provider({10: -4.0, 11: -2.0})
    start = datetime.datetime(2025, 1, 15, 10, 0)
    temp = await provider.get_trip_temperature_c(48.1, 11.6, start, end_utc=start + datetime.timedelta(minutes=30))
    assert temp == -3.5  # midpoint 10:15 -> -4 + 0.25 * 2


@pytest.mark.asyncio
async def test_long_trip_averages_evenly_spaced_samples():
    provider = _day_provider({10: 0.0, 11: 6.0, 12: 12.0, 13: 12.0})
    start = datetime.datetime(2025, 1, 15, 10, 0)
    samples = BaseWeatherProvider.sample_times(start, start + datetime.timedelta(hours=2))
    assert len(samples) == 6 and samples[0] == start and samples[-1] == start + datetime.timedelta(hours=2)
    temp = await provider.get_trip_temperature_c(48.1, 11.6, start, end_utc=start + datetime.timedelta(hours=2))
    assert temp == 6.0


@pytest.mark.asyncio
async def test_aware_timestamps_are_normalized_to_utc():
    provider = _day_provider({10: 5.0, 11: 5.0})
    aware = datetime.datetime(2025, 1, 15, 11, 15, tzinfo=datetime.timezone(datetime.timedelta(hours=1)))
    assert await provider.get_trip_temperature_c(48.1, 11.6, aware) == 5.0


@pytest.mark.asyncio
async def test_zero_coordinates_are_valid_and_missing_inputs_return_none():
    provider = _day_provider({10: 27.5, 11: 27.5})
    start = datetime.datetime(2025, 1, 15, 10, 20)
    assert await provider.get_trip_temperature_c(0.0, 0.0, start, 0.0, 0.0, start) == 27.5
    assert provider.calls[0][1]["latitude"] == 0.0
    assert await provider.get_trip_temperature_c(None, 0.0, start) is None
    assert await provider.get_trip_temperature_c(0.0, 0.0, None) is None


@pytest.mark.asyncio
async def test_hourly_cache_shares_requests_between_trips_same_day_and_area():
    provider = _day_provider({h: 10.0 for h in range(24)})
    morning = datetime.datetime(2025, 1, 15, 8, 0)
    evening = datetime.datetime(2025, 1, 15, 17, 0)
    await provider.get_trip_temperature_c(48.101, 11.601, morning)
    await provider.get_trip_temperature_c(48.102, 11.602, evening)
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_distant_endpoints_average_start_and_end_temperatures():
    def responder(_url, params):
        temp = 0.0 if params["latitude"] < 53 else 10.0
        return _open_meteo_payload(datetime.date.fromisoformat(params["start_date"]), {h: temp for h in range(24)})

    provider = RecordingProvider(responder)
    start = datetime.datetime(2025, 1, 15, 8, 0)
    temp = await provider.get_trip_temperature_c(52.5, 13.4, start, 53.6, 13.4, start + datetime.timedelta(hours=1))
    assert temp == 5.0
    assert {params["latitude"] for _, params in provider.calls} == {52.5, 53.6}


@pytest.mark.asyncio
async def test_close_endpoints_query_the_midpoint():
    provider = _day_provider({h: 3.0 for h in range(24)})
    start = datetime.datetime(2025, 1, 15, 8, 0)
    await provider.get_trip_temperature_c(52.5, 13.4, start, 52.6, 13.4, start)
    assert provider.calls[0][1]["latitude"] == pytest.approx(52.55)


# --- Keyed providers ------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_cls", [VisualCrossingWeatherProvider, OpenWeatherMapProvider])
async def test_keyed_providers_require_api_key(provider_cls):
    provider = provider_cls("")
    with patch.object(provider_cls, "_fetch_json", AsyncMock()) as fetch:
        assert await provider.get_trip_temperature_c(48.1, 11.6, datetime.datetime(2025, 1, 15, 8)) is None
        fetch.assert_not_called()


@pytest.mark.asyncio
async def test_visual_crossing_parses_utc_epoch_hours():
    epoch_10 = int(datetime.datetime(2025, 1, 15, 10, tzinfo=datetime.timezone.utc).timestamp())
    payload = {"days": [{"hours": [{"datetimeEpoch": epoch_10, "temp": -1.0}, {"datetimeEpoch": epoch_10 + 3600, "temp": 1.0}]}]}
    provider = VisualCrossingWeatherProvider("vc-key")
    with patch.object(VisualCrossingWeatherProvider, "_fetch_json", AsyncMock(return_value=payload)) as fetch:
        temp = await provider.get_trip_temperature_c(48.1, 11.6, datetime.datetime(2025, 1, 15, 10, 30))
    assert temp == 0.0
    url = fetch.call_args.args[0]
    assert url.endswith("/48.1,11.6/2025-01-15/2025-01-15")
    assert fetch.call_args.kwargs["params"]["key"] == "vc-key"
    assert fetch.call_args.kwargs["params"]["unitGroup"] == "metric"
    assert fetch.call_args.kwargs["params"]["timezone"] == "Z"


@pytest.mark.asyncio
async def test_openweathermap_timemachine_and_current_fallback():
    provider = OpenWeatherMapProvider("owm-key")
    calls = []

    async def fake_fetch(_self, url, params=None):
        calls.append(url)
        if url == OpenWeatherMapProvider.TIMEMACHINE_URL:
            return {"data": [{"temp": -6.5}]} if params["dt"] % 7200 == 0 else None
        return {"main": {"temp": 2.0}}

    with patch.object(OpenWeatherMapProvider, "_fetch_json", fake_fetch):
        historic = datetime.datetime(2025, 1, 15, 10, 0)
        assert await provider.get_trip_temperature_c(48.1, 11.6, historic) == -6.5
        assert OpenWeatherMapProvider.CURRENT_URL not in calls

        calls.clear()
        BaseWeatherProvider.clear_cache()
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, minute=0, second=0, microsecond=0)
        if int(now.replace(tzinfo=datetime.timezone.utc).timestamp()) % 7200 == 0:
            now -= datetime.timedelta(hours=1)
        assert await provider.get_trip_temperature_c(48.1, 11.6, now) is not None
        assert OpenWeatherMapProvider.CURRENT_URL in calls


# --- Trip enrichment ------------------------------------------------------------------


def _trip_data(start):
    return {
        "start_timestamp": start,
        "end_timestamp": start + datetime.timedelta(minutes=20),
        "start_lat": 0.0,
        "start_lon": 0.0,
        "end_lat": 0.0,
        "end_lon": 0.0,
        "distance_km": 10.0,
    }


@pytest.mark.asyncio
async def test_trip_analyzer_schedules_weather_for_new_and_missing_trips(test_db_session):
    weather_cb = AsyncMock()
    db = database.SessionLocal()
    try:
        analyzer = TripAnalyzer(SimpleNamespace(vin="WVIN"), db, weather_callback=weather_cb)
        counts = {"new": 0, "updated": 0, "skipped": 0}
        start = datetime.datetime(2025, 1, 15, 8, 0)
        trip_id = analyzer._upsert_trip(_trip_data(start), counts)
        await asyncio.sleep(0)
        weather_cb.assert_awaited_once_with(trip_id)

        weather_cb.reset_mock()
        analyzer._upsert_trip(_trip_data(start), counts)  # existing trip still lacks temperature
        await asyncio.sleep(0)
        weather_cb.assert_awaited_once_with(trip_id)

        db.query(database.Trip).filter_by(id=trip_id).update({"outside_temp_c": 0.0})
        db.commit()
        weather_cb.reset_mock()
        analyzer._upsert_trip(_trip_data(start), counts)  # 0.0 °C is a stored value
        await asyncio.sleep(0)
        weather_cb.assert_not_called()
        assert db.query(database.Trip).filter_by(id=trip_id).one().outside_temp_c == 0.0
    finally:
        db.close()


@pytest.mark.asyncio
async def test_trip_analyzer_skips_weather_when_disabled(test_db_session):
    weather_cb = AsyncMock()
    config_manager.settings["weather"] = {"enabled": False}
    db = database.SessionLocal()
    try:
        analyzer = TripAnalyzer(SimpleNamespace(vin="WVIN"), db, weather_callback=weather_cb)
        analyzer._upsert_trip(_trip_data(datetime.datetime(2025, 1, 15, 8)), {"new": 0})
        await asyncio.sleep(0)
        weather_cb.assert_not_called()
    finally:
        db.close()


def _add_weather_trips():
    db = database.SessionLocal()
    try:
        rows = [
            {"outside_temp_c": None, "start_lat": 0.0, "start_lon": 0.0},
            {"outside_temp_c": None, "start_lat": 52.5, "start_lon": 13.4},
            {"outside_temp_c": 0.0, "start_lat": 52.5, "start_lon": 13.4},
            {"outside_temp_c": None, "start_lat": None, "start_lon": None},
        ]
        for idx, row in enumerate(rows, start=1):
            db.add(database.Trip(
                id=idx,
                vin="WVIN",
                start_timestamp=datetime.datetime(2025, 1, idx, 8),
                end_timestamp=datetime.datetime(2025, 1, idx, 8, 30),
                end_lat=row["start_lat"],
                end_lon=row["start_lon"],
                **row,
            ))
        db.commit()
    finally:
        db.close()


@pytest.mark.asyncio
async def test_fetch_trip_weather_stores_temperature(test_db_session):
    from backend.fetcher import fetcher_service

    _add_weather_trips()
    fake_provider = SimpleNamespace(provider_name="Fake", get_trip_temperature_c=AsyncMock(return_value=-2.4))
    with patch("backend.fetcher.WeatherProviderFactory.get_provider", return_value=fake_provider):
        await fetcher_service.fetch_trip_weather(1)
    db = database.SessionLocal()
    try:
        assert db.query(database.Trip).filter_by(id=1).one().outside_temp_c == -2.4
    finally:
        db.close()
    args = fake_provider.get_trip_temperature_c.call_args.args
    assert args[:2] == (0.0, 0.0)


@pytest.mark.asyncio
async def test_weather_status_endpoint(client, test_db_session):
    _add_weather_trips()
    resp = await client.get("/api/weather_status")
    assert resp.status_code == 200
    assert resp.json() == {"pending": 2, "total": 4}


@pytest.mark.asyncio
@pytest.mark.parametrize("force_all, expected", [(False, [1, 2]), (True, [1, 2, 3])])
async def test_backfill_weather_endpoint(client, test_db_session, force_all, expected):
    _add_weather_trips()
    with patch("backend.fetcher.ToyotaFetcherService.fetch_trip_weather", new_callable=AsyncMock) as fetch:
        resp = await client.post(f"/api/backfill_weather?force_all={'true' if force_all else 'false'}")
        await asyncio.sleep(0)
    assert resp.status_code == 200
    assert resp.json()["queued"] == len(expected)
    assert sorted(call.args[0] for call in fetch.await_args_list) == expected
    assert all(call.kwargs["force"] is force_all for call in fetch.await_args_list)


@pytest.mark.asyncio
async def test_weather_test_endpoint_returns_zero_degrees(client, test_data_dir):
    with patch.object(OpenMeteoWeatherProvider, "get_trip_temperature_c", AsyncMock(return_value=0.0)):
        resp = await client.post("/api/weather/test", json={"lat": 0.0, "lon": 0.0})
    assert resp.status_code == 200
    assert resp.json() == {"temperature_c": 0.0, "provider": "Open-Meteo"}


@pytest.mark.asyncio
async def test_weather_test_endpoint_resolves_redacted_key_and_errors(client, test_data_dir):
    config_manager.settings["weather"] = {"provider": "visual_crossing", "visual_crossing_api_key": "saved-key"}
    seen = {}

    async def fake_temp(self, *args, **kwargs):
        seen["key"] = self.api_key
        return None

    with patch.object(VisualCrossingWeatherProvider, "get_trip_temperature_c", fake_temp):
        resp = await client.post("/api/weather/test", json={
            "lat": 52.5, "lon": 13.4, "provider": "visual_crossing",
            "visual_crossing_api_key": REDACTED_VALUE, "timestamp": "2025-01-15T08:00:00Z",
        })
    assert seen["key"] == "saved-key"
    assert resp.status_code == 400

    bad = await client.post("/api/weather/test", json={"lat": 1, "lon": 1, "timestamp": "yesterday"})
    assert bad.status_code == 400


def test_config_api_redacts_weather_keys():
    from backend.config import ConfigManager

    sanitized = ConfigManager.sanitize({"weather": {"provider": "openweathermap", "openweathermap_api_key": "abc", "visual_crossing_api_key": ""}})
    assert sanitized["weather"]["openweathermap_api_key"] == REDACTED_VALUE
    assert sanitized["weather"]["visual_crossing_api_key"] == ""
