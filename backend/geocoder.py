import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Optional

import httpx

_LOGGER = logging.getLogger(__name__)


class BaseGeocoder(ABC):
    """Abstract base class for geocoding providers sharing a pooled HTTP client."""

    provider_name: str = "BaseGeocoder"
    rate_limit_seconds: float = 0.0
    _http_client: Optional[httpx.AsyncClient] = None

    @classmethod
    def get_http_client(cls) -> httpx.AsyncClient:
        """Returns a shared pooled httpx.AsyncClient, creating one if not active."""
        if cls._http_client is None or cls._http_client.is_closed:
            cls._http_client = httpx.AsyncClient(timeout=10.0)
        return cls._http_client

    @classmethod
    async def close_http_client(cls) -> None:
        """Closes the shared pooled httpx.AsyncClient on application shutdown."""
        if cls._http_client is not None and not cls._http_client.is_closed:
            await cls._http_client.aclose()
            cls._http_client = None

    async def _fetch_json(self, url: str, headers: Optional[dict] = None) -> Optional[dict]:
        """Performs rate-limited async HTTP GET and returns parsed JSON or None on failure."""
        if self.rate_limit_seconds > 0:
            await asyncio.sleep(self.rate_limit_seconds)
        try:
            client = self.get_http_client()
            response = await client.get(url, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            _LOGGER.error(f"{self.provider_name} error: {e}")
            return None

    @abstractmethod
    async def reverse_geocode(self, lat: float, lon: float) -> tuple[Optional[str], Optional[str]]:
        """Performs reverse geocoding to return (human-readable address, country_code)."""
        pass


class NominatimGeocoder(BaseGeocoder):
    """Implementation using OpenStreetMap's Nominatim service."""

    provider_name = "Nominatim"
    rate_limit_seconds = 1.5

    async def reverse_geocode(self, lat: float, lon: float) -> tuple[Optional[str], Optional[str]]:
        if not lat or not lon:
            return None, None

        headers = {"User-Agent": "Vehicle-Dashboard/1.0"}
        url = f"https://nominatim.openstreetmap.org/reverse?format=json&lat={lat}&lon={lon}&addressdetails=1"

        data = await self._fetch_json(url, headers=headers)
        if not data:
            return "Unavailable", None

        address = data.get("address", {})
        country_code = address.get("country_code", "").upper() or None
        return self._format_address(data), country_code

    @staticmethod
    def _format_address(data: dict) -> str:
        address = data.get("address", {})
        road = address.get("road")
        house_number = address.get("house_number")
        city = address.get("city") or address.get("town") or address.get("village")
        postcode = address.get("postcode")

        parts = []
        if road:
            parts.append(f"{road} {house_number}" if house_number else road)
        if postcode:
            parts.append(postcode)
        if city:
            parts.append(city)

        return ", ".join(parts) if parts else data.get("display_name", "Unavailable")


class OpenCageGeocoder(BaseGeocoder):
    """Implementation using OpenCage API."""

    provider_name = "OpenCage"
    rate_limit_seconds = 1.1

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def reverse_geocode(self, lat: float, lon: float) -> tuple[Optional[str], Optional[str]]:
        if not self.api_key:
            _LOGGER.error("OpenCage API key is missing.")
            return None, None

        url = f"https://api.opencagedata.com/geocode/v1/json?q={lat}+{lon}&key={self.api_key}"
        data = await self._fetch_json(url)
        if data and data.get("results"):
            res = data["results"][0]
            country_code = res.get("components", {}).get("country_code", "").upper() or None
            return res.get("formatted"), country_code
        return "Unavailable", None


class GoogleMapsGeocoder(BaseGeocoder):
    """Implementation using Google Maps API."""

    provider_name = "Google Maps"
    rate_limit_seconds = 0.0

    def __init__(self, api_key: str):
        self.api_key = api_key

    async def reverse_geocode(self, lat: float, lon: float) -> tuple[Optional[str], Optional[str]]:
        if not self.api_key:
            _LOGGER.error("Google Maps API key is missing.")
            return None, None

        url = f"https://maps.googleapis.com/maps/api/geocode/json?latlng={lat},{lon}&key={self.api_key}"
        data = await self._fetch_json(url)
        if data and data.get("results"):
            res = data["results"][0]
            formatted_address = res.get("formatted_address")

            country_code = None
            for component in res.get("address_components", []):
                if "country" in component.get("types", []):
                    country_code = component.get("short_name", "").upper() or None
                    break

            return formatted_address, country_code
        return "Unavailable", None


class GeocoderFactory:
    """Factory to instantiate the configured geocoder."""

    PROVIDER_CLASSES = {
        "opencage": (OpenCageGeocoder, "opencage_api_key"),
        "google_maps": (GoogleMapsGeocoder, "google_maps_api_key"),
    }

    @classmethod
    def get_geocoder(cls, config_manager) -> BaseGeocoder:
        try:
            geocoding_cfg = config_manager.settings.get("geocoding", {})
        except Exception as e:
            _LOGGER.warning(f"Failed to read geocoding configuration, defaulting to Nominatim: {e}")
            geocoding_cfg = {}

        provider = str(geocoding_cfg.get("provider", "nominatim")).lower()
        if provider in cls.PROVIDER_CLASSES:
            provider_cls, key_field = cls.PROVIDER_CLASSES[provider]
            return provider_cls(geocoding_cfg.get(key_field, ""))
        return NominatimGeocoder()
