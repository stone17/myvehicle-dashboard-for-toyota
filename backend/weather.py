"""Historical weather providers used to enrich trips with the average outdoor temperature."""
import asyncio
import datetime
import logging
import math
from abc import ABC, abstractmethod
from collections import OrderedDict
from typing import Dict, Iterable, List, Optional

import httpx

from .geocoder import redact_secrets
from .time_utils import TimeHelper
from .trip_analyzer import RouteMetricsCalculator

_LOGGER = logging.getLogger(__name__)

HourlyTemps = Dict[datetime.datetime, float]
_ONE_HOUR = datetime.timedelta(hours=1)


class BaseWeatherProvider(ABC):
    """Abstract weather history provider with a pooled HTTP client, bounded hourly cache and
    shared trip-temperature interpolation logic. Children only fetch hourly UTC samples."""

    provider_name: str = "BaseWeatherProvider"
    rate_limit_seconds: float = 0.0
    # True: one request returns every hour of a UTC date, so a cached date is complete.
    fetches_full_day: bool = True

    # C-struct-like tuning of the trip temperature sampling.
    SAMPLING = {
        "split_distance_km": 30.0,  # start/end resolved separately beyond this distance
        "short_trip_minutes": 30.0,  # trips up to this length use their midpoint only
        "sample_interval_minutes": 25.0,  # target spacing of samples on longer trips
    }
    CACHE_MAX_ENTRIES = 512

    _http_client: Optional[httpx.AsyncClient] = None
    _hourly_cache: "OrderedDict[tuple, HourlyTemps]" = OrderedDict()

    # --- Shared HTTP plumbing ---------------------------------------------------------

    @classmethod
    def get_http_client(cls) -> httpx.AsyncClient:
        """Returns the shared pooled httpx.AsyncClient, creating one if not active."""
        if BaseWeatherProvider._http_client is None or BaseWeatherProvider._http_client.is_closed:
            BaseWeatherProvider._http_client = httpx.AsyncClient(timeout=12.0)
        return BaseWeatherProvider._http_client

    @classmethod
    async def close_http_client(cls) -> None:
        """Closes the shared pooled httpx.AsyncClient on application shutdown."""
        client = BaseWeatherProvider._http_client
        if client is not None and not client.is_closed:
            await client.aclose()
        BaseWeatherProvider._http_client = None

    @classmethod
    def clear_cache(cls) -> None:
        BaseWeatherProvider._hourly_cache.clear()

    async def _fetch_json(self, url: str, params: Optional[dict] = None) -> Optional[dict]:
        """Performs a rate-limited async HTTP GET and returns parsed JSON or None on failure."""
        if self.rate_limit_seconds > 0:
            await asyncio.sleep(self.rate_limit_seconds)
        try:
            response = await self.get_http_client().get(url, params=params)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            _LOGGER.error(f"{self.provider_name} weather request failed: {redact_secrets(e)}")
            return None

    # --- Provider-specific fetch ------------------------------------------------------

    @abstractmethod
    async def _fetch_hours(
        self, lat: float, lon: float, day: datetime.date, hours: List[datetime.datetime]
    ) -> HourlyTemps:
        """Returns {naive UTC hour: temp °C} for `day`. Day-based providers return the full
        date; per-hour providers only need the listed `hours`."""

    # --- Cache ------------------------------------------------------------------------

    def _cache_key(self, lat: float, lon: float, day: datetime.date) -> tuple:
        return (self.provider_name, round(lat, 2), round(lon, 2), day.isoformat())

    async def get_hourly_temperatures(
        self, lat: float, lon: float, hours: Iterable[datetime.datetime]
    ) -> HourlyTemps:
        """Resolves the requested UTC hours, grouping requests per date and reusing the cache."""
        by_day: Dict[datetime.date, List[datetime.datetime]] = {}
        for hour in sorted(set(hours)):
            by_day.setdefault(hour.date(), []).append(hour)

        merged: HourlyTemps = {}
        cache = BaseWeatherProvider._hourly_cache
        for day, day_hours in by_day.items():
            key = self._cache_key(lat, lon, day)
            entry = cache.get(key)
            missing = [] if entry is not None and self.fetches_full_day else [
                h for h in day_hours if entry is None or h not in entry
            ]
            if entry is None or missing:
                fetched = await self._fetch_hours(lat, lon, day, missing or day_hours)
                if fetched:
                    entry = {**(entry or {}), **fetched}
                    cache[key] = entry
            if entry:
                cache.move_to_end(key)
                merged.update(entry)
        while len(cache) > self.CACHE_MAX_ENTRIES:
            cache.popitem(last=False)
        return merged

    # --- Shared trip temperature math -------------------------------------------------

    @staticmethod
    def _to_naive_utc(value) -> Optional[datetime.datetime]:
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return TimeHelper.convert_to_naive_utc(value)

    @classmethod
    def sample_times(cls, start: datetime.datetime, end: datetime.datetime) -> List[datetime.datetime]:
        """Midpoint for short trips, otherwise evenly spaced samples (~25 min) incl. both ends."""
        duration_min = (end - start).total_seconds() / 60.0
        if duration_min <= cls.SAMPLING["short_trip_minutes"]:
            return [start + (end - start) / 2]
        intervals = max(1, math.ceil(duration_min / cls.SAMPLING["sample_interval_minutes"]))
        step = (end - start) / intervals
        return [start + step * i for i in range(intervals + 1)]

    @staticmethod
    def _floor_hour(ts: datetime.datetime) -> datetime.datetime:
        return ts.replace(minute=0, second=0, microsecond=0)

    @classmethod
    def interpolate(cls, hourly: HourlyTemps, ts: datetime.datetime) -> Optional[float]:
        """Linear interpolation between the surrounding hourly samples (0.0 °C is valid)."""
        h0 = cls._floor_hour(ts)
        t0, t1 = hourly.get(h0), hourly.get(h0 + _ONE_HOUR)
        if t0 is not None and t1 is not None:
            frac = (ts - h0).total_seconds() / 3600.0
            return t0 + (t1 - t0) * frac
        return t0 if t0 is not None else t1

    async def temperature_over_window(
        self, lat: float, lon: float, start: datetime.datetime, end: datetime.datetime
    ) -> Optional[float]:
        """Averages interpolated temperatures sampled across [start, end] (naive UTC)."""
        samples = self.sample_times(start, end)
        needed = {h for ts in samples for h in (self._floor_hour(ts), self._floor_hour(ts) + _ONE_HOUR)}
        hourly = await self.get_hourly_temperatures(lat, lon, needed)
        values = [v for v in (self.interpolate(hourly, ts) for ts in samples) if v is not None]
        if not values:
            return None
        return round(sum(values) / len(values), 1)

    async def get_trip_temperature_c(
        self,
        start_lat: float,
        start_lon: float,
        start_utc: datetime.datetime,
        end_lat: Optional[float] = None,
        end_lon: Optional[float] = None,
        end_utc: Optional[datetime.datetime] = None,
    ) -> Optional[float]:
        """Returns the trip's average outdoor temperature in °C, or None if unavailable."""
        if start_lat is None or start_lon is None or start_utc is None:
            return None
        start = self._to_naive_utc(start_utc)
        end = self._to_naive_utc(end_utc)
        end = end if (end is not None and end >= start) else start

        if end_lat is not None and end_lon is not None:
            distance_km = RouteMetricsCalculator._haversine(
                float(start_lat), float(start_lon), float(end_lat), float(end_lon)
            )
            if distance_km > self.SAMPLING["split_distance_km"]:
                endpoints = (
                    await self.temperature_over_window(start_lat, start_lon, start, start),
                    await self.temperature_over_window(end_lat, end_lon, end, end),
                )
                values = [v for v in endpoints if v is not None]
                return round(sum(values) / len(values), 1) if values else None
            lat, lon = (start_lat + end_lat) / 2.0, (start_lon + end_lon) / 2.0
        else:
            lat, lon = start_lat, start_lon
        return await self.temperature_over_window(lat, lon, start, end)


class OpenMeteoWeatherProvider(BaseWeatherProvider):
    """Free default provider (no API key) using Open-Meteo forecast + historical archive."""

    provider_name = "Open-Meteo"
    rate_limit_seconds = 0.2

    FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
    ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
    RECENT_DAYS = 7  # archive lags a few days behind
    FORECAST_PAST_DAYS = 90  # forecast endpoint accepts past dates within this window

    @staticmethod
    def parse_hourly(data: Optional[dict]) -> HourlyTemps:
        result: HourlyTemps = {}
        hourly = (data or {}).get("hourly") or {}
        for stamp, temp in zip(hourly.get("time") or [], hourly.get("temperature_2m") or []):
            if temp is None:
                continue
            try:
                result[datetime.datetime.fromisoformat(stamp)] = float(temp)
            except (TypeError, ValueError) as e:
                _LOGGER.warning(f"Open-Meteo returned an unparsable hourly sample {stamp!r}: {e}")
        return result

    def endpoint_order(self, day: datetime.date) -> List[str]:
        age_days = (datetime.datetime.now(datetime.timezone.utc).date() - day).days
        if age_days <= self.RECENT_DAYS:
            return [self.FORECAST_URL, self.ARCHIVE_URL]
        if age_days <= self.FORECAST_PAST_DAYS:
            return [self.ARCHIVE_URL, self.FORECAST_URL]
        return [self.ARCHIVE_URL]

    async def _fetch_hours(self, lat, lon, day, hours) -> HourlyTemps:
        params = {
            "latitude": lat,
            "longitude": lon,
            "hourly": "temperature_2m",
            "temperature_unit": "celsius",
            "timezone": "UTC",
            "start_date": day.isoformat(),
            "end_date": day.isoformat(),
        }
        for url in self.endpoint_order(day):
            temps = self.parse_hourly(await self._fetch_json(url, params=params))
            if temps:
                return temps
            _LOGGER.info(f"Open-Meteo returned no temperatures for {day} from {url}; trying fallback.")
        return {}


class VisualCrossingWeatherProvider(BaseWeatherProvider):
    """Visual Crossing Timeline API (API key required)."""

    provider_name = "Visual Crossing"
    rate_limit_seconds = 0.25
    BASE_URL = "https://weather.visualcrossing.com/VisualCrossingWebServices/rest/services/timeline"

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def get_trip_temperature_c(self, *args, **kwargs) -> Optional[float]:
        if not self.api_key:
            _LOGGER.error("Visual Crossing API key is missing.")
            return None
        return await super().get_trip_temperature_c(*args, **kwargs)

    async def _fetch_hours(self, lat, lon, day, hours) -> HourlyTemps:
        date_str = day.isoformat()
        data = await self._fetch_json(
            f"{self.BASE_URL}/{lat},{lon}/{date_str}/{date_str}",
            params={
                "unitGroup": "metric",
                "include": "hours",
                "timezone": "Z",
                "key": self.api_key,
                "contentType": "json",
            },
        )
        result: HourlyTemps = {}
        for day_entry in (data or {}).get("days") or []:
            for hour in day_entry.get("hours") or []:
                epoch, temp = hour.get("datetimeEpoch"), hour.get("temp")
                if epoch is None or temp is None:
                    continue
                stamp = datetime.datetime.fromtimestamp(int(epoch), tz=datetime.timezone.utc)
                result[self._floor_hour(stamp.replace(tzinfo=None))] = float(temp)
        return result


class OpenWeatherMapProvider(BaseWeatherProvider):
    """OpenWeatherMap One Call 3.0 timemachine (one request per hour, API key required)."""

    provider_name = "OpenWeatherMap"
    rate_limit_seconds = 0.25
    fetches_full_day = False
    TIMEMACHINE_URL = "https://api.openweathermap.org/data/3.0/onecall/timemachine"
    CURRENT_URL = "https://api.openweathermap.org/data/2.5/weather"
    CURRENT_FALLBACK_WINDOW = datetime.timedelta(hours=2)

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def get_trip_temperature_c(self, *args, **kwargs) -> Optional[float]:
        if not self.api_key:
            _LOGGER.error("OpenWeatherMap API key is missing.")
            return None
        return await super().get_trip_temperature_c(*args, **kwargs)

    async def _fetch_hour(self, lat: float, lon: float, hour: datetime.datetime) -> Optional[float]:
        epoch = int(hour.replace(tzinfo=datetime.timezone.utc).timestamp())
        data = await self._fetch_json(
            self.TIMEMACHINE_URL,
            params={"lat": lat, "lon": lon, "dt": epoch, "units": "metric", "appid": self.api_key},
        )
        entries = (data or {}).get("data") or []
        if entries and entries[0].get("temp") is not None:
            return float(entries[0]["temp"])

        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        if abs(now - hour) <= self.CURRENT_FALLBACK_WINDOW:
            current = await self._fetch_json(
                self.CURRENT_URL, params={"lat": lat, "lon": lon, "units": "metric", "appid": self.api_key}
            )
            temp = ((current or {}).get("main") or {}).get("temp")
            if temp is not None:
                return float(temp)
        return None

    async def _fetch_hours(self, lat, lon, day, hours) -> HourlyTemps:
        result: HourlyTemps = {}
        for hour in hours:
            temp = await self._fetch_hour(lat, lon, hour)
            if temp is not None:
                result[hour] = temp
        return result


class WeatherProviderFactory:
    """Factory instantiating the configured weather history provider."""

    # provider id -> (class, config key of its API key or None)
    PROVIDER_CLASSES = {
        "open_meteo": (OpenMeteoWeatherProvider, None),
        "visual_crossing": (VisualCrossingWeatherProvider, "visual_crossing_api_key"),
        "openweathermap": (OpenWeatherMapProvider, "openweathermap_api_key"),
    }

    @classmethod
    def create(cls, provider: str, api_key: str = "") -> BaseWeatherProvider:
        provider_cls, key_field = cls.PROVIDER_CLASSES.get(
            str(provider or "open_meteo").lower(), cls.PROVIDER_CLASSES["open_meteo"]
        )
        return provider_cls(api_key or "") if key_field else provider_cls()

    @classmethod
    def get_provider(cls, config_manager) -> BaseWeatherProvider:
        try:
            weather_cfg = config_manager.settings.get("weather", {}) or {}
        except Exception as e:
            _LOGGER.warning(f"Failed to read weather configuration, defaulting to Open-Meteo: {e}")
            weather_cfg = {}
        provider = str(weather_cfg.get("provider", "open_meteo")).lower()
        _provider_cls, key_field = cls.PROVIDER_CLASSES.get(provider, cls.PROVIDER_CLASSES["open_meteo"])
        return cls.create(provider, weather_cfg.get(key_field, "") if key_field else "")
