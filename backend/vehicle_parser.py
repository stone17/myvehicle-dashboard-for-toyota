import datetime
import logging
from typing import Any, Dict, Iterable, Optional

from . import time_utils
from .climate_parser import ClimateTelemetryParser
from .config import config_manager
from .vehicle_capabilities import CapabilityInspector

_LOGGER = logging.getLogger(__name__)

# C-struct-like seat position mapping shared across doors and windows
SEAT_ATTR_MAP: Dict[str, str] = {
    "driver_seat": "front_left",
    "passenger_seat": "front_right",
    "driver_rear_seat": "rear_left",
    "passenger_rear_seat": "rear_right",
}

# C-struct-like mapping of pytoyoda endpoint names to the cached slice they refresh
# (used by targeted post-command refreshes via vehicle.update(only=[...])).
REFRESH_SLICES: Dict[str, str] = {
    "status": "status",
    "climate_status": "climate",
    "climate_settings": "climate",
}

# pytoyoda's vehicle types that burn fuel and also drive electrically.
HYBRID_TYPES = ("full_hybrid", "plug_in_hybrid")
CHARGING_STATUS = "charging"
# While charging, pytoyoda passes on Toyota's "no value" placeholders (65535 and similar). No charge takes a week.
MAX_CHARGE_MINUTES = 7 * 24 * 60


def is_charging(charging_status: Optional[str]) -> Optional[bool]:
    """Whether the battery is charging right now; None if the car did not report a charging status."""
    return None if charging_status is None else charging_status.strip().lower() == CHARGING_STATUS


class VehicleParser:
    """Extracts and formats live vehicle status, dashboard, and daily statistics from Pytoyoda models."""

    def __init__(self, vehicle, reverse_geocode_enabled: bool = False, geocode_callback=None):
        self.vehicle = vehicle
        self.reverse_geocode_enabled = reverse_geocode_enabled
        self.geocode_callback = geocode_callback

    async def build_info_dict(self) -> dict:
        """Builds the main vehicle information dictionary."""
        local_now = time_utils.get_naive_utc_now(config_manager)
        local_now_aware = time_utils.convert_utc_to_local_aware(local_now, config_manager)

        vehicle_info = {
            "vin": self.vehicle.vin,
            "alias": self.vehicle.alias or "N/A",
            "is_hybrid": self.vehicle.type in HYBRID_TYPES,
            "model_name": getattr(self.vehicle._vehicle_info, "car_model_name", "Unknown Model"),
            "dashboard": {},
            "statistics": {"overall": {}, "daily": {}},
            "status": {},
            "climate": {},
            "capabilities": {},
            "notifications": [],
            "last_updated": local_now_aware.isoformat(),
        }

        if self.vehicle.dashboard:
            d = self.vehicle.dashboard
            latitude = (
                getattr(self.vehicle.location, "latitude", None)
                if hasattr(self.vehicle, "location")
                else None
            )
            longitude = (
                getattr(self.vehicle.location, "longitude", None)
                if hasattr(self.vehicle, "location")
                else None
            )

            address = None
            if (
                latitude is not None
                and longitude is not None
                and self.reverse_geocode_enabled
                and self.geocode_callback
            ):
                address = await self.geocode_callback(latitude, longitude)

            vehicle_info["dashboard"] = {
                "odometer": getattr(d, "odometer", None),
                "fuel_level": getattr(d, "fuel_level", None),
                "total_range": getattr(d, "range", None),
                "fuel_range": getattr(d, "fuel_range", None),
                "battery_level": getattr(d, "battery_level", None),
                "battery_range": getattr(d, "battery_range", None),
                "battery_range_with_ac": getattr(d, "battery_range_with_ac", None),
                "charging_status": getattr(d, "charging_status", None),
                "charge_minutes_remaining": self._charge_minutes_remaining(getattr(d, "charging_status", None)),
                "latitude": latitude,
                "longitude": longitude,
                "address": address,
            }

        self._parse_lock_status(vehicle_info, vehicle_info["last_updated"])
        self._parse_climate(vehicle_info)

        if hasattr(self.vehicle, "notifications") and self.vehicle.notifications:
            vehicle_info["notifications"] = [
                notification.model_dump(mode="json") for notification in self.vehicle.notifications
            ]

        return vehicle_info

    def _charge_minutes_remaining(self, charging_status: Optional[str]) -> Optional[int]:
        """Minutes until the battery is full; None while not charging."""
        if not is_charging(charging_status):
            return None
        minutes = getattr(getattr(self.vehicle, "electric_status", None), "remaining_charge_time", None)
        return minutes if minutes is not None and 0 <= minutes <= MAX_CHARGE_MINUTES else None

    def _parse_climate(self, vehicle_info: dict) -> None:
        """Fills the consolidated climate dict and the capabilities derived from flags and climate payloads."""
        inspector = CapabilityInspector(self.vehicle)
        vehicle_info["climate"] = ClimateTelemetryParser(self.vehicle, inspector.climate_capable()).parse()
        vehicle_info["capabilities"] = inspector.build(vehicle_info["climate"])

    def _has_lock_data(self) -> bool:
        lock_status = getattr(self.vehicle, "lock_status", None)
        return lock_status is not None and getattr(lock_status, "doors", None) is not None

    def parse_status_slice(self, vehicle_dict: dict) -> None:
        """Refreshes only the lock/closure status (+ capabilities) of a cached vehicle dict."""
        if not self._has_lock_data():
            _LOGGER.warning(f"No fresh lock status returned for VIN {self.vehicle.vin}; keeping cached status.")
            return
        now_local = time_utils.convert_utc_to_local_aware(time_utils.get_naive_utc_now(config_manager), config_manager)
        self._parse_lock_status(vehicle_dict, now_local.isoformat())
        vehicle_dict["capabilities"] = CapabilityInspector(self.vehicle).build(vehicle_dict.get("climate"))

    def parse_climate_slice(self, vehicle_dict: dict) -> None:
        """Refreshes only the climate dict (+ capabilities); a failed refresh keeps the cached values flagged."""
        inspector = CapabilityInspector(self.vehicle)
        climate_parser = ClimateTelemetryParser(self.vehicle, inspector.climate_capable())
        parsed = climate_parser.parse()
        if climate_parser.has_fresh_data():
            vehicle_dict["climate"] = parsed
        else:
            _LOGGER.warning(f"No fresh climate data returned for VIN {self.vehicle.vin}; keeping cached climate.")
            cached = vehicle_dict.get("climate") or ClimateTelemetryParser.empty()
            vehicle_dict["climate"] = {**cached, "error": parsed["error"]}
        vehicle_dict["capabilities"] = inspector.build(vehicle_dict["climate"])

    def apply_refreshed_slices(self, vehicle_dict: dict, endpoints: Iterable[str]) -> None:
        """Applies each slice refreshed by vehicle.update(only=endpoints) to a cached vehicle dict once."""
        slice_parsers = {"status": self.parse_status_slice, "climate": self.parse_climate_slice}
        for slice_name in dict.fromkeys(REFRESH_SLICES[name] for name in endpoints if name in REFRESH_SLICES):
            slice_parsers[slice_name](vehicle_dict)

    @staticmethod
    def _part_state(part, *keys: str) -> Dict[str, Optional[bool]]:
        """The reported states ('closed', 'locked') of a door or window; None where the car reported nothing."""
        return {key: getattr(part, key, None) for key in keys}

    @classmethod
    def _reported_closures(cls, lock_status) -> Dict[str, Any]:
        """What the car really reported about its doors, windows, hood and trunk."""
        doors = getattr(lock_status, "doors", None)
        windows = getattr(lock_status, "windows", None)
        return {
            "doors": {
                key: cls._part_state(getattr(doors, attr, None), "closed", "locked")
                for attr, key in SEAT_ATTR_MAP.items()
            },
            "windows": {
                key: cls._part_state(getattr(windows, attr, None), "closed") for attr, key in SEAT_ATTR_MAP.items()
            },
            "hood": cls._part_state(getattr(lock_status, "hood", None), "closed"),
            "trunk": cls._part_state(getattr(doors, "trunk", None), "closed", "locked"),
        }

    def _lock_status_timestamp(self, lock_status, default: str) -> str:
        ts = (
            getattr(lock_status, "last_updated", None)
            or getattr(lock_status, "last_update_timestamp", None)
            or getattr(lock_status, "timestamp", None)
        )
        if not ts:
            return default
        if isinstance(ts, datetime.datetime):
            ts_utc = time_utils.convert_to_naive_utc(ts, config_manager)
            return time_utils.convert_utc_to_local_aware(ts_utc, config_manager).isoformat()
        return str(ts)

    def _parse_lock_status(self, vehicle_info: dict, default_last_updated: str) -> None:
        """Extracts door, window, hood, and trunk lock/closure status.

        "reported" holds what the car sent, with None for everything it did not. The other fields fill such
        gaps with assumptions, which the web interface and the Lock Status sensor rely on.
        """
        reported = self._reported_closures(None)
        known_doors = set()
        last_update_timestamp = default_last_updated
        lock_status_error = False

        try:
            lock_status = getattr(self.vehicle, "lock_status", None)
            if lock_status:
                last_update_timestamp = self._lock_status_timestamp(lock_status, default_last_updated)
                reported = self._reported_closures(lock_status)
                doors = getattr(lock_status, "doors", None)
                known_doors = {key for attr, key in SEAT_ATTR_MAP.items() if getattr(doors, attr, None) is not None}
        except Exception as e:
            _LOGGER.error(f"Error parsing lock status for VIN {self.vehicle.vin}: {e}", exc_info=True)
            lock_status_error = True

        def door_status(key: str, door: Dict[str, Optional[bool]]) -> Dict[str, bool]:
            locked = bool(door["locked"])
            assumed_closed = locked if key in known_doors else True
            return {"closed": assumed_closed if door["closed"] is None else door["closed"], "locked": locked}

        vehicle_info["status"] = {
            "doors": {key: door_status(key, door) for key, door in reported["doors"].items()},
            "windows": {key: {"closed": window["closed"] is not False} for key, window in reported["windows"].items()},
            "hood_closed": reported["hood"]["closed"] is not False,
            "trunk_closed": reported["trunk"]["closed"] is not False,
            "trunk_locked": bool(reported["trunk"]["locked"]),
            "last_update_timestamp": last_update_timestamp,
            "error": lock_status_error,
            "reported": reported,
        }

    async def update_daily_statistics(self, vehicle_info_dict: dict) -> None:
        """Fetches and calculates today's daily statistics."""
        _LOGGER.info(f"Fetching today's statistics for VIN {self.vehicle.vin}...")

        daily_summary = await self.vehicle.get_current_day_summary()
        if not daily_summary:
            return

        def safe_get(obj, attr: str, default: float = 0.0) -> float:
            try:
                val = getattr(obj, attr)
                return val if val is not None else default
            except (AttributeError, TypeError) as e:
                _LOGGER.debug(f"Attribute '{attr}' unavailable on daily summary ({e}), using {default}.")
                return default

        dist = safe_get(daily_summary, "distance")
        fuel = safe_get(daily_summary, "fuel_consumed")
        ev_dist = safe_get(daily_summary, "ev_distance")

        non_ev_dist = dist - ev_dist
        distance_for_fuel_calc = (
            non_ev_dist if vehicle_info_dict["is_hybrid"] and non_ev_dist > 0 else dist
        )
        fuel_consumption = (
            ((fuel / distance_for_fuel_calc) * 100)
            if fuel > 0 and distance_for_fuel_calc > 0
            else 0.0
        )

        vehicle_info_dict["statistics"]["daily"] = {
            "distance": dist,
            "fuel_consumed": fuel,
            "calculated_fuel_consumption_l_100km": round(fuel_consumption, 2),
        }
