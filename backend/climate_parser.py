"""Normalizes pytoyoda climate status/settings into the dashboard's consolidated ``climate`` dict.

When HVAC is stopped, ``/v1/vehicle/climate-status`` collapses to ``{"status": "stopped"}``, so the
saved preset from ``/v1/vehicle/climate-settings`` supplies the target temperature and options shown.
All temperatures are stored in °C; the frontend and MQTT convert for display.
"""

import datetime
import logging
from typing import Optional

from . import time_utils
from .config import config_manager
from .vehicle_capabilities import HEATING_KEYS, SEAT_HEATER_KEYS, SEAT_HEATER_LEVELS

_LOGGER = logging.getLogger(__name__)

CLIMATE_ENDPOINTS = ("climate_status", "climate_settings")
CLIMATE_STATES = ("stopped", "starting", "running", "stopping")


class ClimateTelemetryParser:
    """Builds the ``climate`` dict of a vehicle from pytoyoda's ClimateStatus and ClimateSettings."""

    def __init__(self, vehicle, climate_capable: bool = False):
        self.vehicle = vehicle
        self.climate_capable = climate_capable

    @staticmethod
    def empty_options() -> dict:
        return {
            "heating": {key: None for key in HEATING_KEYS},
            "seat_heaters": {key: None for key in SEAT_HEATER_KEYS},
        }

    @classmethod
    def empty(cls) -> dict:
        """The climate dict of a vehicle without any climate data (also used for older cache entries)."""
        return {
            "available": False,
            "error": False,
            "status": None,
            "is_on": None,
            "started_at": None,
            "updated_at": None,
            "duration_minutes": None,
            "current_temp_c": None,
            "target_temp_c": None,
            "using_preset": False,
            **cls.empty_options(),
            "preset": {"target_temp_c": None, "duration_minutes": None, **cls.empty_options()},
        }

    @staticmethod
    def to_celsius(temperature) -> Optional[float]:
        """Normalizes a pytoyoda Temperature(value, unit) to °C (Fahrenheit units are converted)."""
        value = getattr(temperature, "value", None) if temperature is not None else None
        if value is None:
            return None
        unit = str(getattr(temperature, "unit", "") or "").strip().upper().lstrip("°")
        celsius = (float(value) - 32.0) * 5.0 / 9.0 if unit.startswith("F") else float(value)
        return round(celsius, 1)

    @staticmethod
    def to_minutes(duration) -> Optional[int]:
        if duration is None:
            return None
        if isinstance(duration, datetime.timedelta):
            return int(duration.total_seconds() // 60)
        return int(duration)

    @staticmethod
    def parse_seat_level(level) -> Optional[str]:
        if not isinstance(level, str):
            return None
        normalized = level.strip().lower()
        if normalized not in SEAT_HEATER_LEVELS:
            _LOGGER.debug(f"Ignoring unknown seat heater level '{level}'.")
            return None
        return normalized

    @classmethod
    def parse_options(cls, heating_options, seat_options) -> dict:
        """Extracts heating toggles (bool | None) and seat heater levels (str | None)."""
        options = cls.empty_options()
        if heating_options is not None:
            options["heating"] = {key: getattr(heating_options, key, None) for key in HEATING_KEYS}
        if seat_options is not None:
            options["seat_heaters"] = {
                key: cls.parse_seat_level(getattr(seat_options, key, None)) for key in SEAT_HEATER_KEYS
            }
        return options

    def _endpoint_failed(self) -> bool:
        errors = getattr(self.vehicle, "_endpoint_errors", None)
        return isinstance(errors, dict) and any(name in errors for name in CLIMATE_ENDPOINTS)

    def _parse_preset(self, settings) -> dict:
        if settings is None:
            return self.empty()["preset"]
        return {
            "target_temp_c": self.to_celsius(getattr(settings, "temperature", None)),
            "duration_minutes": self.to_minutes(getattr(settings, "duration", None)),
            **self.parse_options(
                getattr(settings, "heating_options", None), getattr(settings, "seat_options", None)
            ),
        }

    @staticmethod
    def _preset_has_data(preset: dict) -> bool:
        return (
            preset["target_temp_c"] is not None
            or preset["duration_minutes"] is not None
            or any(value is not None for value in preset["heating"].values())
            or any(value is not None for value in preset["seat_heaters"].values())
        )

    def parse(self) -> dict:
        """Returns the consolidated climate dict; failures are logged and flagged instead of raised."""
        climate = self.empty()
        climate["error"] = self._endpoint_failed()
        try:
            status = getattr(self.vehicle, "climate_status", None)
            preset = self._parse_preset(getattr(self.vehicle, "climate_settings", None))
            raw_state = getattr(status, "status", None) if status is not None else None
            state = raw_state.lower() if isinstance(raw_state, str) else None
            heating_live = getattr(status, "heating_options", None) if status is not None else None
            seats_live = getattr(status, "seat_options", None) if status is not None else None
            live = self.parse_options(heating_live, seats_live)
            live_target = self.to_celsius(getattr(status, "target_temperature", None)) if status is not None else None
            live_duration = self.to_minutes(getattr(status, "duration", None)) if status is not None else None
            is_on = getattr(status, "is_on", None) if status is not None else None
            preset_has_data = self._preset_has_data(preset)

            climate.update(
                {
                    "available": bool(state is not None or preset_has_data or self.climate_capable),
                    "status": state if state in CLIMATE_STATES else None,
                    "is_on": is_on if isinstance(is_on, bool) else None,
                    "started_at": time_utils.to_local_iso(getattr(status, "started_at", None), config_manager),
                    "updated_at": time_utils.to_local_iso(getattr(status, "updated_at", None), config_manager),
                    "duration_minutes": live_duration if live_duration is not None else preset["duration_minutes"],
                    "current_temp_c": self.to_celsius(getattr(status, "current_temperature", None))
                    if status is not None
                    else None,
                    "target_temp_c": live_target if live_target is not None else preset["target_temp_c"],
                    "heating": live["heating"] if heating_live is not None else preset["heating"],
                    "seat_heaters": live["seat_heaters"] if seats_live is not None else preset["seat_heaters"],
                    "preset": preset,
                }
            )
            if state is not None and state not in CLIMATE_STATES:
                _LOGGER.warning(f"Unknown climate status '{raw_state}' for VIN {getattr(self.vehicle, 'vin', '?')}.")
            sourced_from_preset = heating_live is None or seats_live is None or live_target is None
            climate["using_preset"] = bool(climate["is_on"] is not True and sourced_from_preset and preset_has_data)
        except Exception as e:
            _LOGGER.error(
                f"Error parsing climate data for VIN {getattr(self.vehicle, 'vin', '?')}: {e}", exc_info=True
            )
            climate["error"] = True
        return climate

    def has_fresh_data(self) -> bool:
        """Whether the vehicle object holds any climate payload (used by targeted cache refreshes)."""
        status = getattr(self.vehicle, "climate_status", None)
        settings = getattr(self.vehicle, "climate_settings", None)
        return getattr(status, "status", None) is not None or (
            settings is not None and self._preset_has_data(self._parse_preset(settings))
        )
