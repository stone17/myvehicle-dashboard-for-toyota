import datetime
import logging
from typing import Dict

from . import time_utils
from .config import config_manager

_LOGGER = logging.getLogger(__name__)

# C-struct-like seat position mapping shared across doors and windows
SEAT_ATTR_MAP: Dict[str, str] = {
    "driver_seat": "front_left",
    "passenger_seat": "front_right",
    "driver_rear_seat": "rear_left",
    "passenger_rear_seat": "rear_right",
}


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
            "is_hybrid": self.vehicle.type in ["hybrid", "phev"],
            "model_name": getattr(self.vehicle._vehicle_info, "car_model_name", "Unknown Model"),
            "dashboard": {},
            "statistics": {"overall": {}, "daily": {}},
            "status": {},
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
                "latitude": latitude,
                "longitude": longitude,
                "address": address,
            }

        self._parse_lock_status(vehicle_info, vehicle_info["last_updated"])

        if hasattr(self.vehicle, "notifications") and self.vehicle.notifications:
            vehicle_info["notifications"] = [
                notification.model_dump(mode="json") for notification in self.vehicle.notifications
            ]

        return vehicle_info

    def _parse_lock_status(self, vehicle_info: dict, default_last_updated: str) -> None:
        """Extracts door, window, hood, and trunk lock/closure status."""
        doors_status = {
            pos: {"closed": True, "locked": False} for pos in SEAT_ATTR_MAP.values()
        }
        windows_status = {
            pos: {"closed": True} for pos in SEAT_ATTR_MAP.values()
        }
        hood_closed, trunk_closed, trunk_locked = True, True, False
        last_update_timestamp = default_last_updated
        lock_status_error = False

        if hasattr(self.vehicle, "lock_status") and self.vehicle.lock_status:
            try:
                lock_status = self.vehicle.lock_status
                ts = getattr(
                    lock_status,
                    "last_update_timestamp",
                    getattr(lock_status, "timestamp", None),
                )
                if ts:
                    if isinstance(ts, datetime.datetime):
                        ts_utc = time_utils.convert_to_naive_utc(ts, config_manager)
                        ts_local = time_utils.convert_utc_to_local_aware(ts_utc, config_manager)
                        last_update_timestamp = ts_local.isoformat()
                    else:
                        last_update_timestamp = str(ts)

                if hasattr(lock_status, "doors") and lock_status.doors:
                    for attr_name, key in SEAT_ATTR_MAP.items():
                        door_obj = getattr(lock_status.doors, attr_name, None)
                        if door_obj is not None:
                            locked_status = False if door_obj.locked is None else door_obj.locked
                            closed_status = (
                                door_obj.closed if door_obj.closed is not None else locked_status
                            )
                            doors_status[key] = {"closed": closed_status, "locked": locked_status}

                    trunk_obj = getattr(lock_status.doors, "trunk", None)
                    if trunk_obj is not None:
                        if trunk_obj.closed is not None:
                            trunk_closed = trunk_obj.closed
                        if trunk_obj.locked is not None:
                            trunk_locked = trunk_obj.locked

                if hasattr(lock_status, "windows") and lock_status.windows:
                    for attr_name, key in SEAT_ATTR_MAP.items():
                        window_obj = getattr(lock_status.windows, attr_name, None)
                        if window_obj is not None:
                            windows_status[key] = {
                                "closed": True if window_obj.closed is None else window_obj.closed
                            }

                hood_obj = getattr(lock_status, "hood", None)
                if hood_obj is not None and hood_obj.closed is not None:
                    hood_closed = hood_obj.closed

            except Exception as e:
                _LOGGER.error(f"Error parsing lock status for VIN {self.vehicle.vin}: {e}", exc_info=True)
                lock_status_error = True

        vehicle_info["status"] = {
            "doors": doors_status,
            "windows": windows_status,
            "hood_closed": hood_closed,
            "trunk_closed": trunk_closed,
            "trunk_locked": trunk_locked,
            "last_update_timestamp": last_update_timestamp,
            "error": lock_status_error,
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
