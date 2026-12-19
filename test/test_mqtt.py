import json
from unittest.mock import MagicMock, patch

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
