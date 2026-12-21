"""Climate telemetry, capability inference and targeted slice refreshes of VehicleParser."""

import logging

import pytest
from pytoyoda.exceptions import ToyotaApiError

from backend.climate_parser import ClimateTelemetryParser
from backend.vehicle_capabilities import CapabilityInspector
from backend.vehicle_parser import VehicleParser
from toyota_fakes import (
    build_api,
    build_vehicle,
    climate_settings,
    climate_status,
    lock_status,
)

RUNNING_STATUS = {
    "status": "running",
    "startedAt": "2026-12-20T07:00:00Z",
    "updatedAt": "2026-12-20T07:05:00Z",
    "duration": 15,
    "currentTemperature": {"value": 68, "unit": "F"},
    "targetTemperature": {"value": 72, "unit": "°F"},
    "heatingOptions": {"frontDefroster": "on", "rearDefogger": "off", "steeringHeater": "on"},
    "seatOptions": {"driverSeat": "HIGH", "passengerSeat": "low"},
}
PRESET = {
    "duration": 10,
    "temperature": {"value": 21.5, "unit": "C"},
    "heatingOptions": {"frontDefroster": "off", "rearDefogger": "on", "steeringHeater": "off"},
    "seatOptions": {"driverSeat": "medium", "passengerSeat": "off", "rearDriverSeat": "off"},
}


async def _info(vehicle) -> dict:
    return await VehicleParser(vehicle).build_info_dict()


@pytest.mark.asyncio
async def test_running_climate_uses_live_values_and_normalizes_fahrenheit():
    vehicle = build_vehicle(
        endpoint_data={"climate_status": climate_status(RUNNING_STATUS), "climate_settings": climate_settings(PRESET)}
    )
    climate = (await _info(vehicle))["climate"]

    assert climate["status"] == "running" and climate["is_on"] is True
    assert climate["current_temp_c"] == 20.0
    assert climate["target_temp_c"] == 22.2
    assert climate["duration_minutes"] == 15
    assert climate["heating"] == {"front_defroster": True, "rear_defogger": False, "steering_heater": True}
    assert climate["seat_heaters"]["driver_seat"] == "high"
    assert climate["seat_heaters"]["passenger_seat"] == "low"
    assert climate["using_preset"] is False
    assert climate["started_at"] is not None and climate["preset"]["target_temp_c"] == 21.5


@pytest.mark.asyncio
async def test_stopped_climate_falls_back_to_preset():
    vehicle = build_vehicle(
        endpoint_data={
            "climate_status": climate_status({"status": "stopped"}),
            "climate_settings": climate_settings(PRESET),
        }
    )
    climate = (await _info(vehicle))["climate"]

    assert climate["status"] == "stopped" and climate["is_on"] is False
    assert climate["available"] is True and climate["error"] is False
    assert climate["using_preset"] is True
    assert climate["target_temp_c"] == 21.5 and climate["duration_minutes"] == 10
    assert climate["heating"] == {"front_defroster": False, "rear_defogger": True, "steering_heater": False}
    assert climate["seat_heaters"] == {
        "driver_seat": "medium",
        "passenger_seat": "off",
        "rear_driver_seat": "off",
        "rear_passenger_seat": None,
    }
    assert climate["current_temp_c"] is None


@pytest.mark.asyncio
async def test_build_info_dict_stays_backwards_compatible():
    import datetime as _dt

    status = lock_status(locked=True, trunk_locked=False)
    status.payload.last_update_timestamp = _dt.datetime(2026, 12, 20, 8, 30, tzinfo=_dt.timezone.utc)
    vehicle = build_vehicle(endpoint_data={"status": status})
    info = await _info(vehicle)

    for key in ("vin", "alias", "is_hybrid", "model_name", "dashboard", "statistics", "status", "notifications"):
        assert key in info
    assert info["status"]["doors"]["front_left"] == {"closed": True, "locked": True}
    assert info["status"]["trunk_locked"] is False
    assert info["status"]["last_update_timestamp"].startswith("2026-12-20T")
    assert set(info["climate"]) >= {"available", "status", "preset", "heating", "seat_heaters"}


@pytest.mark.asyncio
async def test_capabilities_from_registry_flags():
    capabilities = (await _info(build_vehicle()))["capabilities"]

    assert capabilities["climate"] is True
    assert capabilities["door_lock"] is True and capabilities["trunk_lock"] is True
    assert capabilities["status_refresh"] is True
    assert capabilities["steering_heater"] is True
    assert capabilities["front_defroster"] is False
    assert capabilities["seat_heaters"] == {
        "driver_seat": True,
        "passenger_seat": True,
        "rear_driver_seat": False,
        "rear_passenger_seat": False,
    }


@pytest.mark.asyncio
async def test_capabilities_fall_back_to_climate_payload_presence():
    """BEV/PHEV registries may omit sub-flags although the climate endpoints return the options."""
    vehicle = build_vehicle(
        capabilities={"extendedCapabilities": {"econnectClimateCapable": True}},
        endpoint_data={"climate_status": climate_status({"status": "stopped"}), "climate_settings": climate_settings(PRESET)},
    )
    capabilities = (await _info(vehicle))["capabilities"]

    assert capabilities["climate"] is True
    assert capabilities["door_lock"] is False and capabilities["trunk_lock"] is False
    assert capabilities["front_defroster"] is True and capabilities["rear_defogger"] is True
    assert capabilities["seat_heaters"]["rear_driver_seat"] is True
    assert capabilities["seat_heaters"]["rear_passenger_seat"] is False


@pytest.mark.asyncio
async def test_vehicle_without_climate_support():
    vehicle = build_vehicle(capabilities={"extendedCapabilities": {"vehicleStatus": True}})
    info = await _info(vehicle)

    assert info["capabilities"]["climate"] is False
    assert info["climate"]["available"] is False and info["climate"]["status"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("left_hand_drive", [True, False])
async def test_seat_heater_keys_are_role_based_for_lhd_and_rhd(left_hand_drive):
    status = lock_status()
    status.payload.left_hand_drive = left_hand_drive
    vehicle = build_vehicle(endpoint_data={"status": status, "climate_status": climate_status(RUNNING_STATUS)})
    climate = (await _info(vehicle))["climate"]

    assert climate["seat_heaters"]["driver_seat"] == "high"
    assert climate["seat_heaters"]["passenger_seat"] == "low"


@pytest.mark.asyncio
async def test_failed_optional_climate_endpoint_is_flagged():
    api = build_api(get_remote_status=lock_status(), get_climate_settings=climate_settings(PRESET))
    api.get_climate_status.side_effect = ToyotaApiError("Request Failed. 500, boom.")
    vehicle = build_vehicle(api=api)
    await vehicle.update()
    climate = (await _info(vehicle))["climate"]

    assert climate["error"] is True
    assert climate["status"] is None
    assert climate["target_temp_c"] == 21.5


def test_unknown_climate_state_and_seat_level_are_ignored(caplog):
    vehicle = build_vehicle(
        endpoint_data={"climate_status": climate_status({"status": "warming", "seatOptions": {"driverSeat": "max"}})}
    )
    with caplog.at_level(logging.WARNING, logger="backend.climate_parser"):
        climate = ClimateTelemetryParser(vehicle, climate_capable=True).parse()

    assert climate["status"] is None
    assert climate["seat_heaters"]["driver_seat"] is None
    assert "Unknown climate status 'warming'" in caplog.text


def test_parse_errors_are_logged_and_flagged(caplog):
    class BrokenVehicle:
        vin = "BROKEN"
        _endpoint_errors = {}

        @property
        def climate_status(self):
            raise RuntimeError("payload exploded")

    climate = ClimateTelemetryParser(BrokenVehicle()).parse()

    assert climate["error"] is True
    assert "payload exploded" in caplog.text


def test_capability_inspector_handles_detector_errors(caplog):
    class Detector:
        def _climate_capable(self):
            raise RuntimeError("detector broke")

    assert CapabilityInspector(Detector()).climate_capable() is False
    assert CapabilityInspector(object()).climate_capable() is False
    assert "detector broke" in caplog.text


def test_explicitly_unsupported_requires_reported_flags():
    unsupported = CapabilityInspector(build_vehicle(capabilities={"extendedCapabilities": {"doorLockUnlockCapable": False}}))
    unknown = CapabilityInspector(build_vehicle(capabilities={}))

    assert unsupported.explicitly_unsupported(("door_lock_unlock_capable",)) is True
    assert unknown.explicitly_unsupported(("door_lock_unlock_capable",)) is False


# --- Targeted slice refreshes ------------------------------------------------------------------


def _cached_vehicle() -> dict:
    return {
        "vin": "TESTVIN0000000001",
        "dashboard": {"odometer": 1234},
        "statistics": {"overall": {"total_distance_km": 99}},
        "service_history": [{"id": 1}],
        "status": {"doors": {"front_left": {"closed": True, "locked": False}}, "last_update_timestamp": "old"},
        "climate": {**ClimateTelemetryParser.empty(), "status": "starting", "is_on": True},
        "capabilities": {},
    }


def test_status_slice_refresh_keeps_other_sections():
    cached = _cached_vehicle()
    vehicle = build_vehicle(endpoint_data={"status": lock_status(locked=True)})

    VehicleParser(vehicle).apply_refreshed_slices(cached, ["status"])

    assert cached["status"]["doors"]["front_left"]["locked"] is True
    assert cached["capabilities"]["door_lock"] is True
    assert cached["dashboard"] == {"odometer": 1234}
    assert cached["statistics"] == {"overall": {"total_distance_km": 99}}
    assert cached["service_history"] == [{"id": 1}]
    assert cached["climate"]["status"] == "starting"


def test_climate_slice_refresh_parses_each_slice_once():
    cached = _cached_vehicle()
    vehicle = build_vehicle(endpoint_data={"climate_status": climate_status(RUNNING_STATUS)})

    VehicleParser(vehicle).apply_refreshed_slices(cached, ["climate_status", "climate_settings", "unknown"])

    assert cached["climate"]["status"] == "running"
    assert cached["climate"]["current_temp_c"] == 20.0
    assert cached["status"]["last_update_timestamp"] == "old"
    assert cached["dashboard"] == {"odometer": 1234}


def test_slice_refresh_without_fresh_data_keeps_cache(caplog):
    cached = _cached_vehicle()
    vehicle = build_vehicle()
    vehicle._endpoint_errors["climate_status"] = ToyotaApiError("down")
    parser = VehicleParser(vehicle)

    parser.parse_status_slice(cached)
    parser.parse_climate_slice(cached)

    assert cached["status"]["last_update_timestamp"] == "old"
    assert cached["climate"]["status"] == "starting"
    assert cached["climate"]["error"] is True
    assert "keeping cached status" in caplog.text and "keeping cached climate" in caplog.text
