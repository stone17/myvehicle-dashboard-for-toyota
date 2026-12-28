"""Registry of the entities published over MQTT: metadata for auto-discovery plus value extractors.

Each entry is consumed by MqttHandler (backend/mqtt.py), which builds the discovery configs and
publishes the extracted values to <base_topic>/<sensor key>.
"""

import datetime
from typing import Any, Callable, Dict, Optional

from . import time_utils
from .config import config_manager
from .mqtt_insights import NEW_TRIP_EVENT_TYPE, InsightFormatter
from .units import UnitConverter
from .vehicle_parser import SEAT_ATTR_MAP, is_charging

MAX_STATE_LENGTH = 255  # Home Assistant rejects longer states.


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


def _on_off(value: Optional[bool]) -> Optional[str]:
    return None if value is None else ("ON" if value else "OFF")


def _extract_charging_status(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    return vehicle_data.get("dashboard", {}).get("charging_status")


def _extract_charging(vehicle_data: dict, unit_system: str) -> Optional[str]:
    return _on_off(is_charging(_extract_charging_status(vehicle_data, unit_system)))


def _extract_charge_minutes(vehicle_data: dict, _unit_system: str) -> Optional[int]:
    return vehicle_data.get("dashboard", {}).get("charge_minutes_remaining")


def _reported(vehicle_data: dict, part: str) -> dict:
    """What the car really reported about a part (see VehicleParser); None values are unknown."""
    return ((vehicle_data.get("status") or {}).get("reported") or {}).get(part) or {}


def _all_true(parts: Dict[str, dict], state: str) -> Optional[bool]:
    """Combines the doors or windows of a car: False if any part says so, otherwise True or None (unknown).

    Cars without rear doors never report them, so only the front ones have to be known.
    """
    values = {position: part.get(state) for position, part in parts.items()}
    if False in values.values():
        return False
    front = (values.get(SEAT_ATTR_MAP["driver_seat"]), values.get(SEAT_ATTR_MAP["passenger_seat"]))
    return True if all(front) else None


def _opening(part: str) -> Callable[[dict, str], Optional[str]]:
    """Builds an extractor for a door, window, trunk or hood sensor (ON = open)."""

    def extract(vehicle_data: dict, _unit_system: str) -> Optional[str]:
        reported = _reported(vehicle_data, part)
        closed = _all_true(reported, "closed") if part in ("doors", "windows") else reported.get("closed")
        return _on_off(None if closed is None else not closed)

    return extract


def _opening_attributes(part: str) -> Callable[[dict, str], Dict[str, Any]]:
    """Builds the attributes naming the open doors or windows and those without data."""

    def attributes(vehicle_data: dict, _unit_system: str) -> Dict[str, Any]:
        states = {position: state.get("closed") for position, state in _reported(vehicle_data, part).items()}
        return {
            "open": [position for position, closed in states.items() if closed is False],
            "not_reported": [position for position, closed in states.items() if closed is None],
        }

    return attributes


def _extract_lock_control(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    locked = _all_true(_reported(vehicle_data, "doors"), "locked")
    return None if locked is None else ("LOCKED" if locked else "UNLOCKED")


def _extract_climate_control(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    return _on_off(_climate(vehicle_data).get("is_on"))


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


def _insights(vehicle_data: dict) -> dict:
    return vehicle_data.get("insights") or {}


def _extract_last_trip_distance(vehicle_data: dict, unit_system: str) -> Any:
    trip = _insights(vehicle_data).get("last_trip")
    return InsightFormatter(unit_system).distance(trip.get("distance_km")) if trip else None


def _last_trip_attributes(vehicle_data: dict, unit_system: str) -> Dict[str, Any]:
    trip = _insights(vehicle_data).get("last_trip")
    return InsightFormatter(unit_system).trip(trip) if trip else {}


def _summary_value(key: str, convert: Callable[[InsightFormatter, Any], Any]) -> Callable[[dict, str], Any]:
    """Builds an extractor for one figure of the rolling summary (None while no summary exists)."""

    def extract(vehicle_data: dict, unit_system: str) -> Any:
        summary = _insights(vehicle_data).get("summary")
        if summary is None or summary.get(key) is None:
            return None
        return convert(InsightFormatter(unit_system), summary[key])

    return extract


def _summary_attributes(vehicle_data: dict, unit_system: str) -> Dict[str, Any]:
    insights = _insights(vehicle_data)
    summary = insights.get("summary")
    return InsightFormatter(unit_system).summary(summary, insights.get("window_days")) if summary else {}


def _climate(vehicle_data: dict) -> dict:
    return vehicle_data.get("climate") or {}


def _extract_climate_status(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    return _climate(vehicle_data).get("status")


def _climate_attributes(vehicle_data: dict, _unit_system: str) -> Dict[str, Any]:
    climate = _climate(vehicle_data)
    heating = climate.get("heating") or {}
    return {
        "is_on": climate.get("is_on"),
        "using_preset": climate.get("using_preset"),
        "duration_minutes": climate.get("duration_minutes"),
        "front_defroster": heating.get("front_defroster"),
        "rear_defogger": heating.get("rear_defogger"),
        "steering_heater": heating.get("steering_heater"),
        "seat_heaters": climate.get("seat_heaters") or {},
    }


def _climate_temperature(key: str) -> Callable[[dict, str], Any]:
    """Builds an extractor for a climate temperature (stored in °C) in the configured unit."""

    def extract(vehicle_data: dict, unit_system: str) -> Any:
        raw = _climate(vehicle_data).get(key)
        return UnitConverter.convert_temperature(raw, unit_system, round_digits=1) if raw is not None else None

    return extract


def _tracker_attributes(vehicle_data: dict, _unit_system: str) -> Dict[str, Any]:
    """Home Assistant's MQTT device tracker reads the position from these attributes."""
    dashboard = vehicle_data.get("dashboard", {})
    return {"latitude": dashboard.get("latitude"), "longitude": dashboard.get("longitude"), "gps_accuracy": 0}


def _last_notification(vehicle_data: dict) -> Optional[dict]:
    """Newest notification with a message; the API does not guarantee an order, undated ones rank last."""

    def sent_at(notification: dict) -> datetime.datetime:
        return time_utils.parse_iso_to_naive_utc(notification.get("date")) or datetime.datetime.min

    candidates = [n for n in vehicle_data.get("notifications") or [] if (n.get("message") or "").strip()]
    return max(candidates, key=sent_at, default=None)


def _extract_last_notification(vehicle_data: dict, _unit_system: str) -> Optional[str]:
    notification = _last_notification(vehicle_data)
    if notification is None:
        return None
    message = notification["message"].strip()
    return message if len(message) <= MAX_STATE_LENGTH else f"{message[:MAX_STATE_LENGTH - 1]}…"


def _last_notification_attributes(vehicle_data: dict, _unit_system: str) -> Dict[str, Any]:
    notification = _last_notification(vehicle_data) or {}
    sent_at = time_utils.parse_iso_to_naive_utc(notification.get("date"))
    return {
        "message": notification.get("message"),
        "date": time_utils.to_local_iso(sent_at, config_manager),
        "category": notification.get("category"),
        "type": notification.get("type"),
    }


# C-struct-like consolidated registry of MQTT sensor metadata and value extractors.
# needs_service_forecast / needs_insights: computed from the database before publishing;
# attributes: extra Home Assistant attributes published next to the value;
# ha: discovery fields sent only with "Home Assistant extras" enabled. They are left out by default
#     because Domoticz may give an existing device a different type when e.g. state_class appears;
# extractor None: nothing is published for the entity (buttons, events);
# publish_unknown: a missing value is published as null, which Home Assistant shows as "unknown". Without it,
#     the last value stays;
# icon: left out where Home Assistant has one for each state (e.g. open and closed);
# config: discovery fields that belong to the entity itself, sent with and without the extras;
# commands: discovery field -> vehicle command (see MQTT_REMOTE_COMMANDS) that Home Assistant sends;
# control: the entity acts on the car. It needs this remote_control permission and vehicle capability.
# Domoticz ignores device_tracker and event; all new entities stay opt-in so existing setups do not change.
SENSOR_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "odometer": {
        "component": "sensor",
        "name": "Odometer",
        "unit_type": "distance",
        "icon": "mdi:counter",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_odometer,
        "ha": {"device_class": "distance", "state_class": "total_increasing"},
    },
    "fuel_level": {
        "component": "sensor",
        "name": "Fuel Level",
        "unit_type": "percent",
        "icon": "mdi:gas-station",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_fuel_level,
        "ha": {"state_class": "measurement"},
    },
    "fuel_consumption": {
        "component": "sensor",
        "name": "Fuel Consumption",
        "unit_type": "consumption",
        "icon": "mdi:fuel",
        "value_template": "{{ value_json.value | float(2) }}",
        "extractor": _extract_fuel_consumption,
        "ha": {"state_class": "measurement"},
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
        "ha": {"device_class": "distance", "state_class": "measurement"},
    },
    "battery_level": {
        "component": "sensor",
        "name": "EV Battery",
        "unit_type": "percent",
        "icon": "mdi:battery",
        "device_class": "battery",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_battery_level,
        "ha": {"state_class": "measurement"},
    },
    "ev_range": {
        "component": "sensor",
        "name": "EV Range",
        "unit_type": "distance",
        "icon": "mdi:map-marker-distance",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_ev_range,
        "ha": {"device_class": "distance", "state_class": "measurement"},
    },
    "charging_status": {
        "component": "sensor",
        "name": "Charging Status",
        "unit_type": None,
        "icon": "mdi:ev-station",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_charging_status,
        "publish_unknown": True,
    },
    "charging": {
        "component": "binary_sensor",
        "name": "Charging",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_charging,
        "publish_unknown": True,
        "config": {"device_class": "battery_charging"},
    },
    "charge_time_remaining": {
        "component": "sensor",
        "name": "Charge Time Remaining",
        "unit_type": "minutes",
        "icon": "mdi:battery-clock",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_charge_minutes,
        "publish_unknown": True,
        "ha": {"device_class": "duration", "state_class": "measurement"},
    },
    "score": {
        "component": "sensor",
        "name": "Global Score",
        "unit_type": "percent",
        "icon": "mdi:star-circle-outline",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_score,
        "ha": {"state_class": "measurement"},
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
        "ha": {"device_class": "distance", "state_class": "total_increasing"},
    },
    "total_ev_distance": {
        "component": "sensor",
        "name": "Total EV Distance",
        "unit_type": "distance",
        "icon": "mdi:leaf",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_total_ev_distance,
        "ha": {"device_class": "distance", "state_class": "total_increasing"},
    },
    "service_distance": {
        "component": "sensor",
        "name": "Distance to Service",
        "unit_type": "distance",
        "icon": "mdi:wrench-clock",
        "value_template": "{{ value_json.value | int }}",
        "extractor": _extract_service_distance,
        "ha": {"device_class": "distance", "state_class": "measurement"},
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
    "last_trip": {
        "component": "sensor",
        "name": "Last Trip",
        "unit_type": "distance",
        "icon": "mdi:map-marker-path",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_last_trip_distance,
        "attributes": _last_trip_attributes,
        "needs_insights": True,
        "ha": {"device_class": "distance", "state_class": "measurement"},
    },
    "distance_30d": {
        "component": "sensor",
        "name": "Distance (30 days)",
        "unit_type": "distance",
        "icon": "mdi:calendar-month",
        "value_template": "{{ value_json.value }}",
        "extractor": _summary_value("total_distance_km", lambda fmt, km: fmt.distance(km, digits=0)),
        "attributes": _summary_attributes,
        "needs_insights": True,
        "ha": {"device_class": "distance", "state_class": "measurement"},
    },
    "consumption_30d": {
        "component": "sensor",
        "name": "Fuel Consumption (30 days)",
        "unit_type": "consumption",
        "icon": "mdi:fuel",
        "value_template": "{{ value_json.value }}",
        "extractor": _summary_value("weighted_consumption_l_100km", lambda fmt, value: fmt.consumption(value)),
        "attributes": _summary_attributes,
        "needs_insights": True,
        "ha": {"state_class": "measurement"},
    },
    "ev_share_30d": {
        "component": "sensor",
        "name": "EV Share (30 days)",
        "unit_type": "percent",
        "icon": "mdi:leaf",
        "value_template": "{{ value_json.value }}",
        "extractor": _summary_value("weighted_ev_ratio_pct", lambda fmt, value: fmt.percent(value)),
        "attributes": _summary_attributes,
        "needs_insights": True,
        "ha": {"state_class": "measurement"},
    },
    "location_tracker": {
        "component": "device_tracker",
        "name": "Location",
        "icon": "mdi:car",
        "extractor": _extract_lat_long,
        "attributes": _tracker_attributes,
    },
    "trip_event": {
        "component": "event",
        "name": "Trip",
        "icon": "mdi:map-marker-check",
        "event_types": [NEW_TRIP_EVENT_TYPE],
        "extractor": None,
    },
    "poll_button": {
        "component": "button",
        "name": "Poll Now",
        "icon": "mdi:refresh",
        "payload_press": {"command": "force_poll"},
        "extractor": None,
    },
    "climate_status": {
        "component": "sensor",
        "name": "Climate Status",
        "unit_type": None,
        "icon": "mdi:air-conditioner",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_climate_status,
        "attributes": _climate_attributes,
    },
    "cabin_temperature": {
        "component": "sensor",
        "name": "Cabin Temperature",
        "unit_type": "temperature",
        "icon": "mdi:thermometer",
        "value_template": "{{ value_json.value }}",
        "extractor": _climate_temperature("current_temp_c"),
        "ha": {"device_class": "temperature", "state_class": "measurement"},
    },
    "climate_target_temperature": {
        "component": "sensor",
        "name": "Climate Target Temperature",
        "unit_type": "temperature",
        "icon": "mdi:thermometer-auto",
        "value_template": "{{ value_json.value }}",
        "extractor": _climate_temperature("target_temp_c"),
        "ha": {"device_class": "temperature", "state_class": "measurement"},
    },
    "last_notification": {
        "component": "sensor",
        "name": "Last Notification",
        "unit_type": None,
        "icon": "mdi:bell",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_last_notification,
        "attributes": _last_notification_attributes,
    },
    "doors_open": {
        "component": "binary_sensor",
        "name": "Doors",
        "value_template": "{{ value_json.value }}",
        "extractor": _opening("doors"),
        "attributes": _opening_attributes("doors"),
        "publish_unknown": True,
        "config": {"device_class": "door"},
    },
    "windows_open": {
        "component": "binary_sensor",
        "name": "Windows",
        "value_template": "{{ value_json.value }}",
        "extractor": _opening("windows"),
        "attributes": _opening_attributes("windows"),
        "publish_unknown": True,
        "config": {"device_class": "window"},
    },
    "trunk_open": {
        "component": "binary_sensor",
        "name": "Trunk",
        "value_template": "{{ value_json.value }}",
        "extractor": _opening("trunk"),
        "publish_unknown": True,
        "config": {"device_class": "opening"},
    },
    "hood_open": {
        "component": "binary_sensor",
        "name": "Hood",
        "value_template": "{{ value_json.value }}",
        "extractor": _opening("hood"),
        "publish_unknown": True,
        "config": {"device_class": "opening"},
    },
    "lock_control": {
        "component": "lock",
        "name": "Door Lock",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_lock_control,
        "publish_unknown": True,
        "config": {"state_locked": "LOCKED", "state_unlocked": "UNLOCKED"},
        "commands": {"payload_lock": "door_lock", "payload_unlock": "door_unlock"},
        "control": {"permission": "allow_locks", "capability": "door_lock"},
    },
    "climate_control": {
        "component": "switch",
        "name": "Climate",
        "icon": "mdi:air-conditioner",
        "value_template": "{{ value_json.value }}",
        "extractor": _extract_climate_control,
        "publish_unknown": True,
        "config": {"state_on": "ON", "state_off": "OFF"},
        "commands": {"payload_on": "climate_start", "payload_off": "climate_stop"},
        "control": {"permission": "allow_climate", "capability": "climate"},
    },
}
