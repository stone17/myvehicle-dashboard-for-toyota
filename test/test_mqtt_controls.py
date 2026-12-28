"""Charging, door and window entities and the Home Assistant controls (lock, climate)."""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml
from pytoyoda.models.endpoints.electric import ElectricResponseModel

from backend.command_models import build_mqtt_command
from backend.command_service import LockRemoteCommand
from backend.config import DEFAULT_CONFIG_PATH, config_manager
from backend.mqtt import SENSOR_DEFINITIONS, MqttHandler
from backend.vehicle_parser import VehicleParser, is_charging
from toyota_fakes import VIN, build_vehicle, climate_status, lock_status

BASE = f"mytoyota/{VIN}"
LOCK_CONFIG = f"homeassistant/lock/{VIN}_lock_control/config"
CLIMATE_CONFIG = f"homeassistant/switch/{VIN}_climate_control/config"
CONTROLS = ("lock_control", "climate_control")
CLOSURES = ("doors_open", "windows_open", "trunk_open", "hood_open")


def publish(info, sensors, mqtt_extra=None, override=False):
    """Publishes a vehicle with discovery; returns the messages by topic ('' stays a string)."""
    config = {
        "enabled": True,
        "host": "x",
        "base_topic": "mytoyota/{vin}",
        "enabled_sensors": sensors if isinstance(sensors, dict) else dict.fromkeys(sensors, True),
        **(mqtt_extra or {}),
    }
    client = MagicMock()
    handler = MqttHandler()
    with patch.dict(config_manager.settings, {"mqtt": config}), patch.object(
        handler, "_get_publisher_client", return_value=client
    ):
        handler.publish(info, autodiscovery=True, override_config=config if override else None)
    assert all(call.kwargs["retain"] is True for call in client.publish.call_args_list)
    messages = {call.args[0]: call.args[1] for call in client.publish.call_args_list}
    messages.pop("mytoyota/status", None)  # Plain text: online or offline.
    return {topic: json.loads(message) if message else "" for topic, message in messages.items()}


async def vehicle_info(**kwargs):
    return await VehicleParser(build_vehicle(**kwargs)).build_info_dict()


def electric(**payload):
    return {"electric_status": ElectricResponseModel.model_validate({"payload": payload})}


# --- Charging ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status, expected",
    [("charging", True), ("CHARGING", True), ("chargeComplete", False), ("plugged", False), ("none", False), (None, None)],
)
def test_is_charging(status, expected):
    assert is_charging(status) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload, state, minutes",
    [
        ({"chargingStatus": "charging", "remainingChargeTime": 95}, "ON", 95),
        ({"chargingStatus": "charging", "remainingChargeTime": 0}, "ON", 0),
        ({"chargingStatus": "charging", "remainingChargeTime": 65535}, "ON", None),
        ({"chargingStatus": "plugged", "remainingChargeTime": 95}, "OFF", None),
        ({"chargingStatus": "none", "remainingChargeTime": 65535}, "OFF", None),
        ({}, None, None),
    ],
)
async def test_charging_entities(payload, state, minutes):
    info = await vehicle_info(endpoint_data=electric(**payload))
    messages = publish(info, ("charging_status", "charging", "charge_time_remaining"), {"ha_extras": True})

    # Missing values are sent as null: the last "95 minutes" must not stay after the cable is pulled.
    assert messages[f"{BASE}/charging"] == {"value": state}
    assert messages[f"{BASE}/charge_time_remaining"] == {"value": minutes}
    assert messages[f"{BASE}/charging_status"] == {"value": payload.get("chargingStatus")}
    config = messages[f"homeassistant/binary_sensor/{VIN}_charging/config"]
    assert config["device_class"] == "battery_charging" and config["state_topic"] == f"{BASE}/charging"
    config = messages[f"homeassistant/sensor/{VIN}_charge_time_remaining/config"]
    assert config["unit_of_measurement"] == "min" and config["device_class"] == "duration"


@pytest.mark.asyncio
@pytest.mark.parametrize("fuel_type, expected", [("B", True), ("I", True), ("E", False), ("G", False)])
async def test_hybrids_are_recognised(fuel_type, expected):
    assert (await vehicle_info(capabilities={"fuelType": fuel_type}))["is_hybrid"] is expected


# --- Doors and windows -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_closures_are_unknown_without_data_but_the_old_fields_stay():
    info = await vehicle_info()
    messages = publish(info, (*CLOSURES, "lock_status"))

    assert [messages[f"{BASE}/{key}"]["value"] for key in CLOSURES] == [None] * 4
    assert messages[f"{BASE}/lock_status"] == {"value": "Open"}
    assert info["status"]["doors"]["front_left"] == {"closed": True, "locked": False}
    assert info["status"]["hood_closed"] is True and info["status"]["trunk_closed"] is True


@pytest.mark.asyncio
async def test_open_door_is_reported_and_named():
    status = lock_status()
    status.payload.doors.rear_left.open_status.status = "open"
    messages = publish(await vehicle_info(endpoint_data={"status": status}), CLOSURES)

    assert messages[f"{BASE}/doors_open"] == {
        "value": "ON", "attributes": {"open": ["rear_left"], "not_reported": []}
    }
    assert messages[f"{BASE}/trunk_open"] == {"value": "OFF"} and messages[f"{BASE}/hood_open"] == {"value": "OFF"}
    # The fake car reports no windows.
    assert messages[f"{BASE}/windows_open"]["value"] is None
    config = messages[f"homeassistant/binary_sensor/{VIN}_doors_open/config"]
    assert config["device_class"] == "door" and "icon" not in config


@pytest.mark.asyncio
@pytest.mark.parametrize("missing, doors, lock", [("rear", "OFF", "LOCKED"), ("front", None, None)])
async def test_cars_without_rear_doors_are_not_unknown(remote, missing, doors, lock):
    remote["allow_mqtt_commands"] = True
    status = lock_status(locked=True)
    for name in ("rear_left", "rear_right") if missing == "rear" else ("driver", "passenger"):
        setattr(status.payload.doors, name, None)
    messages = publish(await vehicle_info(endpoint_data={"status": status}), ("doors_open", "lock_control"))
    assert messages[f"{BASE}/doors_open"]["value"] == doors
    assert messages[f"{BASE}/lock_control"]["value"] == lock


# --- Controls ----------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_controls_send_valid_commands(remote):
    remote["allow_mqtt_commands"] = True
    data = {"status": lock_status(locked=False), "climate_status": climate_status({"status": "running"})}
    messages = publish(await vehicle_info(endpoint_data=data), CONTROLS)

    assert messages[f"{BASE}/lock_control"] == {"value": "UNLOCKED"}
    assert messages[f"{BASE}/climate_control"] == {"value": "ON"}
    lock, climate = messages[LOCK_CONFIG], messages[CLIMATE_CONFIG]
    assert lock["command_topic"] == climate["command_topic"] == "mytoyota/command"
    assert (lock["state_locked"], lock["state_unlocked"]) == ("LOCKED", "UNLOCKED")
    sent = {
        "door_lock": lock["payload_lock"],
        "door_unlock": lock["payload_unlock"],
        "climate_start": climate["payload_on"],
        "climate_stop": climate["payload_off"],
    }
    for name, payload in sent.items():
        payload = json.loads(payload)
        assert payload["vin"] == VIN and build_mqtt_command(payload).name == name


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change, removed",
    [
        ({"enabled": False}, {LOCK_CONFIG, CLIMATE_CONFIG}),
        ({"allow_mqtt_commands": False}, {LOCK_CONFIG, CLIMATE_CONFIG}),
        ({"allow_locks": False}, {LOCK_CONFIG}),
        ({"allow_climate": False}, {CLIMATE_CONFIG}),
    ],
)
async def test_controls_disappear_when_remote_control_is_switched_off(remote, change, removed):
    remote.update({"allow_mqtt_commands": True, **change})
    info = await vehicle_info(endpoint_data={"status": lock_status()})
    messages = publish(info, CONTROLS)
    assert {topic for topic, message in messages.items() if message == ""} == removed
    assert (f"{BASE}/lock_control" in messages) is (LOCK_CONFIG not in removed)

    # A test from the settings page must not remove anything.
    assert "" not in publish(info, CONTROLS, override=True).values()


@pytest.mark.asyncio
async def test_controls_are_refused_without_login_wall_and_removed_when_deselected(remote, monkeypatch):
    remote["allow_mqtt_commands"] = True
    info = await vehicle_info()
    assert publish(info, dict.fromkeys(CONTROLS, False)) == {LOCK_CONFIG: "", CLIMATE_CONFIG: ""}
    monkeypatch.setenv("ALLOW_UNSECURE", "true")
    assert publish(info, CONTROLS) == {LOCK_CONFIG: "", CLIMATE_CONFIG: ""}


@pytest.mark.asyncio
async def test_unsupported_controls_are_not_announced_or_published(remote):
    remote["allow_mqtt_commands"] = True
    unsupported = await vehicle_info(capabilities={})
    assert publish(unsupported, CONTROLS) == {LOCK_CONFIG: "", CLIMATE_CONFIG: ""}
    assert publish(unsupported, CONTROLS, override=True) == {}


@pytest.mark.asyncio
async def test_lock_entity_follows_an_accepted_command(remote):
    remote["allow_mqtt_commands"] = True
    info = await vehicle_info(endpoint_data={"status": lock_status(locked=False, trunk_locked=False)})
    LockRemoteCommand("lock").apply_optimistic(info, "2026-12-28T12:00:00+01:00")
    assert publish(info, CONTROLS)[f"{BASE}/lock_control"] == {"value": "LOCKED"}
    assert info["status"]["reported"]["trunk"] == {"closed": True, "locked": True}

    # Unlocking only the trunk keeps the doors locked.
    LockRemoteCommand("unlock", target="trunk").apply_optimistic(info, "2026-12-28T12:01:00+01:00")
    assert publish(info, CONTROLS)[f"{BASE}/lock_control"] == {"value": "LOCKED"}
    assert info["status"]["reported"]["trunk"] == {"closed": True, "locked": False}


@pytest.mark.asyncio
async def test_optimistic_lock_does_not_fabricate_unreported_doors_or_trunk(remote):
    remote["allow_mqtt_commands"] = True
    # A car without lock-status telemetry keeps lock_control unknown instead of getting stuck on LOCKED.
    no_telemetry = await vehicle_info()
    LockRemoteCommand("lock").apply_optimistic(no_telemetry, "2026-12-28T12:00:00+01:00")
    assert no_telemetry["status"]["doors"]["front_left"]["locked"] is True
    assert publish(no_telemetry, CONTROLS)[f"{BASE}/lock_control"] == {"value": None}
    assert no_telemetry["status"]["reported"]["trunk"] == {"closed": None, "locked": None}

    # A 2-door car without rear doors or trunk lock telemetry only updates the reported front doors.
    status = lock_status(locked=False)
    for name in ("rear_left", "rear_right", "rear_back"):
        setattr(status.payload.doors, name, None)
    two_door = await vehicle_info(endpoint_data={"status": status})
    LockRemoteCommand("lock").apply_optimistic(two_door, "2026-12-28T12:00:00+01:00")
    assert publish(two_door, CONTROLS)[f"{BASE}/lock_control"] == {"value": "LOCKED"}
    assert two_door["status"]["reported"]["doors"]["rear_left"] == {"closed": None, "locked": None}
    assert two_door["status"]["reported"]["trunk"] == {"closed": None, "locked": None}


# --- Settings ----------------------------------------------------------------------------------


def test_every_entity_can_be_selected_in_the_settings():
    root = Path(__file__).resolve().parent.parent
    script = (root / "frontend/static/js/settings.js").read_text(encoding="utf-8")
    listed = re.findall(r"^    (\w+):", re.search(r"const MQTT_SENSORS = \{(.*?)\n\};", script, re.S).group(1), re.M)
    defaults = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))["mqtt"]["enabled_sensors"]
    assert set(listed) == set(SENSOR_DEFINITIONS) == set(defaults)
    assert not any(defaults[key] for key, meta in SENSOR_DEFINITIONS.items() if "control" in meta)
