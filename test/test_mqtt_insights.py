import datetime
import json
from unittest.mock import MagicMock, patch

import pytest

from backend import database
from backend.config import config_manager
from backend.mqtt import MqttHandler
from backend.mqtt_insights import (
    MAX_EVENTS_PER_PUBLISH,
    InsightBuilder,
    InsightFormatter,
    NewTripTracker,
)

VIN = "INSIGHTVIN"
NOW = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, microsecond=0)


def _add_trip(trip_id, start, distance_km=20.0, vin=VIN, **extra):
    db = database.SessionLocal()
    try:
        db.add(
            database.Trip(
                id=trip_id,
                vin=vin,
                start_timestamp=start,
                end_timestamp=start + datetime.timedelta(minutes=30),
                distance_km=distance_km,
                duration_seconds=1800,
                **extra,
            )
        )
        db.commit()
    finally:
        db.close()


def _mqtt_config(**sensors):
    return {
        "enabled": True,
        "broker": "localhost",
        "base_topic": "mytoyota/{vin}",
        "discovery_prefix": "homeassistant",
        "enabled_sensors": sensors,
    }


def _publish(handler, sensors, unit_system="metric", override=False, confirmed=True, enabled=True):
    client = MagicMock()
    client.publish.return_value.is_published.return_value = confirmed
    config = {**_mqtt_config(**sensors), "enabled": enabled}
    with patch.dict(config_manager.settings, {"mqtt": config, "unit_system": unit_system}), patch.object(
        handler, "_get_publisher_client", return_value=client
    ):
        handler.publish({"vin": VIN, "alias": "Yaris"}, autodiscovery=True, override_config=config if override else None)
    return client


def _messages(client, topic):
    return [call for call in client.publish.call_args_list if call.args[0] == topic]


# --- Formatter -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "unit_system, distance, speed, consumption, temperature, units",
    [
        ("metric", 100.0, 50.0, 5.0, 20.0, ("km", "km/h", "L/100km", "°C")),
        ("imperial_us", 62.1, 31.1, 47.04, 68.0, ("mi", "mph", "MPG", "°F")),
        ("imperial_uk", 62.1, 31.1, 56.5, 20.0, ("mi", "mph", "MPG (UK)", "°C")),
    ],
)
def test_formatter_converts_trip_to_display_units(unit_system, distance, speed, consumption, temperature, units):
    record = {
        "start_timestamp": "2026-12-01T08:00:00+00:00",
        "end_timestamp": "2026-12-01T10:00:00+00:00",
        "distance_km": 100.0,
        "duration_min": 120.0,
        "average_speed_kmh": 50.0,
        "fuel_consumption_l_100km": 5.0,
        "ev_ratio_pct": 42.123,
        "outside_temp_c": 20.0,
        "score_global": 77,
        "countries": ["NL"],
    }
    attributes = InsightFormatter(unit_system).trip(record)
    assert attributes["distance"] == distance
    assert attributes["average_speed"] == speed
    assert attributes["fuel_consumption"] == consumption
    assert attributes["outside_temperature"] == temperature
    assert attributes["ev_share_pct"] == 42.1
    assert attributes["score"] == 77
    assert (
        attributes["distance_unit"],
        attributes["speed_unit"],
        attributes["consumption_unit"],
        attributes["temperature_unit"],
    ) == units


def test_formatter_keeps_missing_values_as_none():
    attributes = InsightFormatter("metric").trip({"distance_km": None})
    assert attributes["distance"] is None and attributes["fuel_consumption"] is None
    assert attributes["countries"] == []


# --- Builder -------------------------------------------------------------------------------


def test_builder_returns_last_trip_and_rolling_summary(test_db_session):
    _add_trip(1, NOW - datetime.timedelta(days=60), distance_km=500.0)  # Outside the 30-day window.
    _add_trip(2, NOW - datetime.timedelta(days=3), distance_km=40.0, fuel_consumption_l_100km=5.0, ev_distance_km=10.0)
    _add_trip(
        3,
        NOW - datetime.timedelta(hours=2),
        distance_km=60.0,
        fuel_consumption_l_100km=4.0,
        ev_distance_km=30.0,
        start_address="Home",
        end_address="Office",
    )

    insights = InsightBuilder().build(VIN)

    last = insights["last_trip"]
    assert last["id"] == 3 and last["distance_km"] == 60.0
    assert last["start_address"] == "Home" and last["end_address"] == "Office"
    assert last["end_timestamp"] is not None
    summary = insights["summary"]
    assert insights["window_days"] == 30
    assert summary["trip_count"] == 2
    assert summary["total_distance_km"] == 100.0
    assert summary["weighted_consumption_l_100km"] == 4.4  # (2 + 2.4) liters over 100 km.
    assert summary["weighted_ev_ratio_pct"] == 40.0


def test_builder_without_trips(test_db_session):
    insights = InsightBuilder().build(VIN)
    assert insights["last_trip"] is None
    assert insights["summary"]["trip_count"] == 0


def test_builder_failure_returns_none(test_db_session, caplog):
    with patch.object(InsightBuilder, "last_trip", side_effect=RuntimeError("db gone")):
        assert InsightBuilder().build(VIN) is None
    assert "db gone" in caplog.text


# --- New-trip tracker ----------------------------------------------------------------------


def _announce(tracker, vin=VIN, confirm=lambda message: True):
    """Runs the tracker and returns the ids of the trips whose events were confirmed."""
    confirmed = []

    def send(message):
        ok = confirm(message)
        if ok:
            confirmed.append(message["trip_id"])
        return ok

    assert tracker.announce(vin, InsightFormatter("metric"), send) == len(confirmed)
    return confirmed


def _tracker_with_new_trips(state_path, count):
    """Tracker that already knows trip 1; trips 2..count+1 are new."""
    _add_trip(1, NOW - datetime.timedelta(days=9))
    tracker = NewTripTracker(state_path=state_path)
    assert _announce(tracker) == []
    for trip_id in range(2, 2 + count):
        _add_trip(trip_id, NOW - datetime.timedelta(hours=100 - trip_id))
    return tracker


def test_tracker_first_run_only_records_newest_trip(test_db_session, tmp_path):
    _add_trip(1, NOW - datetime.timedelta(days=1))

    assert _announce(NewTripTracker(state_path=tmp_path / "state.json")) == []
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert saved["announced_trip_start"][VIN] == (NOW - datetime.timedelta(days=1)).isoformat()


def test_tracker_announces_each_new_trip_once_across_restarts(test_db_session, tmp_path):
    state_path = tmp_path / "state.json"
    _tracker_with_new_trips(state_path, 2)
    tracker = NewTripTracker(state_path=state_path)

    assert _announce(tracker) == [2, 3]
    assert _announce(tracker) == []
    assert _announce(NewTripTracker(state_path=state_path)) == []


def test_tracker_announces_backlog_in_batches_without_losing_trips(test_db_session, tmp_path):
    tracker = _tracker_with_new_trips(tmp_path / "state.json", MAX_EVENTS_PER_PUBLISH + 3)

    assert _announce(tracker) == list(range(2, 2 + MAX_EVENTS_PER_PUBLISH))
    assert _announce(tracker) == list(range(2 + MAX_EVENTS_PER_PUBLISH, 5 + MAX_EVENTS_PER_PUBLISH))
    assert _announce(tracker) == []


def test_tracker_retries_from_the_first_unconfirmed_trip(test_db_session, tmp_path):
    state_path = tmp_path / "state.json"
    tracker = _tracker_with_new_trips(state_path, 3)
    attempts = []

    def fail_on_trip_3(message):
        attempts.append(message["trip_id"])
        return message["trip_id"] != 3

    assert _announce(tracker, confirm=fail_on_trip_3) == [2]
    assert attempts == [2, 3]  # Stops at the failure, so the order is kept.
    assert _announce(NewTripTracker(state_path=state_path)) == [3, 4]


def test_tracker_keeps_trips_when_sending_raises(test_db_session, tmp_path, caplog):
    tracker = _tracker_with_new_trips(tmp_path / "state.json", 2)

    def broken(message):
        raise OSError("socket closed")

    assert _announce(tracker, confirm=broken) == []
    assert "Failed to announce new trips" in caplog.text
    assert _announce(tracker) == [2, 3]


@pytest.mark.parametrize("failure", [{"return_value": None}, {"side_effect": ValueError("bad trip")}])
def test_tracker_skips_unusable_trip_without_blocking_later_ones(test_db_session, tmp_path, caplog, failure):
    tracker = _tracker_with_new_trips(tmp_path / "state.json", 1)
    with patch.object(tracker.builder, "trip_record", **failure):
        assert _announce(tracker) == []
    assert "Skipping the event for trip 2" in caplog.text

    _add_trip(3, NOW - datetime.timedelta(hours=1))
    assert _announce(tracker) == [3]


def test_tracker_skip_pending(test_db_session, tmp_path):
    tracker = _tracker_with_new_trips(tmp_path / "state.json", 2)
    tracker.skip_pending(VIN)
    _add_trip(9, NOW - datetime.timedelta(hours=1))
    assert _announce(tracker) == [9]


def test_tracker_skip_pending_ignores_unknown_vin(test_db_session, tmp_path):
    _add_trip(1, NOW - datetime.timedelta(days=1))
    NewTripTracker(state_path=tmp_path / "state.json").skip_pending(VIN)
    assert not (tmp_path / "state.json").exists()


def test_tracker_stays_silent_after_restoring_an_older_backup(test_db_session, tmp_path):
    """Announced trips that are fetched again after the import must not be announced twice."""
    tracker = _tracker_with_new_trips(tmp_path / "state.json", 2)
    assert _announce(tracker) == [2, 3]
    with tracker.database_replacement():
        with database.SessionLocal() as db:
            db.query(database.Trip).filter(database.Trip.id > 1).delete()
            db.commit()
    _add_trip(2, NOW - datetime.timedelta(hours=98))
    _add_trip(3, NOW - datetime.timedelta(hours=97))
    _add_trip(4, NOW - datetime.timedelta(hours=1))
    assert _announce(tracker) == [4]


def test_tracker_keeps_pending_trips_when_the_replacement_fails(test_db_session, tmp_path):
    tracker = _tracker_with_new_trips(tmp_path / "state.json", 2)
    with pytest.raises(ValueError):
        with tracker.database_replacement():
            raise ValueError("refused file")
    assert _announce(tracker) == [2, 3]


def test_tracker_without_trips_and_with_corrupt_state(test_db_session, tmp_path, caplog):
    state_path = tmp_path / "state.json"
    state_path.write_text("{not json", encoding="utf-8")

    assert _announce(NewTripTracker(state_path=state_path)) == []
    assert "Ignoring unreadable MQTT state file" in caplog.text


def test_tracker_keeps_vins_apart(test_db_session, tmp_path):
    _add_trip(1, NOW - datetime.timedelta(days=1), vin="OTHER")
    tracker = NewTripTracker(state_path=tmp_path / "state.json")
    _announce(tracker, vin="OTHER")

    _add_trip(2, NOW - datetime.timedelta(hours=1))
    assert _announce(tracker) == []  # First run for this VIN: nothing announced yet.


# --- Publishing ----------------------------------------------------------------------------


@pytest.mark.parametrize("unit_system, last, total", [("metric", 60.0, 100), ("imperial_us", 37.3, 62)])
def test_insight_sensors_publish_values_and_attributes(test_db_session, unit_system, last, total):
    _add_trip(1, NOW - datetime.timedelta(days=3), distance_km=40.0, fuel_consumption_l_100km=5.0, ev_distance_km=10.0)
    _add_trip(2, NOW - datetime.timedelta(hours=2), distance_km=60.0, fuel_consumption_l_100km=4.0, ev_distance_km=30.0)
    sensors = {"last_trip": True, "distance_30d": True, "consumption_30d": True, "ev_share_30d": True}

    client = _publish(MqttHandler(), sensors, unit_system)
    published = {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}

    last_trip = published[f"mytoyota/{VIN}/last_trip"]
    assert last_trip["value"] == last
    assert last_trip["attributes"]["distance"] == last
    assert published[f"mytoyota/{VIN}/distance_30d"]["value"] == total
    assert published[f"mytoyota/{VIN}/distance_30d"]["attributes"]["trip_count"] == 2
    expected_consumption = 4.4 if unit_system == "metric" else 53.46
    assert published[f"mytoyota/{VIN}/consumption_30d"]["value"] == expected_consumption
    assert published[f"mytoyota/{VIN}/ev_share_30d"]["value"] == 40.0

    config = published[f"homeassistant/sensor/{VIN}_last_trip/config"]
    assert config["json_attributes_topic"] == f"mytoyota/{VIN}/last_trip"
    assert config["unit_of_measurement"] == ("km" if unit_system == "metric" else "mi")
    assert "state_class" not in config  # Only with Home Assistant extras.


def test_insights_not_computed_unless_needed(test_db_session):
    with patch.object(InsightBuilder, "build") as build:
        _publish(MqttHandler(), {"odometer": True})
    build.assert_not_called()


def test_no_trips_publishes_zero_distance_but_no_last_trip(test_db_session):
    client = _publish(MqttHandler(), {"last_trip": True, "distance_30d": True, "consumption_30d": True})
    published = {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}
    assert published[f"mytoyota/{VIN}/distance_30d"]["value"] == 0
    assert f"mytoyota/{VIN}/last_trip" not in published
    assert f"mytoyota/{VIN}/consumption_30d" not in published


def test_trip_event_published_once_per_new_trip_and_not_retained(test_db_session, test_data_dir):
    _add_trip(1, NOW - datetime.timedelta(days=1))
    handler = MqttHandler()
    topic = f"mytoyota/{VIN}/trip_event"

    assert _messages(_publish(handler, {"trip_event": True}), topic) == []  # First run only records.

    _add_trip(2, NOW - datetime.timedelta(hours=1), distance_km=33.0, start_address="Home")
    events = _messages(_publish(handler, {"trip_event": True}), topic)

    assert len(events) == 1
    payload = json.loads(events[0].args[1])
    assert payload["event_type"] == "new_trip"
    assert payload["distance"] == 33.0 and payload["start_address"] == "Home"
    assert events[0].kwargs["retain"] is False
    assert _messages(_publish(handler, {"trip_event": True}), topic) == []


def test_test_publish_does_not_consume_trip_events(test_db_session, test_data_dir):
    _add_trip(1, NOW - datetime.timedelta(days=1))
    handler = MqttHandler()
    _publish(handler, {"trip_event": True})
    _add_trip(2, NOW - datetime.timedelta(hours=1))

    assert _messages(_publish(handler, {"trip_event": True}, override=True), f"mytoyota/{VIN}/trip_event") == []
    assert len(_messages(_publish(handler, {"trip_event": True}), f"mytoyota/{VIN}/trip_event")) == 1


def test_trip_event_is_retried_after_unconfirmed_publish(test_db_session, test_data_dir):
    _add_trip(1, NOW - datetime.timedelta(days=1))
    handler = MqttHandler()
    _publish(handler, {"trip_event": True})
    _add_trip(2, NOW - datetime.timedelta(hours=1))
    topic = f"mytoyota/{VIN}/trip_event"

    failed = _messages(_publish(handler, {"trip_event": True}, confirmed=False), topic)
    retried = _messages(_publish(handler, {"trip_event": True}), topic)

    assert len(failed) == len(retried) == 1
    assert failed[0].args == retried[0].args
    assert retried[0].kwargs["qos"] == 1
    assert _messages(_publish(handler, {"trip_event": True}), topic) == []


@pytest.mark.parametrize("off", [{"sensors": {"odometer": True}}, {"sensors": {"trip_event": True}, "enabled": False}])
def test_trips_recorded_while_events_are_off_are_not_announced_later(test_db_session, test_data_dir, off):
    _add_trip(1, NOW - datetime.timedelta(days=2))
    handler = MqttHandler()
    _publish(handler, {"trip_event": True})
    _add_trip(2, NOW - datetime.timedelta(days=1))
    _publish(handler, **off)
    _add_trip(3, NOW - datetime.timedelta(hours=1))

    events = _messages(_publish(handler, {"trip_event": True}), f"mytoyota/{VIN}/trip_event")

    assert [json.loads(event.args[1])["trip_id"] for event in events] == [3]


def test_trip_event_disabled_announces_nothing(test_db_session):
    handler = MqttHandler()
    with patch.object(handler.trip_tracker, "announce") as announce:
        _publish(handler, {"odometer": True})
    announce.assert_not_called()
