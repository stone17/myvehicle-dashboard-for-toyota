"""Trip-based insights published over MQTT: the last trip, a rolling 30-day summary and new-trip events.

Basic readings (odometer, fuel level) show what the car looks like now. These insights come from the
dashboard's own trip database and show how it is being used, for automations in Home Assistant.
Values are converted to the configured unit system; attribute names carry no unit, so the units are
listed in the attributes as well.
"""

import datetime
import json
import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from sqlalchemy.orm import defer

from . import config as config_module
from . import database, time_utils
from .analytics import AnalyticsService
from .config import config_manager
from .units import UnitConverter

_LOGGER = logging.getLogger(__name__)

SUMMARY_WINDOW_DAYS = 30
NEW_TRIP_EVENT_TYPE = "new_trip"
MAX_EVENTS_PER_PUBLISH = 10
STATE_FILENAME = "mqtt_state.json"


class InsightFormatter:
    """Converts analytics records (metric units) into MQTT attribute dicts in the display unit system."""

    def __init__(self, unit_system: str):
        self.unit_system = unit_system
        self.imperial = unit_system.startswith("imperial")

    def units(self) -> Dict[str, str]:
        if not self.imperial:
            consumption = "L/100km"
        else:
            consumption = "MPG (UK)" if self.unit_system == "imperial_uk" else "MPG"
        return {
            "distance_unit": "mi" if self.imperial else "km",
            "speed_unit": "mph" if self.imperial else "km/h",
            "consumption_unit": consumption,
            "temperature_unit": "°F" if self.unit_system == "imperial_us" else "°C",
        }

    def distance(self, km: Optional[float], digits: int = 1) -> Optional[float]:
        return UnitConverter.convert_distance(km, self.unit_system, round_digits=digits)

    def consumption(self, l100km: Optional[float]) -> Optional[float]:
        value = UnitConverter.convert_consumption(l100km, self.unit_system)
        return round(value, 2) if value is not None else None

    def temperature(self, temp_c: Optional[float]) -> Optional[float]:
        return UnitConverter.convert_temperature(temp_c, self.unit_system, round_digits=1)

    @staticmethod
    def percent(value: Optional[float]) -> Optional[float]:
        return round(value, 1) if value is not None else None

    def trip(self, trip: Dict[str, Any]) -> Dict[str, Any]:
        """Attributes of one trip (an InsightBuilder trip record)."""
        return {
            "start_time": trip.get("start_timestamp"),
            "end_time": trip.get("end_timestamp"),
            "start_address": trip.get("start_address"),
            "end_address": trip.get("end_address"),
            "distance": self.distance(trip.get("distance_km")),
            "duration_min": trip.get("duration_min"),
            "average_speed": self.distance(trip.get("average_speed_kmh")),
            "max_speed": self.distance(trip.get("max_speed_kmh")),
            "fuel_consumption": self.consumption(trip.get("fuel_consumption_l_100km")),
            "ev_distance": self.distance(trip.get("ev_distance_km")),
            "ev_share_pct": self.percent(trip.get("ev_ratio_pct")),
            "highway_share_pct": self.percent(trip.get("highway_ratio_pct")),
            "score": trip.get("score_global"),
            "outside_temperature": self.temperature(trip.get("outside_temp_c")),
            "night_trip": trip.get("night_trip"),
            "countries": trip.get("countries") or [],
            **self.units(),
        }

    def summary(self, summary: Dict[str, Any], window_days: int) -> Dict[str, Any]:
        """Attributes shared by the rolling-summary sensors."""
        return {
            "window_days": window_days,
            "trip_count": summary.get("trip_count", 0),
            "active_days": summary.get("active_days", 0),
            "distance": self.distance(summary.get("total_distance_km")),
            "duration_min": summary.get("total_duration_min"),
            "fuel_consumption": self.consumption(summary.get("weighted_consumption_l_100km")),
            "ev_share_pct": self.percent(summary.get("weighted_ev_ratio_pct")),
            "highway_share_pct": self.percent(summary.get("weighted_highway_ratio_pct")),
            "average_speed": self.distance(summary.get("weighted_average_speed_kmh")),
            "score": self.percent(summary.get("weighted_score_global")),
            "outside_temperature": self.temperature(summary.get("weighted_outside_temp_c")),
            **self.units(),
        }


class InsightBuilder:
    """Reads trips from the database and turns them into analytics records (metric units)."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr
        self.analytics = AnalyticsService(config_mgr=config_mgr)

    def trip_record(self, trip: database.Trip) -> Optional[Dict[str, Any]]:
        """Analytics record of a trip plus the end time and addresses that analytics leaves out."""
        record = self.analytics.trip_extractor.extract(trip)
        if record is None:
            return None
        end_local = time_utils.convert_utc_to_local_aware(trip.end_timestamp, self.config_mgr)
        return {
            **record,
            "end_timestamp": end_local.isoformat() if end_local else None,
            "start_address": trip.start_address,
            "end_address": trip.end_address,
        }

    @staticmethod
    def _trip_query(db, vin: str):
        return db.query(database.Trip).options(defer(database.Trip.route), defer(database.Trip.behaviours)).filter(database.Trip.vin == vin)

    def last_trip(self, db, vin: str) -> Optional[Dict[str, Any]]:
        latest = self._trip_query(db, vin).order_by(database.Trip.start_timestamp.desc()).first()
        return self.trip_record(latest) if latest else None

    def trips_after(self, db, vin: str, after: datetime.datetime) -> List[database.Trip]:
        """Trips that started after 'after' (naive UTC), oldest first."""
        return (
            self._trip_query(db, vin)
            .filter(database.Trip.start_timestamp > after)
            .order_by(database.Trip.start_timestamp.asc())
            .all()
        )

    @staticmethod
    def newest_start(db, vin: str) -> Optional[datetime.datetime]:
        latest = (
            db.query(database.Trip.start_timestamp)
            .filter(database.Trip.vin == vin)
            .order_by(database.Trip.start_timestamp.desc())
            .first()
        )
        return latest[0] if latest else None

    def rolling_summary(self, db, vin: str) -> Dict[str, Any]:
        today = time_utils.get_local_today(self.config_mgr)
        start = today - datetime.timedelta(days=SUMMARY_WINDOW_DAYS - 1)
        dataset = self.analytics.build_dataset(db, vin, start_date=start.isoformat(), end_date=today.isoformat())
        return dataset["summary"]

    def build(self, vin: str) -> Optional[Dict[str, Any]]:
        """Last trip and rolling summary in one DB session; None on failure (logged)."""
        db = database.SessionLocal()
        try:
            return {
                "last_trip": self.last_trip(db, vin),
                "summary": self.rolling_summary(db, vin),
                "window_days": SUMMARY_WINDOW_DAYS,
            }
        except Exception as e:
            _LOGGER.error(f"Failed to build MQTT trip insights for VIN {vin}: {e}", exc_info=True)
            return None
        finally:
            db.close()


class NewTripTracker:
    """Announces each newly recorded trip as an event, retrying until the broker confirms it.

    The newest announced trip start is stored per VIN in data/mqtt_state.json, so a restart does not
    announce old trips again. An event can repeat if its confirmation gets lost. The first run for a VIN
    only records the current newest trip.
    """

    def __init__(self, builder: Optional[InsightBuilder] = None, state_path: Optional[Path] = None):
        self.builder = builder or InsightBuilder()
        self._state_path_override = Path(state_path) if state_path else None
        self._lock = threading.Lock()  # Held while sending: scheduled and MQTT-triggered polls may overlap.

    @property
    def state_path(self) -> Path:
        return self._state_path_override or (config_module.DATA_DIR / STATE_FILENAME)

    def _load(self) -> Dict[str, Any]:
        try:
            if self.state_path.exists():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("announced_trip_start"), dict):
                    return data
        except Exception as e:
            _LOGGER.warning(f"Ignoring unreadable MQTT state file {self.state_path}: {e}")
        return {"announced_trip_start": {}}

    def _save(self, state: Dict[str, Any]) -> None:
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        except Exception as e:
            _LOGGER.error(f"Failed to write MQTT state to {self.state_path}: {e}", exc_info=True)

    def _message(self, trip: database.Trip, formatter: InsightFormatter) -> Optional[Dict[str, Any]]:
        """Event message of a trip; None (logged) if it cannot be built, so it never blocks later trips."""
        try:
            record = self.builder.trip_record(trip)
            if record is not None:
                return {"event_type": NEW_TRIP_EVENT_TYPE, "trip_id": trip.id, **formatter.trip(record)}
            _LOGGER.warning(f"Skipping the event for trip {trip.id}: it has no usable data.")
        except Exception as e:
            _LOGGER.error(f"Skipping the event for trip {trip.id}: {e}", exc_info=True)
        return None

    def announce(self, vin: str, formatter: InsightFormatter, send: Callable[[Dict[str, Any]], bool]) -> int:
        """Sends an event for each trip not announced yet and returns how many were sent.

        Trips go out oldest first, at most MAX_EVENTS_PER_PUBLISH per call; the rest follow on the next
        call. 'send' returns whether the broker confirmed the message. The stored position moves only
        past confirmed trips, and sending stops at the first failure, so that trip is retried next time.
        """
        sent = 0
        with self._lock:
            db = database.SessionLocal()
            try:
                state = self._load()
                announced = state["announced_trip_start"]
                last_iso = announced.get(vin)
                if not last_iso:
                    newest = self.builder.newest_start(db, vin)
                    if newest is not None:
                        announced[vin] = newest.isoformat()
                        self._save(state)
                    return 0
                trips = self.builder.trips_after(db, vin, datetime.datetime.fromisoformat(last_iso))
                if len(trips) > MAX_EVENTS_PER_PUBLISH:
                    _LOGGER.info(
                        f"{len(trips)} new trips for VIN {vin}; announcing the oldest {MAX_EVENTS_PER_PUBLISH} now."
                    )
                for trip in trips[:MAX_EVENTS_PER_PUBLISH]:
                    message = self._message(trip, formatter)
                    if message is not None:
                        if not send(message):
                            _LOGGER.warning(f"New-trip event for trip {trip.id} not confirmed; retrying next time.")
                            break
                        sent += 1
                    announced[vin] = trip.start_timestamp.isoformat()
                    self._save(state)
            except Exception as e:
                _LOGGER.error(f"Failed to announce new trips for VIN {vin}: {e}", exc_info=True)
            finally:
                db.close()
        return sent

    def skip_pending(self, vin: str) -> None:
        """Moves the position past all known trips without announcing them.

        Used while trip events are switched off, so switching them on again does not announce old trips.
        Does nothing for a VIN that never had trip events enabled.
        """
        with self._lock:
            state = self._load()
            self._advance(state, vin)

    @contextmanager
    def database_replacement(self) -> Iterator[None]:
        """Holds events back while the database is replaced, then skips the trips that came with the new one.

        Positions only move forward: with an older backup, trips that were announced before the import are
        fetched again and must stay silent, while really new ones start after the stored position anyway.
        """
        with self._lock:
            yield
            state = self._load()
            for vin in list(state["announced_trip_start"]):
                self._advance(state, vin)

    def _advance(self, state: Dict[str, Any], vin: str) -> None:
        """Moves a known VIN's position to its newest trip, never backwards. The caller holds the lock."""
        announced = state["announced_trip_start"]
        if not announced.get(vin):
            return
        db = database.SessionLocal()
        try:
            newest = self.builder.newest_start(db, vin)
            if newest is not None and newest > datetime.datetime.fromisoformat(announced[vin]):
                announced[vin] = newest.isoformat()
                self._save(state)
        except Exception as e:
            _LOGGER.error(f"Failed to skip new trips for VIN {vin}: {e}", exc_info=True)
        finally:
            db.close()
