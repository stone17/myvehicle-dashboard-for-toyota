import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.mqtt import MqttHandler


@patch("backend.config.config_manager.update_and_reload")
def test_mqtt_polling_command(mock_update_reload):
    """Tests that a valid polling command calls the config update function."""
    handler = MqttHandler()

    mock_msg = MagicMock()
    mock_msg.topic = "mytoyota/command"
    mock_msg.payload = b'{"setting": "polling", "value": {"mode": "interval", "interval_seconds": 300}}'

    handler._on_message(None, None, mock_msg)

    mock_update_reload.assert_called_once_with(
        ["web_server", "polling"],
        {"mode": "interval", "interval_seconds": 300},
    )


def test_mqtt_invalid_command(caplog):
    """Tests that an invalid command is logged correctly and does not crash."""
    handler = MqttHandler()

    mock_msg = MagicMock()
    mock_msg.topic = "mytoyota/command"
    mock_msg.payload = b'{"invalid": "payload"}'

    handler._on_message(None, None, mock_msg)

    assert "Invalid MQTT command payload" in caplog.text


@patch("backend.mqtt.mqtt_client.Client")
def test_mqtt_publish_data(MockMqttClient):
    """Tests that vehicle data is correctly formatted and published for key sensors."""
    mock_client_instance = MockMqttClient.return_value

    from backend.config import config_manager

    test_mqtt_config = {
        "enabled": True,
        "broker": "localhost",
        "base_topic": "mytoyota/{vin}",
        "enabled_sensors": {
            "odometer": True,
            "fuel_level": True,
            "lock_status": True,
        },
    }
    with patch.dict(config_manager.settings, {"mqtt": test_mqtt_config}):
        handler = MqttHandler()

        vehicle_data = {
            "vin": "TESTVIN123",
            "alias": "Test RAV4",
            "dashboard": {
                "odometer": 12345,
                "fuel_level": 75,
            },
            "statistics": {"overall": {}},
            "status": {"doors": {"driver_seat": {"locked": True}}},
        }

        handler.publish(vehicle_data)

    mock_client_instance.connect.assert_called_once()
    mock_client_instance.loop_start.assert_called_once()

    mock_client_instance.publish.assert_any_call(
        "mytoyota/TESTVIN123/odometer",
        json.dumps({"value": 12345}),
        retain=True,
    )
    mock_client_instance.publish.assert_any_call(
        "mytoyota/TESTVIN123/fuel_level",
        json.dumps({"value": 75}),
        retain=True,
    )
    mock_client_instance.publish.assert_any_call(
        "mytoyota/TESTVIN123/lock_status",
        json.dumps({"value": "Locked"}),
        retain=True,
    )

    mock_client_instance.loop_stop.assert_called_once()
    mock_client_instance.disconnect.assert_called_once()


def test_publish_method_logic():
    """Tests the high-level logic of the publish method, ensuring it calls helpers correctly."""
    handler = MqttHandler()
    with patch.object(handler, "_get_publisher_client") as mock_get_client, patch.object(
        handler, "_publish_autodiscovery_configs"
    ) as mock_autodiscovery, patch.object(
        handler, "_publish_vehicle_data"
    ) as mock_publish_data:
        mock_client = MagicMock()
        mock_get_client.return_value = mock_client
        vehicle_data = {"vin": "TESTVIN123"}

        handler.publish(vehicle_data, autodiscovery=True)
        mock_autodiscovery.assert_called_once_with(mock_client, vehicle_data, None)
        mock_publish_data.assert_called_once_with(mock_client, vehicle_data, None)

        mock_autodiscovery.reset_mock()
        mock_publish_data.reset_mock()
        handler.publish(vehicle_data, autodiscovery=False)
        mock_autodiscovery.assert_not_called()
        mock_publish_data.assert_called_once_with(mock_client, vehicle_data, None)


def _publish_with_mocked_client(mock_client):
    handler = MqttHandler()
    test_mqtt_config = {
        "enabled": True,
        "broker": "localhost",
        "base_topic": "mytoyota/{vin}",
        "enabled_sensors": {"odometer": True, "fuel_level": True},
    }
    from backend.config import config_manager

    with patch.dict(config_manager.settings, {"mqtt": test_mqtt_config}), patch.object(
        handler, "_get_publisher_client", return_value=mock_client
    ):
        handler.publish(
            {"vin": "WAITVIN", "dashboard": {"odometer": 100, "fuel_level": 50}},
            autodiscovery=True,
        )


def test_publish_waits_for_message_handles_before_disconnect():
    """Every queued message is confirmed via wait_for_publish before the client disconnects."""
    tracker = MagicMock()
    mock_client = MagicMock()
    info = MagicMock()
    info.is_published.return_value = True
    mock_client.publish.return_value = info
    tracker.attach_mock(info.wait_for_publish, "wait_for_publish")
    tracker.attach_mock(mock_client.disconnect, "disconnect")
    tracker.attach_mock(mock_client.loop_stop, "loop_stop")

    _publish_with_mocked_client(mock_client)

    # 2 autodiscovery configs + 2 state messages
    assert mock_client.publish.call_count == 4
    call_names = [c[0] for c in tracker.mock_calls]
    assert call_names.count("wait_for_publish") == 4
    assert call_names.index("disconnect") > max(
        i for i, name in enumerate(call_names) if name == "wait_for_publish"
    )
    info.wait_for_publish.assert_called_with(timeout=5.0)


def test_publish_logs_failed_handles_and_still_disconnects(caplog):
    mock_client = MagicMock()
    info = MagicMock()
    info.mid = 7
    info.wait_for_publish.side_effect = RuntimeError("connection lost")
    mock_client.publish.return_value = info

    _publish_with_mocked_client(mock_client)

    assert "failed to publish: connection lost" in caplog.text
    mock_client.disconnect.assert_called_once()
    mock_client.loop_stop.assert_called_once()


SERVICE_FORECAST = {
    "status": "due_soon",
    "remaining_km": 804.67,
    "next_due_km": 45000.0,
    "due_date": "2027-01-17",
    "due_reason": "distance",
    "days_until_due": 29,
    "anchor_km": 30000.0,
    "anchor_date": "2026-02-10",
    "anchor_source": "service_history",
}


def _service_mqtt_config():
    return {
        "enabled": True,
        "broker": "localhost",
        "base_topic": "mytoyota/{vin}",
        "discovery_prefix": "homeassistant",
        "enabled_sensors": {"service_distance": True, "service_due_date": True},
    }


@pytest.mark.parametrize("unit_system, remaining", [("metric", 805), ("imperial_uk", 500)])
@patch("backend.mqtt.mqtt_client.Client")
def test_mqtt_service_sensors_publish_value_and_attributes(MockMqttClient, unit_system, remaining):
    from backend.config import config_manager

    client = MockMqttClient.return_value
    with patch.dict(config_manager.settings, {"mqtt": _service_mqtt_config(), "unit_system": unit_system}), patch(
        "backend.mqtt.MileageService.forecast_for_vin", return_value=SERVICE_FORECAST
    ) as forecast_mock:
        MqttHandler().publish({"vin": "SVCVIN", "alias": "Yaris"}, autodiscovery=True)

    forecast_mock.assert_called_once_with("SVCVIN")
    published = {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}

    distance = published["mytoyota/SVCVIN/service_distance"]
    assert distance["value"] == remaining
    assert distance["attributes"]["status"] == "due_soon"
    assert distance["attributes"]["last_service_source"] == "service_history"
    assert published["mytoyota/SVCVIN/service_due_date"]["value"] == "2027-01-17"

    due_config = published["homeassistant/sensor/SVCVIN_service_due_date/config"]
    assert due_config["device_class"] == "date"
    assert due_config["json_attributes_topic"] == "mytoyota/SVCVIN/service_due_date"
    assert "unit_of_measurement" not in due_config
    distance_config = published["homeassistant/sensor/SVCVIN_service_distance/config"]
    assert distance_config["unit_of_measurement"] == ("km" if unit_system == "metric" else "mi")


@patch("backend.mqtt.mqtt_client.Client")
def test_mqtt_service_forecast_only_computed_when_enabled(MockMqttClient):
    from backend.config import config_manager

    mqtt_config = {**_service_mqtt_config(), "enabled_sensors": {"odometer": True}}
    with patch.dict(config_manager.settings, {"mqtt": mqtt_config}), patch(
        "backend.mqtt.MileageService.forecast_for_vin"
    ) as forecast_mock:
        MqttHandler().publish({"vin": "SVCVIN", "dashboard": {"odometer": 100}})
    forecast_mock.assert_not_called()


# --- Home Assistant extras and Domoticz compatibility ------------------------------------------

BASELINE_PATH = __import__("pathlib").Path(__file__).parent / "data" / "mqtt_discovery_baseline.json"
BASELINE_SENSORS = (
    "odometer", "fuel_level", "fuel_consumption", "lock_status", "total_range", "battery_level", "ev_range",
    "score", "location_lat_long", "location", "highway_distance", "total_ev_distance", "service_distance",
    "service_due_date",
)
HA_VIN = "GOLDVIN"


def _discovery(mqtt_overrides=None, sensors=BASELINE_SENSORS, unit_system="metric"):
    from backend.config import config_manager

    config = {
        "enabled": True,
        "broker": "x",
        "base_topic": "mytoyota/{vin}",
        "discovery_prefix": "homeassistant",
        "enabled_sensors": {key: True for key in sensors},
        **(mqtt_overrides or {}),
    }
    client = MagicMock()
    with patch.dict(config_manager.settings, {"mqtt": config, "unit_system": unit_system}):
        MqttHandler()._publish_autodiscovery_configs(client, {"vin": HA_VIN, "alias": "Car", "model_name": "Yaris"})
    return {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}


@pytest.mark.parametrize("unit_system", ["metric", "imperial_us"])
@pytest.mark.parametrize("ha_extras", [None, False])
def test_discovery_without_ha_extras_is_unchanged_for_domoticz(unit_system, ha_extras):
    """Existing entities must keep exactly the discovery configs Domoticz installs were created from."""
    overrides = {} if ha_extras is None else {"ha_extras": ha_extras}
    baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))[unit_system]
    assert _discovery(overrides, unit_system=unit_system) == baseline


def test_ha_extras_add_classes_and_availability():
    configs = _discovery({"ha_extras": True})

    odometer = configs[f"homeassistant/sensor/{HA_VIN}_odometer/config"]
    assert odometer["device_class"] == "distance" and odometer["state_class"] == "total_increasing"
    assert odometer["availability_topic"] == "mytoyota/status"
    battery = configs[f"homeassistant/sensor/{HA_VIN}_battery_level/config"]
    assert battery["device_class"] == "battery" and battery["state_class"] == "measurement"
    fuel = configs[f"homeassistant/sensor/{HA_VIN}_fuel_consumption/config"]
    assert fuel["state_class"] == "measurement" and "device_class" not in fuel
    lock = configs[f"homeassistant/sensor/{HA_VIN}_lock_status/config"]
    assert "state_class" not in lock and lock["availability_topic"] == "mytoyota/status"
    assert configs[f"homeassistant/sensor/{HA_VIN}_service_due_date/config"]["device_class"] == "date"


def test_home_assistant_entity_discovery_configs():
    configs = _discovery(sensors=("location_tracker", "trip_event", "poll_button"))

    tracker = configs[f"homeassistant/device_tracker/{HA_VIN}_location_tracker/config"]
    assert "state_topic" not in tracker
    assert tracker["source_type"] == "gps"
    assert tracker["json_attributes_topic"] == f"mytoyota/{HA_VIN}/location_tracker"

    event = configs[f"homeassistant/event/{HA_VIN}_trip_event/config"]
    assert event["state_topic"] == f"mytoyota/{HA_VIN}/trip_event"
    assert event["event_types"] == ["new_trip"]

    button = configs[f"homeassistant/button/{HA_VIN}_poll_button/config"]
    assert button["command_topic"] == "mytoyota/command"
    assert json.loads(button["payload_press"]) == {"command": "force_poll"}
    assert "state_topic" not in button


def test_poll_button_payload_triggers_force_poll():
    from backend.mqtt import SENSOR_DEFINITIONS

    handler = MqttHandler(loop=MagicMock())
    msg = MagicMock()
    msg.topic = "mytoyota/command"
    msg.payload = json.dumps(SENSOR_DEFINITIONS["poll_button"]["payload_press"]).encode()
    with patch("backend.config.config_manager.settings", {"mqtt": {"base_topic": "mytoyota/{vin}"}}), patch(
        "backend.mqtt.asyncio.run_coroutine_threadsafe"
    ) as run_threadsafe, patch.object(handler, "_run_poll_and_publish", MagicMock()):
        handler._on_message(None, None, msg)
    run_threadsafe.assert_called_once()


@patch("backend.mqtt.mqtt_client.Client")
def test_tracker_publishes_position_and_buttons_publish_nothing(MockMqttClient):
    from backend.config import config_manager

    client = MockMqttClient.return_value
    config = {
        "enabled": True,
        "broker": "localhost",
        "base_topic": "mytoyota/{vin}",
        "enabled_sensors": {"location_tracker": True, "poll_button": True},
    }
    with patch.dict(config_manager.settings, {"mqtt": config}):
        MqttHandler().publish({"vin": "TRKVIN", "dashboard": {"latitude": 52.1, "longitude": 5.2}})

    published = {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}
    assert published["mytoyota/TRKVIN/location_tracker"]["attributes"] == {
        "latitude": 52.1, "longitude": 5.2, "gps_accuracy": 0,
    }
    assert "mytoyota/TRKVIN/poll_button" not in published


@pytest.mark.parametrize("ha_extras", [True, False])
@patch("backend.mqtt.mqtt_client.Client")
def test_publish_reports_online_only_with_ha_extras(MockMqttClient, ha_extras):
    from backend.config import config_manager

    client = MockMqttClient.return_value
    config = {"enabled": True, "broker": "localhost", "base_topic": "mytoyota/{vin}", "ha_extras": ha_extras,
              "enabled_sensors": {"odometer": True}}
    with patch.dict(config_manager.settings, {"mqtt": config}):
        MqttHandler().publish({"vin": "AVLVIN", "dashboard": {"odometer": 1}})

    status_calls = [c for c in client.publish.call_args_list if c.args[0] == "mytoyota/status"]
    if ha_extras:
        assert status_calls[0].args[1] == "online" and status_calls[0].kwargs["retain"] is True
    else:
        assert status_calls == []


@pytest.mark.parametrize("ha_extras", [True, False])
@patch("backend.mqtt.mqtt_client.Client")
def test_listener_last_will_and_status_follow_ha_extras(MockMqttClient, ha_extras):
    from backend.config import config_manager

    listener = MockMqttClient.return_value
    config = {"enabled": True, "broker": "localhost", "base_topic": "mytoyota/{vin}", "ha_extras": ha_extras}
    with patch.dict(config_manager.settings, {"mqtt": config}):
        handler = MqttHandler()
        handler.start_listener()
        handler._on_connect(listener, None, None, 0)
        handler.stop_listener()

    status_publishes = [c.args[1] for c in listener.publish.call_args_list if c.args[0] == "mytoyota/status"]
    if ha_extras:
        listener.will_set.assert_called_once_with("mytoyota/status", "offline", retain=True)
        assert status_publishes == ["online", "offline"]
    else:
        listener.will_set.assert_not_called()
        assert status_publishes == []
    listener.disconnect.assert_called_once()


# --- Climate sensors and gated remote commands ---------------------------------------------------

CLIMATE_VEHICLE = {
    "vin": "CLIMVIN",
    "alias": "bZ4X",
    "climate": {
        "status": "running",
        "is_on": True,
        "using_preset": False,
        "duration_minutes": 15,
        "current_temp_c": 20.0,
        "target_temp_c": 22.5,
        "heating": {"front_defroster": True, "rear_defogger": False, "steering_heater": None},
        "seat_heaters": {"driver_seat": "high", "passenger_seat": None},
    },
}
CLIMATE_SENSORS = ("climate_status", "cabin_temperature", "climate_target_temperature")


@pytest.mark.parametrize("unit_system, unit, cabin, target", [("metric", "°C", 20.0, 22.5), ("imperial_us", "°F", 68.0, 72.5)])
@patch("backend.mqtt.mqtt_client.Client")
def test_climate_sensors_publish_converted_temperatures(MockMqttClient, unit_system, unit, cabin, target):
    from backend.config import config_manager

    client = MockMqttClient.return_value
    config = {"enabled": True, "broker": "localhost", "base_topic": "mytoyota/{vin}",
              "enabled_sensors": {key: True for key in CLIMATE_SENSORS}}
    with patch.dict(config_manager.settings, {"mqtt": config, "unit_system": unit_system}):
        MqttHandler().publish(CLIMATE_VEHICLE, autodiscovery=True)

    published = {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}
    assert published["mytoyota/CLIMVIN/cabin_temperature"] == {"value": cabin}
    assert published["mytoyota/CLIMVIN/climate_target_temperature"] == {"value": target}
    status = published["mytoyota/CLIMVIN/climate_status"]
    assert status["value"] == "running"
    assert status["attributes"] == {
        "is_on": True,
        "using_preset": False,
        "duration_minutes": 15,
        "front_defroster": True,
        "rear_defogger": False,
        "steering_heater": None,
        "seat_heaters": {"driver_seat": "high", "passenger_seat": None},
    }
    cabin_config = published["homeassistant/sensor/CLIMVIN_cabin_temperature/config"]
    assert cabin_config["unit_of_measurement"] == unit
    assert "device_class" not in cabin_config
    assert "unit_of_measurement" not in published["homeassistant/sensor/CLIMVIN_climate_status/config"]


def test_temperature_unit_string_and_ha_extras_classes():
    assert MqttHandler._resolve_unit_string("temperature", "metric") == "°C"
    assert MqttHandler._resolve_unit_string("temperature", "imperial_uk") == "°C"
    assert MqttHandler._resolve_unit_string("temperature", "imperial_us") == "°F"

    configs = _discovery({"ha_extras": True}, sensors=CLIMATE_SENSORS)
    target = configs[f"homeassistant/sensor/{HA_VIN}_climate_target_temperature/config"]
    assert target["device_class"] == "temperature" and target["state_class"] == "measurement"


@patch("backend.mqtt.mqtt_client.Client")
def test_climate_sensors_skip_missing_values(MockMqttClient):
    from backend.config import config_manager

    client = MockMqttClient.return_value
    config = {"enabled": True, "broker": "localhost", "base_topic": "mytoyota/{vin}",
              "enabled_sensors": {key: True for key in CLIMATE_SENSORS}}
    with patch.dict(config_manager.settings, {"mqtt": config}):
        MqttHandler().publish({"vin": "OLDVIN", "dashboard": {}})
    assert client.publish.call_args_list == []


# --- Notification sensor -------------------------------------------------------------------------


def _publish_notifications(notifications):
    from backend.config import config_manager

    client = MagicMock()
    config = {"enabled": True, "broker": "localhost", "base_topic": "mytoyota/{vin}",
              "enabled_sensors": {"last_notification": True}}
    handler = MqttHandler()
    with patch.dict(config_manager.settings, {"mqtt": config, "timezone": "Europe/Berlin"}), patch.object(
        handler, "_get_publisher_client", return_value=client
    ):
        handler.publish({"vin": "NOTEVIN", "notifications": notifications}, autodiscovery=True)
    return {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}


def test_last_notification_publishes_newest_message_with_attributes():
    published = _publish_notifications([
        {"message": "Undated", "date": None},
        {"message": "Old", "date": "2026-01-01T10:00:00Z", "category": "RemoteCommand", "type": "Alert"},
        {"message": "Door not locked", "date": "2026-01-02T10:00:00Z", "category": "VehicleStatusAlert",
         "type": "Alert", "read": None},
        {"message": None, "date": "2026-01-03T10:00:00Z"},
    ])

    assert published["mytoyota/NOTEVIN/last_notification"] == {
        "value": "Door not locked",
        "attributes": {"message": "Door not locked", "date": "2026-01-02T11:00:00+01:00",
                       "category": "VehicleStatusAlert", "type": "Alert"},
    }
    config = published["homeassistant/sensor/NOTEVIN_last_notification/config"]
    assert config["json_attributes_topic"] == "mytoyota/NOTEVIN/last_notification"
    assert "unit_of_measurement" not in config


def test_last_notification_accepts_pytoyoda_notifications():
    """Guards the field names that VehicleParser stores from pytoyoda's model."""
    from pytoyoda.models.endpoints.notifications import NotificationModel
    from pytoyoda.models.nofication import Notification

    raw = NotificationModel(message="Door not locked", notificationDate="2026-01-02T10:00:00Z", category="Alerts")
    message = _publish_notifications([Notification(raw).model_dump(mode="json")])["mytoyota/NOTEVIN/last_notification"]
    assert message["value"] == "Door not locked"
    assert message["attributes"]["date"] == "2026-01-02T11:00:00+01:00"
    assert message["attributes"]["category"] == "Alerts"


def test_last_notification_shortens_state_to_home_assistant_limit():
    message = _publish_notifications([{"message": "x" * 300}])["mytoyota/NOTEVIN/last_notification"]
    assert len(message["value"]) == 255
    assert message["attributes"]["message"] == "x" * 300
    assert message["attributes"]["date"] is None


@pytest.mark.parametrize("notifications", [[], None, [{"message": " "}]])
def test_last_notification_not_published_without_messages(notifications):
    assert "mytoyota/NOTEVIN/last_notification" not in _publish_notifications(notifications)


def _remote_command_message(payload: dict):
    msg = MagicMock()
    msg.topic = "mytoyota/command"
    msg.payload = json.dumps(payload).encode()
    return msg


def _send_remote_command(payload: dict, remote_control: dict, loop=None):
    handler = MqttHandler(loop=MagicMock() if loop is None else loop)
    settings = {"mqtt": {"base_topic": "mytoyota/{vin}"}, "remote_control": remote_control}
    with patch("backend.config.config_manager.settings", settings), patch(
        "backend.mqtt.asyncio.run_coroutine_threadsafe"
    ) as run_threadsafe, patch.object(handler, "_run_remote_command", MagicMock()) as run_remote:
        handler._on_message(None, None, _remote_command_message(payload))
    return run_threadsafe, run_remote


@pytest.mark.parametrize(
    "remote_control",
    [
        {"enabled": True, "allow_mqtt_commands": False},
        {"enabled": False, "allow_mqtt_commands": True},
        {},
    ],
)
def test_mqtt_remote_commands_refused_unless_explicitly_allowed(remote_control, caplog):
    run_threadsafe, run_remote = _send_remote_command({"command": "door_unlock", "vin": "V1"}, remote_control)

    run_threadsafe.assert_not_called()
    run_remote.assert_not_called()
    assert "Refused MQTT remote command 'door_unlock'" in caplog.text


ALLOWED = {"enabled": True, "allow_mqtt_commands": True}


@pytest.mark.parametrize(
    "command, name",
    [("door_lock", "door_lock"), ("door_unlock", "door_unlock"), ("trunk_lock", "trunk_lock"),
     ("trunk_unlock", "trunk_unlock"), ("climate_stop", "climate_stop")],
)
def test_mqtt_remote_commands_dispatched_when_allowed(command, name):
    run_threadsafe, run_remote = _send_remote_command({"command": command, "vin": "V1"}, ALLOWED)

    run_threadsafe.assert_called_once()
    vin, built = run_remote.call_args.args
    assert vin == "V1" and built.name == name


def test_mqtt_climate_start_options_are_validated_and_bundled():
    payload = {"command": "climate_start", "vin": "V1", "temperature_c": 21, "duration": 10,
               "steering_heater": True, "seat_heaters": {"driver_seat": "low"}, "save_settings": True}
    _, run_remote = _send_remote_command(payload, ALLOWED)

    built = run_remote.call_args.args[1]
    assert built.settings == {
        "temperature_c": 21.0,
        "duration": 10,
        "heating": {"steering_heater": True},
        "seat_heaters": {"driver_seat": "low"},
        "save_settings": True,
    }


@pytest.mark.parametrize(
    "payload, error",
    [
        ({"command": "climate_start", "vin": "V1", "temperature_c": 40}, "Invalid MQTT remote command payload"),
        ({"command": "door_lock"}, "missing the 'vin' field"),
    ],
)
def test_mqtt_invalid_remote_commands_are_logged(payload, error, caplog):
    run_threadsafe, _ = _send_remote_command(payload, ALLOWED)
    run_threadsafe.assert_not_called()
    assert error in caplog.text


def test_mqtt_remote_command_without_event_loop(caplog):
    handler = MqttHandler()
    settings = {"mqtt": {"base_topic": "mytoyota/{vin}"}, "remote_control": ALLOWED}
    with patch("backend.config.config_manager.settings", settings):
        handler._on_message(None, None, _remote_command_message({"command": "door_lock", "vin": "V1"}))
    assert "event loop not available" in caplog.text


@pytest.mark.asyncio
async def test_run_remote_command_executes_and_logs_failures(caplog):
    from backend.command_service import CommandPreconditionError, LockRemoteCommand

    handler = MqttHandler()
    command = LockRemoteCommand("lock")
    with patch("backend.mqtt.command_service.execute", AsyncMock(return_value={"message": "ok!"})) as execute:
        await handler._run_remote_command("V1", command)
    execute.assert_awaited_once_with("V1", command, mqtt_handler=handler)
    assert "ok!" in caplog.text

    with patch("backend.mqtt.command_service.execute", AsyncMock(side_effect=CommandPreconditionError("door open"))):
        await handler._run_remote_command("V1", command)
    with patch("backend.mqtt.command_service.execute", AsyncMock(side_effect=RuntimeError("boom"))):
        await handler._run_remote_command("V1", command)
    assert "door open" in caplog.text and "boom" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("sent, expected", [({"ha_extras": True}, True), ({"ha_extras": False}, False), ({}, False)])
async def test_mqtt_test_message_follows_the_ha_extras_switch(client, monkeypatch, sent, expected):
    """The test also publishes the discovery configs, so it must not remove the extras again."""
    from backend.main import app
    from backend.routers.system import vehicle_cache

    handler = MagicMock()
    monkeypatch.setattr(app.state, "mqtt_handler", handler, raising=False)
    monkeypatch.setattr(vehicle_cache, "get_vehicles", AsyncMock(return_value=[{"vin": "VIN1"}]))
    body = {
        "enabled": True, "host": "localhost", "port": 1883, "base_topic": "mytoyota/{vin}",
        "discovery_prefix": "homeassistant", "enabled_sensors": {}, **sent,
    }

    response = await client.post("/api/mqtt/test", json=body)

    assert response.status_code == 200
    assert handler.publish.call_args.kwargs["override_config"]["ha_extras"] is expected
