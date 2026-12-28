import asyncio
import json
import logging
import os
import uuid
from typing import Any, Callable, Dict, List, Optional

from paho.mqtt import client as mqtt_client

from .command_models import MQTT_REMOTE_COMMANDS, build_mqtt_command
from .auth import auth_manager
from .command_service import RemoteCommandError, command_service
from .config import config_manager
from .mileage import MileageService
from .mqtt_insights import InsightBuilder, InsightFormatter, NewTripTracker
from .mqtt_sensors import SENSOR_DEFINITIONS

_LOGGER = logging.getLogger(__name__)


ATTRIBUTES_TEMPLATE = "{{ value_json.attributes | tojson }}"
STATUS_ONLINE = "online"
STATUS_OFFLINE = "offline"


class MqttHandler:
    """Manages MQTT publishing, Home Assistant autodiscovery, and command subscriptions."""

    def __init__(self, loop: Optional[asyncio.AbstractEventLoop] = None):
        self.listener_client: Optional[mqtt_client.Client] = None
        self.loop = loop
        self.trip_tracker = NewTripTracker()
        _LOGGER.info("MqttHandler initialized.")

    @staticmethod
    def _base_prefix(mqtt_config: dict) -> str:
        return mqtt_config.get("base_topic", "vehicle").split("/{")[0]

    @classmethod
    def _resolve_command_topic(cls, mqtt_config: dict) -> str:
        return mqtt_config.get("command_topic", f"{cls._base_prefix(mqtt_config)}/command")

    @classmethod
    def _resolve_status_topic(cls, mqtt_config: dict) -> str:
        """Retained online/offline status of the dashboard, used as Home Assistant availability."""
        return f"{cls._base_prefix(mqtt_config)}/status"

    @staticmethod
    def _ha_extras(mqtt_config: dict) -> bool:
        return mqtt_config.get("ha_extras") is True

    @staticmethod
    def _resolve_unit_string(unit_type: Optional[str], unit_system: str) -> Optional[str]:
        if unit_type == "distance":
            return "mi" if unit_system.startswith("imperial") else "km"
        if unit_type == "consumption":
            return "MPG" if unit_system.startswith("imperial") else "L/100km"
        if unit_type == "percent":
            return "%"
        if unit_type == "temperature":
            return "°F" if unit_system == "imperial_us" else "°C"
        if unit_type == "minutes":
            return "min"
        return None

    @staticmethod
    def _mqtt_commands_allowed() -> bool:
        if auth_manager.allow_unsecure:
            return False
        remote = config_manager.settings.get("remote_control") or {}
        return remote.get("enabled") is True and remote.get("allow_mqtt_commands") is True

    @classmethod
    def _control_permitted(cls, sensor_meta: dict) -> bool:
        """False for entities that act on the car while the settings would refuse their commands."""
        control = sensor_meta.get("control")
        if control is None:
            return True
        remote = config_manager.settings.get("remote_control") or {}
        return cls._mqtt_commands_allowed() and remote.get(control["permission"]) is True

    @staticmethod
    def _control_supported(sensor_meta: dict, vehicle_data: dict) -> bool:
        control = sensor_meta.get("control")
        return control is None or (vehicle_data.get("capabilities") or {}).get(control["capability"]) is True

    @classmethod
    def _control_available(cls, sensor_meta: dict, vehicle_data: dict) -> bool:
        return cls._control_permitted(sensor_meta) and cls._control_supported(sensor_meta, vehicle_data)

    def _dispatch_remote_command(self, payload: dict) -> None:
        """Validates and schedules a vehicle actuation command; refused unless explicitly allowed for MQTT."""
        command_name = payload.get("command")
        if auth_manager.allow_unsecure:
            text = auth_manager.login_off_text
            _LOGGER.warning(
                f"Refused MQTT remote command '{command_name}': {text['reason']} (login wall disabled) blocks "
                f"remote vehicle commands. {text['hint']} to allow them."
            )
            return
        if not self._mqtt_commands_allowed():
            _LOGGER.warning(
                f"Refused MQTT remote command '{command_name}': remote control via MQTT is disabled "
                "(enable 'Remote Vehicle Control' and 'Allow Remote Commands via MQTT' in Settings)."
            )
            return
        vin = payload.get("vin")
        if not vin:
            _LOGGER.error(f"MQTT remote command '{command_name}' is missing the 'vin' field.")
            return
        try:
            command = build_mqtt_command(payload)
        except Exception as e:
            _LOGGER.error(f"Invalid MQTT remote command payload for '{command_name}': {e}")
            return
        if not self.loop:
            _LOGGER.error(f"Cannot run MQTT remote command '{command_name}': event loop not available.")
            return
        _LOGGER.info(f"Scheduling MQTT remote command '{command_name}' for VIN {vin}.")
        asyncio.run_coroutine_threadsafe(self._run_remote_command(vin, command), self.loop)

    async def _run_remote_command(self, vin: str, command) -> None:
        try:
            result = await command_service.execute(vin, command, mqtt_handler=self)
            _LOGGER.info(f"MQTT remote command '{command.name}' for VIN {vin}: {result['message']}")
        except RemoteCommandError as e:
            _LOGGER.error(f"MQTT remote command '{command.name}' for VIN {vin} failed: {e}")
        except Exception as e:
            _LOGGER.error(f"Unexpected error in MQTT remote command '{command.name}' for VIN {vin}: {e}", exc_info=True)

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
            if command in MQTT_REMOTE_COMMANDS:
                self._dispatch_remote_command(payload)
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
            if self._ha_extras(current_mqtt_config):
                client.publish(self._resolve_status_topic(current_mqtt_config), STATUS_ONLINE, retain=True)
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
            if self._ha_extras(current_mqtt_config):
                # The broker marks the dashboard offline if this connection drops unexpectedly.
                self.listener_client.will_set(
                    self._resolve_status_topic(current_mqtt_config), STATUS_OFFLINE, retain=True
                )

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
            current_mqtt_config = config_manager.settings.get("mqtt", {})
            if self._ha_extras(current_mqtt_config) and self.listener_client.is_connected():
                # A clean disconnect does not trigger the last will, so report offline explicitly.
                try:
                    info = self.listener_client.publish(
                        self._resolve_status_topic(current_mqtt_config), STATUS_OFFLINE, retain=True
                    )
                    info.wait_for_publish(timeout=2.0)
                except Exception as e:
                    _LOGGER.warning(f"Could not publish MQTT offline status: {e}")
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

        context = {
            "vin": vin,
            "device": device_info,
            "base_topic": base_topic,
            "unit_system": unit_system,
            "command_topic": self._resolve_command_topic(current_mqtt_config),
            "status_topic": self._resolve_status_topic(current_mqtt_config),
            "ha_extras": self._ha_extras(current_mqtt_config),
        }

        handles: List[mqtt_client.MQTTMessageInfo] = []
        for sensor_key, sensor_meta in SENSOR_DEFINITIONS.items():
            config_topic = f"{discovery_prefix}/{sensor_meta['component']}/{vin}_{sensor_key}/config"
            if not enabled_sensors.get(sensor_key, False) or not self._control_available(sensor_meta, vehicle_data):
                # An empty config removes a control that was available before; others ignore it. A test from the
                # settings page may use other settings than the saved ones, so it removes nothing.
                if "control" in sensor_meta and sensor_key in enabled_sensors and override_config is None:
                    handles.append(client.publish(config_topic, "", retain=True))
                continue
            payload = self._discovery_payload(sensor_key, sensor_meta, context)
            handles.append(client.publish(config_topic, json.dumps(payload), retain=True))
        return handles

    def _discovery_payload(self, sensor_key: str, sensor_meta: dict, context: dict) -> Dict[str, Any]:
        """Builds one auto-discovery config; without HA extras, sensors are exactly as before (Domoticz)."""
        component = sensor_meta["component"]
        state_topic = f"{context['base_topic']}/{sensor_key}"
        payload: Dict[str, Any] = {
            "name": f"{context['device']['name']} {sensor_meta['name']}",
            "unique_id": f"{context['vin']}_{sensor_key}",
            "device": context["device"],
        }
        if "icon" in sensor_meta:
            payload["icon"] = sensor_meta["icon"]

        if component == "sensor":
            payload["state_topic"] = state_topic
            payload["value_template"] = sensor_meta["value_template"]
            unit_str = self._resolve_unit_string(sensor_meta.get("unit_type"), context["unit_system"])
            if unit_str:
                payload["unit_of_measurement"] = unit_str
            if "device_class" in sensor_meta:
                payload["device_class"] = sensor_meta["device_class"]
        elif component == "device_tracker":
            # No state topic: Home Assistant takes the position from the latitude/longitude attributes.
            payload["source_type"] = "gps"
        elif component == "event":
            payload["state_topic"] = state_topic
            payload["event_types"] = sensor_meta["event_types"]
        elif component == "button":
            payload["command_topic"] = context["command_topic"]
            payload["payload_press"] = json.dumps(sensor_meta["payload_press"])
        elif component in ("binary_sensor", "lock", "switch"):
            payload["state_topic"] = state_topic
            payload["value_template"] = sensor_meta["value_template"]

        payload.update(sensor_meta.get("config", {}))
        if "commands" in sensor_meta:
            payload["command_topic"] = context["command_topic"]
            for field, command in sensor_meta["commands"].items():
                payload[field] = json.dumps({"command": command, "vin": context["vin"]})

        if "attributes" in sensor_meta:
            payload["json_attributes_topic"] = state_topic
            payload["json_attributes_template"] = ATTRIBUTES_TEMPLATE
        if context["ha_extras"]:
            payload.update(sensor_meta.get("ha", {}))
            payload["availability_topic"] = context["status_topic"]
        return payload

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
            vehicle_data = self._with_insights(vehicle_data, enabled_sensors)

            for sensor_key, sensor_meta in SENSOR_DEFINITIONS.items():
                if not enabled_sensors.get(sensor_key, False):
                    continue

                extractor: Optional[Callable[[dict, str], Any]] = sensor_meta["extractor"]
                if extractor is None or not self._control_available(sensor_meta, vehicle_data):
                    continue
                value = extractor(vehicle_data, unit_system)
                if value is not None or sensor_meta.get("publish_unknown"):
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
    def _enabled_sensor_needs(flag: str, enabled_sensors: dict) -> bool:
        return any(meta.get(flag) and enabled_sensors.get(key, False) for key, meta in SENSOR_DEFINITIONS.items())

    @classmethod
    def _with_insights(cls, vehicle_data: dict, enabled_sensors: dict) -> dict:
        """Adds the trip insights (from the database) when an enabled sensor needs them."""
        if not cls._enabled_sensor_needs("needs_insights", enabled_sensors) or vehicle_data.get("insights") is not None:
            return vehicle_data
        insights = InsightBuilder(config_mgr=config_manager).build(vehicle_data.get("vin"))
        return {**vehicle_data, "insights": insights} if insights else vehicle_data

    @staticmethod
    def _trip_events_enabled(mqtt_config: dict) -> bool:
        return bool(mqtt_config.get("enabled") and mqtt_config.get("enabled_sensors", {}).get("trip_event", False))

    def _publish_trip_events(self, client: mqtt_client.Client, vehicle_data: dict) -> None:
        """Announces newly recorded trips on the event topic (not retained, acknowledged by the broker)."""
        vin = vehicle_data.get("vin")
        current_mqtt_config = config_manager.settings.get("mqtt", {})
        if not vin or not self._trip_events_enabled(current_mqtt_config):
            return
        topic = f"{current_mqtt_config.get('base_topic', 'vehicle/{vin}').format(vin=vin)}/trip_event"
        formatter = InsightFormatter(config_manager.settings.get("unit_system", "metric"))

        def send(message: Dict[str, Any]) -> bool:
            # QoS 1: only a broker acknowledgement counts as sent.
            return self._wait_for_handle(client.publish(topic, json.dumps(message), qos=1, retain=False))

        sent = self.trip_tracker.announce(vin, formatter, send)
        if sent:
            _LOGGER.info(f"Published {sent} new-trip event(s) for VIN {vin}.")

    @classmethod
    def _with_service_forecast(cls, vehicle_data: dict, enabled_sensors: dict) -> dict:
        """Adds the service forecast (from the database) when an enabled sensor needs it."""
        needed = cls._enabled_sensor_needs("needs_service_forecast", enabled_sensors)
        if not needed or vehicle_data.get("service_forecast") is not None:
            return vehicle_data
        forecast = MileageService(config_mgr=config_manager).forecast_for_vin(vehicle_data.get("vin"))
        return {**vehicle_data, "service_forecast": forecast} if forecast else vehicle_data

    @staticmethod
    def _wait_for_handle(info: mqtt_client.MQTTMessageInfo, timeout: float = 5.0) -> bool:
        """Blocks until a queued message is published (or times out); returns whether it was."""
        try:
            info.wait_for_publish(timeout=timeout)
            if info.is_published():
                return True
            _LOGGER.warning(f"MQTT message mid={info.mid} not confirmed within {timeout}s.")
        except (ValueError, RuntimeError) as e:
            _LOGGER.error(f"MQTT message mid={getattr(info, 'mid', '?')} failed to publish: {e}")
        return False

    @classmethod
    def _wait_for_handles(cls, handles: List[mqtt_client.MQTTMessageInfo], timeout: float = 5.0) -> None:
        """Blocks until every queued message is handed to the broker (or times out)."""
        for info in handles:
            if info is not None:
                cls._wait_for_handle(info, timeout)

    def publish(
        self,
        vehicle_data: dict,
        autodiscovery: bool = False,
        override_config: Optional[dict] = None,
    ) -> None:
        """Connects to the MQTT broker, publishes telemetry (and optional autodiscovery), and disconnects."""
        vin = vehicle_data.get("vin")
        if override_config is None and vin and not self._trip_events_enabled(config_manager.settings.get("mqtt", {})):
            self.trip_tracker.skip_pending(vin)

        client = self._get_publisher_client(override_config)
        if not client:
            if override_config is not None:
                raise RuntimeError("Failed to create MQTT client. Check host and port.")
            return

        try:
            handles: List[mqtt_client.MQTTMessageInfo] = []
            current_mqtt_config = (
                override_config if override_config is not None else config_manager.settings.get("mqtt", {})
            )
            if self._ha_extras(current_mqtt_config):
                handles.append(
                    client.publish(self._resolve_status_topic(current_mqtt_config), STATUS_ONLINE, retain=True)
                )
            if autodiscovery:
                handles.extend(self._publish_autodiscovery_configs(client, vehicle_data, override_config))
            handles.extend(self._publish_vehicle_data(client, vehicle_data, override_config))
            self._wait_for_handles(handles)
            if override_config is None:
                # Test publishes from the settings page must not use up the new-trip announcements.
                self._publish_trip_events(client, vehicle_data)
        finally:
            client.disconnect()
            client.loop_stop()
            _LOGGER.debug("Disconnected from MQTT broker after publishing.")
