import asyncio
import json
import logging
import os
import uuid
from typing import Any, Callable, Dict, List, Optional

from paho.mqtt import client as mqtt_client

from .config import config_manager
from .mileage import MileageService
from .units import UnitConverter

_LOGGER = logging.getLogger(__name__)


def _extract_odometer(vehicle_data: dict, unit_system: str) -> Any:
    raw = vehicle_data.get("dashboard", {}).get("odometer")
    return UnitConverter.convert_distance(raw, unit_system, round_digits=0) if raw is not None else None


def _extract_lock_status(vehicle_data: dict, _unit_system: str) -> str:
    doors = vehicle_data.get("status", {}).get("doors", {})
    all_locked = all(door.get("locked") for door in doors.values()) if doors else False
    return "Locked" if all_locked else "Open"


def _extract_fuel_level(vehicle_data: dict, _unit_system: str) -> Any:
    return vehicle_data.get("dashboard", {}).get("fuel_level")


def _extract_fuel_consumption(vehicle_data: dict, unit_system: str) -> Any:
    raw = vehicle_data.get("statistics", {}).get("overall", {}).get("fuel_consumption_l_100km")
    return UnitConverter.convert_consumption(raw, unit_system) if raw is not None else None


def _extract_total_range(vehicle_data: dict, unit_system: str) -> Any:
    raw = vehicle_data.get("dashboard", {}).get("total_range")
    return UnitConverter.convert_distance(raw, unit_system, round_digits=0) if raw is not None else None


def _extract_battery_level(vehicle_data: dict, _unit_system: str) -> Any:
    return vehicle_data.get("dashboard", {}).get("battery_level")


def _extract_ev_range(vehicle_data: dict, unit_system: str) -> Any:
    raw = vehicle_data.get("dashboard", {}).get("battery_range")
    return UnitConverter.convert_distance(raw, unit_system, round_digits=0) if raw is not None else None


def _extract_score(vehicle_data: dict, _unit_system: str) -> Any:
    return vehicle_data.get("statistics", {}).get("overall", {}).get("score_global")


def _extract_lat_long(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    dashboard = vehicle_data.get("dashboard", {})
    lat, lon = dashboard.get("latitude"), dashboard.get("longitude")
    return f"{lat}, {lon}" if (lat is not None and lon is not None) else None


def _extract_address(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    address = vehicle_data.get("dashboard", {}).get("address")
    return address if (address and address != "Unavailable") else None


def _extract_highway_distance(vehicle_data: dict, unit_system: str) -> Any:
    raw = vehicle_data.get("statistics", {}).get("overall", {}).get("total_highway_distance_km")
    return UnitConverter.convert_distance(raw, unit_system, round_digits=0) if raw is not None else None


def _extract_total_ev_distance(vehicle_data: dict, unit_system: str) -> Any:
    raw = vehicle_data.get("statistics", {}).get("overall", {}).get("total_ev_distance_km")
    return UnitConverter.convert_distance(raw, unit_system, round_digits=0) if raw is not None else None


def _service_forecast(vehicle_data: dict) -> dict:
    return vehicle_data.get("service_forecast") or {}


def _extract_service_distance(vehicle_data: dict, unit_system: str) -> Any:
    raw = _service_forecast(vehicle_data).get("remaining_km")
    return UnitConverter.convert_distance(raw, unit_system, round_digits=0) if raw is not None else None


def _extract_service_due_date(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    return _service_forecast(vehicle_data).get("due_date")


def _service_attributes(vehicle_data: dict, unit_system: str) -> Dict[str, Any]:
    """Shared Home Assistant attributes of both service sensors (distances in the display unit)."""
    forecast = _service_forecast(vehicle_data)

    def distance(key: str) -> Any:
        raw = forecast.get(key)
        return UnitConverter.convert_distance(raw, unit_system, round_digits=0) if raw is not None else None

    return {
        "status": forecast.get("status"),
        "next_service_odometer": distance("next_due_km"),
        "remaining_distance": distance("remaining_km"),
        "due_date": forecast.get("due_date"),
        "due_reason": forecast.get("due_reason"),
        "days_until_due": forecast.get("days_until_due"),
        "projected_date": forecast.get("projected_date"),
        "projected_earliest": forecast.get("projected_earliest"),
        "projected_latest": forecast.get("projected_latest"),
        "projection_method": forecast.get("projection_method"),
        "time_due_date": forecast.get("time_due_date"),
        "last_service_odometer": distance("anchor_km"),
        "last_service_date": forecast.get("anchor_date"),
        "last_service_source": forecast.get("anchor_source"),
    }


# C-struct-like consolidated registry of MQTT sensor metadata and value extractors.
# needs_service_forecast: the forecast is computed from the database before publishing;
# attributes: extra Home Assistant attributes published next to the value.
SENSOR_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "odometer": {
        "component": "sensor",
        "name": "Odometer",
        "unit_type": "distance",
        "icon": "mdi:counter",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_odometer,
    },
    "fuel_level": {
        "component": "sensor",
        "name": "Fuel Level",
        "unit_type": "percent",
        "icon": "mdi:gas-station",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_fuel_level,
    },
    "fuel_consumption": {
        "component": "sensor",
        "name": "Fuel Consumption",
        "unit_type": "consumption",
        "icon": "mdi:fuel",
        "value_template": "{{ value_json.value | float(2) }}",
        "extractor": _extract_fuel_consumption,
    },
    "lock_status": {
        "component": "sensor",
        "name": "Lock Status",
        "unit_type": None,
        "icon": "mdi:lock",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_lock_status,
    },
    "total_range": {
        "component": "sensor",
        "name": "Total Range",
        "unit_type": "distance",
        "icon": "mdi:map-marker-distance",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_total_range,
    },
    "battery_level": {
        "component": "sensor",
        "name": "EV Battery",
        "unit_type": "percent",
        "icon": "mdi:battery",
        "device_class": "battery",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_battery_level,
    },
    "ev_range": {
        "component": "sensor",
        "name": "EV Range",
        "unit_type": "distance",
        "icon": "mdi:map-marker-distance",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_ev_range,
    },
    "score": {
        "component": "sensor",
        "name": "Global Score",
        "unit_type": "percent",
        "icon": "mdi:star-circle-outline",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_score,
    },
    "location_lat_long": {
        "component": "sensor",
        "name": "Location Lat/Long",
        "unit_type": None,
        "icon": "mdi:map-marker",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_lat_long,
    },
    "location": {
        "component": "sensor",
        "name": "Location Address",
        "unit_type": None,
        "icon": "mdi:map-marker",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_address,
    },
    "highway_distance": {
        "component": "sensor",
        "name": "Total Highway Distance",
        "unit_type": "distance",
        "icon": "mdi:road-variant",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_highway_distance,
    },
    "total_ev_distance": {
        "component": "sensor",
        "name": "Total EV Distance",
        "unit_type": "distance",
        "icon": "mdi:leaf",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_total_ev_distance,
    },
    "service_distance": {
        "component": "sensor",
        "name": "Distance to Service",
        "unit_type": "distance",
        "icon": "mdi:wrench-clock",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_service_distance,
        "attributes": _service_attributes,
        "needs_service_forecast": True,
    },
    "service_due_date": {
        "component": "sensor",
        "name": "Service Due Date",
        "unit_type": None,
        "icon": "mdi:calendar-clock",
        "device_class": "date",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_service_due_date,
        "attributes": _service_attributes,
        "needs_service_forecast": True,
    },
}


class MqttHandler:
    """Manages MQTT publishing, Home Assistant autodiscovery, and command subscriptions."""

    def __init__(self, loop: Optional[asyncio.AbstractEventLoop] = None):
        self.listener_client: Optional[mqtt_client.Client] = None
        self.loop = loop
        _LOGGER.info("MqttHandler initialized.")

    @staticmethod
    def _resolve_command_topic(mqtt_config: dict) -> str:
        base_prefix = mqtt_config.get("base_topic", "vehicle").split("/{")[0]
        return mqtt_config.get("command_topic", f"{base_prefix}/command")

    @staticmethod
    def _resolve_unit_string(unit_type: Optional[str], unit_system: str) -> Optional[str]:
        if unit_type == "distance":
            return "mi" if unit_system.startswith("imperial") else "km"
        if unit_type == "consumption":
            return "MPG" if unit_system.startswith("imperial") else "L/100km"
        if unit_type == "percent":
            return "%"
        return None

    def _on_message(self, client, userdata, msg) -> None:
        """Callback for handling incoming MQTT command messages."""
        _LOGGER.info(f"MQTT message received on topic: '{msg.topic}'")
        current_mqtt_config = config_manager.settings.get("mqtt", {})
        command_topic = self._resolve_command_topic(current_mqtt_config)

        if msg.topic != command_topic:
            return

        try:
            decoded_payload = msg.payload.decode()
            _LOGGER.info(f"Processing command with payload: {decoded_payload}")
            payload = json.loads(decoded_payload)

            command = payload.get("command")
            if command == "force_poll":
                if self.loop:
                    _LOGGER.info("Scheduling a force poll due to MQTT command.")
                    asyncio.run_coroutine_threadsafe(self._run_poll_and_publish(), self.loop)
                else:
                    _LOGGER.error("Cannot trigger force_poll via MQTT: event loop not available.")
                return

            setting = payload.get("setting")
            value = payload.get("value")

            if not setting:
                _LOGGER.error(
                    "Invalid MQTT command payload. Must contain either 'command' or 'setting'."
                )
                return

            if not isinstance(value, dict):
                _LOGGER.error(
                    f"Invalid MQTT command payload for setting '{setting}'. 'value' must be an object."
                )
                return

            if setting == "polling":
                if value.get("mode") in ("interval", "fixed_time"):
                    config_manager.update_and_reload(["web_server", "polling"], value)
                else:
                    _LOGGER.error(f"Invalid 'mode' for polling setting in MQTT command: {value.get('mode')}")
            else:
                _LOGGER.warning(f"Received command for unsupported setting: {setting}")

        except json.JSONDecodeError as e:
            _LOGGER.error(f"Failed to decode MQTT command payload as JSON: {e}")
        except Exception as e:
            _LOGGER.error(f"Error processing MQTT command: {e}", exc_info=True)

    async def _run_poll_and_publish(self) -> None:
        from . import fetcher

        _LOGGER.info("Manual poll triggered via MQTT command.")
        try:
            all_vehicles_data = await fetcher.run_fetch_cycle()
            if all_vehicles_data:
                _LOGGER.info(f"Publishing data for {len(all_vehicles_data)} vehicles to MQTT after poll...")
                for vehicle_data in all_vehicles_data:
                    await asyncio.to_thread(self.publish, vehicle_data, autodiscovery=True)
        except Exception as e:
            _LOGGER.error(f"Error during MQTT-triggered poll: {e}", exc_info=True)

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        """Callback for MQTT connection (CallbackAPIVersion.VERSION2)."""
        if reason_code == 0:
            _LOGGER.info("MQTT command listener connected successfully.")
            current_mqtt_config = config_manager.settings.get("mqtt", {})
            command_topic = self._resolve_command_topic(current_mqtt_config)
            client.subscribe(command_topic)
            _LOGGER.info(f"Subscribed to MQTT command topic: {command_topic}")
        else:
            _LOGGER.error(f"Failed to connect MQTT command listener, reason code: {reason_code}")

    def start_listener(self) -> None:
        """Sets up and starts the persistent MQTT client for listening to commands."""
        current_mqtt_config = config_manager.settings.get("mqtt", {})
        if not current_mqtt_config.get("enabled"):
            return
        try:
            _LOGGER.info("Setting up persistent MQTT client for commands...")
            client_id = f"vehicle-dashboard-listener-{os.getpid()}-{uuid.uuid4().hex[:8]}"
            self.listener_client = mqtt_client.Client(
                mqtt_client.CallbackAPIVersion.VERSION2, client_id=client_id
            )

            username = current_mqtt_config.get("username")
            password = current_mqtt_config.get("password")
            if username:
                self.listener_client.username_pw_set(username, password if password else None)

            self.listener_client.on_connect = self._on_connect
            self.listener_client.on_message = self._on_message

            broker = current_mqtt_config.get("broker") or current_mqtt_config.get("host")
            if not broker:
                _LOGGER.error("MQTT is enabled, but no broker/host is configured.")
                return

            port = int(current_mqtt_config.get("port", 1883))
            self.listener_client.connect_async(broker, port, 60)
            self.listener_client.loop_start()
        except Exception as e:
            _LOGGER.error(f"Failed to setup persistent MQTT client: {e}", exc_info=True)
            self.listener_client = None

    def stop_listener(self) -> None:
        """Stops the MQTT command listener gracefully."""
        if self.listener_client:
            _LOGGER.info("Stopping MQTT command listener.")
            self.listener_client.disconnect()
            self.listener_client.loop_stop()
            self.listener_client = None

    def _get_publisher_client(self, override_config: Optional[dict] = None) -> Optional[mqtt_client.Client]:
        """Creates a temporary connected MQTT client for publishing telemetry."""
        current_mqtt_config = (
            override_config if override_config is not None else config_manager.settings.get("mqtt", {})
        )

        if not current_mqtt_config.get("enabled") and override_config is None:
            _LOGGER.info("MQTT is not enabled in settings. Skipping publish.")
            return None

        broker = current_mqtt_config.get("broker") or current_mqtt_config.get("host")
        if not broker:
            if override_config is not None:
                raise ValueError("Broker host is required.")
            _LOGGER.warning("MQTT is enabled, but no broker/host is configured.")
            return None

        try:
            port = int(current_mqtt_config.get("port", 1883))
            client_id = f"vehicle-app-publisher-{os.getpid()}-{uuid.uuid4().hex[:8]}"
            client = mqtt_client.Client(
                mqtt_client.CallbackAPIVersion.VERSION2, client_id=client_id
            )

            username = current_mqtt_config.get("username")
            password = current_mqtt_config.get("password")
            if username:
                client.username_pw_set(username, password if password else None)

            client.connect(broker, port)
            client.loop_start()
            return client
        except Exception as e:
            if override_config is not None:
                raise
            _LOGGER.error(f"Failed to connect to MQTT broker for publishing: {e}")
            return None

    def _publish_autodiscovery_configs(
        self,
        client: mqtt_client.Client,
        vehicle_data: dict,
        override_config: Optional[dict] = None,
    ) -> List[mqtt_client.MQTTMessageInfo]:
        vin = vehicle_data.get("vin")
        if not vin:
            return []

        _LOGGER.info(f"Publishing MQTT auto-discovery configs for VIN {vin}...")
        current_mqtt_config = (
            override_config if override_config is not None else config_manager.settings.get("mqtt", {})
        )
        discovery_prefix = current_mqtt_config.get("discovery_prefix", "homeassistant")
        base_topic = current_mqtt_config.get("base_topic", "vehicle/{vin}").format(vin=vin)
        enabled_sensors = current_mqtt_config.get("enabled_sensors", {})
        unit_system = config_manager.settings.get("unit_system", "metric")

        alias = vehicle_data.get("alias")
        device_name = alias if alias and alias != "N/A" else vin
        device_info = {
            "identifiers": [vin],
            "name": device_name,
            "model": vehicle_data.get("model_name", "Unknown"),
            "manufacturer": "Toyota",
        }

        handles: List[mqtt_client.MQTTMessageInfo] = []
        for sensor_key, sensor_meta in SENSOR_DEFINITIONS.items():
            if not enabled_sensors.get(sensor_key, False):
                continue

            component = sensor_meta["component"]
            unique_id = f"{vin}_{sensor_key}"
            config_topic = f"{discovery_prefix}/{component}/{unique_id}/config"
            unit_str = self._resolve_unit_string(sensor_meta.get("unit_type"), unit_system)

            payload: Dict[str, Any] = {
                "name": f"{device_info['name']} {sensor_meta['name']}",
                "unique_id": unique_id,
                "state_topic": f"{base_topic}/{sensor_key}",
                "device": device_info,
                "icon": sensor_meta["icon"],
                "value_template": sensor_meta["value_template"],
            }
            if unit_str:
                payload["unit_of_measurement"] = unit_str
            if "device_class" in sensor_meta:
                payload["device_class"] = sensor_meta["device_class"]
            if "attributes" in sensor_meta:
                payload["json_attributes_topic"] = payload["state_topic"]
                payload["json_attributes_template"] = "{{ value_json.attributes | tojson }}"

            handles.append(client.publish(config_topic, json.dumps(payload), retain=True))
        return handles

    def _publish_vehicle_data(
        self,
        client: mqtt_client.Client,
        vehicle_data: dict,
        override_config: Optional[dict] = None,
    ) -> List[mqtt_client.MQTTMessageInfo]:
        vin = vehicle_data.get("vin")
        if not vin:
            _LOGGER.warning("Cannot publish MQTT data, VIN not found in vehicle data.")
            return []

        handles: List[mqtt_client.MQTTMessageInfo] = []
        try:
            current_mqtt_config = (
                override_config if override_config is not None else config_manager.settings.get("mqtt", {})
            )
            base_topic = current_mqtt_config.get("base_topic", "vehicle/{vin}").format(vin=vin)
            enabled_sensors = current_mqtt_config.get("enabled_sensors", {})
            unit_system = config_manager.settings.get("unit_system", "metric")
            vehicle_data = self._with_service_forecast(vehicle_data, enabled_sensors)

            for sensor_key, sensor_meta in SENSOR_DEFINITIONS.items():
                if not enabled_sensors.get(sensor_key, False):
                    continue

                extractor: Callable[[dict, str], Any] = sensor_meta["extractor"]
                value = extractor(vehicle_data, unit_system)
                if value is not None:
                    message: Dict[str, Any] = {"value": value}
                    if "attributes" in sensor_meta:
                        message["attributes"] = sensor_meta["attributes"](vehicle_data, unit_system)
                    handles.append(
                        client.publish(
                            f"{base_topic}/{sensor_key}",
                            json.dumps(message),
                            retain=True,
                        )
                    )
                else:
                    _LOGGER.debug(
                        f"Skipping MQTT publish for '{sensor_key}' because its value is missing."
                    )

            _LOGGER.info(f"Finished publishing data for VIN {vin}")
        except Exception as e:
            _LOGGER.error(f"Error publishing vehicle data to MQTT for VIN {vin}: {e}", exc_info=True)
        return handles

    @staticmethod
    def _with_service_forecast(vehicle_data: dict, enabled_sensors: dict) -> dict:
        """Adds the service forecast (from the database) when an enabled sensor needs it."""
        needed = any(
            meta.get("needs_service_forecast") and enabled_sensors.get(key, False)
            for key, meta in SENSOR_DEFINITIONS.items()
        )
        if not needed or vehicle_data.get("service_forecast") is not None:
            return vehicle_data
        forecast = MileageService(config_mgr=config_manager).forecast_for_vin(vehicle_data.get("vin"))
        return {**vehicle_data, "service_forecast": forecast} if forecast else vehicle_data

    @staticmethod
    def _wait_for_handles(handles: List[mqtt_client.MQTTMessageInfo], timeout: float = 5.0) -> None:
        """Blocks until every queued message is handed to the broker (or times out)."""
        for info in handles:
            if info is None:
                continue
            try:
                info.wait_for_publish(timeout=timeout)
                if not info.is_published():
                    _LOGGER.warning(f"MQTT message mid={info.mid} not confirmed within {timeout}s.")
            except (ValueError, RuntimeError) as e:
                _LOGGER.error(f"MQTT message mid={getattr(info, 'mid', '?')} failed to publish: {e}")

    def publish(
        self,
        vehicle_data: dict,
        autodiscovery: bool = False,
        override_config: Optional[dict] = None,
    ) -> None:
        """Connects to the MQTT broker, publishes telemetry (and optional autodiscovery), and disconnects."""
        client = self._get_publisher_client(override_config)
        if not client:
            if override_config is not None:
                raise RuntimeError("Failed to create MQTT client. Check host and port.")
            return

        try:
            handles: List[mqtt_client.MQTTMessageInfo] = []
            if autodiscovery:
                handles.extend(self._publish_autodiscovery_configs(client, vehicle_data, override_config))
            handles.extend(self._publish_vehicle_data(client, vehicle_data, override_config))
            self._wait_for_handles(handles)
        finally:
            client.disconnect()
            client.loop_stop()
            _LOGGER.debug("Disconnected from MQTT broker after publishing.")
