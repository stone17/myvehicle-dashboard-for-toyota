"""Capability inspection for remote actuation and climate features of a pytoyoda Vehicle.

Toyota reports capabilities in three places of the vehicle registry (``extended_capabilities``,
``features`` and ``remote_service_capabilities``). Some BEV/PHEV models omit sub-flags there even
though the climate endpoints return the matching options, so payload presence is used as a fallback.
"""

import logging
from typing import Dict, Iterable, List, Optional

_LOGGER = logging.getLogger(__name__)

# Containers of the vehicle registry (VehicleGuidModel) holding capability flags.
CAPABILITY_CONTAINERS = ("extended_capabilities", "features", "remote_service_capabilities")

# Heating toggles and seat heater roles shared by the parser, command service and MQTT sensors.
HEATING_KEYS = ("front_defroster", "rear_defogger", "steering_heater")
SEAT_HEATER_KEYS = ("driver_seat", "passenger_seat", "rear_driver_seat", "rear_passenger_seat")
SEAT_HEATER_LEVELS = ("off", "low", "medium", "high")

# C-struct-like capability specification: capability key -> registry flag names (any container).
CAPABILITY_FLAGS: Dict[str, tuple] = {
    "door_lock": ("door_lock_unlock_capable", "door_lock_capable", "dlock_unlock_capable"),
    "trunk_lock": ("trunk_lock_unlock_capable", "trunk_capable"),
    "status_refresh": ("vehicle_status",),
    "front_defroster": ("front_defogger",),
    "rear_defogger": ("rear_defogger",),
    "steering_heater": ("steering_heater", "steering_wheel_heater_capable"),
}

# Role-based seat keys (LHD/RHD safe, matching Toyota's V2 climate API) -> registry flag names.
SEAT_HEATER_FLAGS: Dict[str, tuple] = {
    "driver_seat": ("front_driver_seat_heater",),
    "passenger_seat": ("front_passenger_seat_heater",),
    "rear_driver_seat": ("rear_driver_seat_heater",),
    "rear_passenger_seat": ("rear_passenger_seat_heater",),
}


class CapabilityInspector:
    """Reads capability flags from a pytoyoda Vehicle; only real booleans count (never guessed)."""

    def __init__(self, vehicle):
        self.vehicle = vehicle

    def _flag_values(self, names: Iterable[str]) -> List[bool]:
        """Returns every explicitly reported boolean for the given flag names across all containers."""
        vehicle_info = getattr(self.vehicle, "_vehicle_info", None)
        values: List[bool] = []
        for container_name in CAPABILITY_CONTAINERS:
            container = getattr(vehicle_info, container_name, None)
            if container is None:
                continue
            for name in names:
                value = getattr(container, name, None)
                if isinstance(value, bool):
                    values.append(value)
        return values

    def any_flag(self, names: Iterable[str]) -> bool:
        return any(self._flag_values(names))

    def explicitly_unsupported(self, names: Iterable[str]) -> bool:
        """True only when the registry reports the flags and every reported value is False."""
        values = self._flag_values(names)
        return bool(values) and not any(values)

    def climate_capable(self) -> bool:
        """Delegates to pytoyoda's own climate detection (features + extended capabilities)."""
        detector = getattr(self.vehicle, "_climate_capable", None)
        if not callable(detector):
            return False
        try:
            return detector() is True
        except Exception as e:
            _LOGGER.error(f"Failed to evaluate climate capability: {e}", exc_info=True)
            return False

    def build(self, climate: Optional[dict] = None) -> dict:
        """Builds the consolidated capabilities dict, using climate payload presence as a fallback."""
        climate = climate or {}
        preset = climate.get("preset") or {}

        def present(section: str, key: str) -> bool:
            return (climate.get(section) or {}).get(key) is not None or (preset.get(section) or {}).get(key) is not None

        capabilities = {
            "climate": self.climate_capable() or bool(climate.get("available") and climate.get("status") is not None),
            "door_lock": self.any_flag(CAPABILITY_FLAGS["door_lock"]),
            "trunk_lock": self.any_flag(CAPABILITY_FLAGS["trunk_lock"]),
            "status_refresh": self.any_flag(CAPABILITY_FLAGS["status_refresh"]),
        }
        for key in HEATING_KEYS:
            capabilities[key] = self.any_flag(CAPABILITY_FLAGS[key]) or present("heating", key)
        capabilities["seat_heaters"] = {
            key: self.any_flag(flags) or present("seat_heaters", key) for key, flags in SEAT_HEATER_FLAGS.items()
        }
        return capabilities
