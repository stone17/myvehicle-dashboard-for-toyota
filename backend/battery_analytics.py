"""Battery use per trip, charging sessions and the battery history, derived from the stored readings."""

import datetime
import logging
import math
from bisect import bisect_right
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import database, time_utils
from .config import config_manager
from .vehicle_parser import is_charging

_LOGGER = logging.getLogger(__name__)

CHARGE_COMPLETE = "chargecomplete"
# Clock difference allowed between a trip and the readings before and after it.
TRIP_TOLERANCE = datetime.timedelta(minutes=3)
# A car plugged in right before departure or right after arrival has not gained a noticeable charge yet.
PLUG_IN_GRACE = datetime.timedelta(minutes=5)
# Toyota truncates the odometer to whole km; a larger gap means a trip is missing.
ODOMETER_TOLERANCE_KM = 2.0
ODOMETER_TOLERANCE_SHARE = 0.20
PARKED_ODOMETER_KM = 0.5
FULL_SOC_PCT = 99.0
# The level of a parked car can bounce by 1 % without charging; without a charging status, only more counts.
MIN_UNMARKED_RISE_PCT = 2.0
# Longest gap between an unplugged parked reading and a single post-charge reading whose duration is still reported.
MAX_UNPLUGGED_SESSION_GAP = datetime.timedelta(hours=2)
# The electric range is only extrapolated to a full battery from at least this much use.
MIN_RANGE_SAMPLE_PCT = 5.0

# Battery values of a trip; None unless the readings before and after it allow an exact match.
BATTERY_TRIP_DEFAULTS: Dict[str, Optional[float]] = {
    "battery_start_pct": None,
    "battery_end_pct": None,
    "battery_used_pct": None,
    "battery_consumption_pct_100km": None,
    "battery_kwh": None,
    "battery_consumption_kwh_100km": None,
}
# The ones that can be sorted by, charted per trip and exported.
BATTERY_TRIP_METRICS = (
    "battery_used_pct",
    "battery_consumption_pct_100km",
    "battery_kwh",
    "battery_consumption_kwh_100km",
)


def is_charge_complete(charging_status: Optional[str]) -> bool:
    return (charging_status or "").strip().lower() == CHARGE_COMPLETE


def is_pure_ev(fuel_consumption_l_100km: Optional[float]) -> bool:
    return not fuel_consumption_l_100km or fuel_consumption_l_100km <= 0


def _mean(values: Iterable[Optional[float]], digits: int = 1) -> Optional[float]:
    known = [v for v in values if v is not None]
    return round(sum(known) / len(known), digits) if known else None


def _total(values: Iterable[Optional[float]], digits: int) -> Optional[float]:
    known = [v for v in values if v is not None]
    return round(sum(known), digits) if known else None


def _difference(end: Optional[float], start: Optional[float]) -> Optional[float]:
    return None if end is None or start is None else round(end - start, 1)


def summarize_usage(records: Iterable[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    """Totals and distance-weighted rates of the records (trips or intervals) with a known battery use.

    Rates only count the distance whose battery use is known, so unmatched trips never dilute them.
    """
    matched = [r for r in records if r.get("battery_used_pct") is not None and (r.get("distance_km") or 0) > 0]
    charged = [r for r in matched if r.get("battery_kwh") is not None]

    def rate(rows: List[Dict[str, Any]], key: str) -> Optional[float]:
        return round(sum(r[key] for r in rows) / sum(r["distance_km"] for r in rows) * 100.0, 2) if rows else None

    return {
        "battery_used_pct": _total((r["battery_used_pct"] for r in matched), 2),
        "battery_kwh": _total((r["battery_kwh"] for r in charged), 4),
        "battery_consumption_pct_100km": rate(matched, "battery_used_pct"),
        "battery_consumption_kwh_100km": rate(charged, "battery_kwh"),
        "battery_matched_distance_km": round(sum(r["distance_km"] for r in matched), 3),
        "battery_kwh_distance_km": round(sum(r["distance_km"] for r in charged), 3),
    }


@dataclass
class BatteryMatches:
    """Battery use of trips; intervals hold the use of several trips on one day that cannot be told apart."""

    by_trip: Dict[int, Dict[str, Optional[float]]] = field(default_factory=dict)
    intervals: List[Dict[str, Any]] = field(default_factory=list)

    def fields(self, trip_id: int) -> Dict[str, Optional[float]]:
        return self.by_trip.get(trip_id, BATTERY_TRIP_DEFAULTS)


class BatteryConfig:
    """Battery capacity per vehicle from the configuration."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr

    def capacity_kwh(self, vin: str) -> Optional[float]:
        vehicles = (self.config_mgr.settings.get("battery") or {}).get("vehicles") or {}
        value = (vehicles.get(vin) or {}).get("capacity_kwh")
        if value is None:
            return None
        try:
            capacity = float(value)
        except (TypeError, ValueError) as err:
            _LOGGER.warning(f"Ignoring invalid battery capacity '{value}' of {vin}: {err}")
            return None
        return capacity if math.isfinite(capacity) and capacity > 0 else None


class TripBatteryMatcher:
    """Attributes the battery level difference between two consecutive readings to the trips in between."""

    READING_COLUMNS = ("id", "timestamp", "odometer", "battery_level", "charging_status")
    TRIP_COLUMNS = ("id", "start_timestamp", "end_timestamp", "distance_km", "fuel_consumption_l_100km")

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr
        self.battery_config = BatteryConfig(config_mgr)

    def match(self, db: Session, trips: Iterable[Any]) -> BatteryMatches:
        """Matches trips (rows with id, vin, start_timestamp and end_timestamp), e.g. those passing the filters."""
        by_vin: Dict[str, List[Any]] = {}
        for trip in trips:
            if trip.start_timestamp:
                by_vin.setdefault(trip.vin, []).append(trip)

        matches = BatteryMatches()
        for vin, selected in by_vin.items():
            readings = self._load_readings(db, vin, selected)
            if len(readings) >= 2:
                self._match_vehicle(matches, vin, {t.id for t in selected}, readings, self._load_trips(db, vin, readings))
        return matches

    @staticmethod
    def _end(trip: Any) -> datetime.datetime:
        return trip.end_timestamp or trip.start_timestamp

    def _load_readings(self, db: Session, vin: str, trips: List[Any]) -> List[Any]:
        """Readings around the trips, including the last one before the first and the first one after the last trip."""
        reading = database.VehicleReading
        first_start = min(t.start_timestamp for t in trips)
        last_end = max(self._end(t) for t in trips)
        base = db.query(*(getattr(reading, name) for name in self.READING_COLUMNS)).filter(
            reading.vin == vin, reading.battery_level.is_not(None), reading.timestamp.is_not(None)
        )
        before = base.filter(reading.timestamp <= first_start).order_by(reading.timestamp.desc()).first()
        after = base.filter(reading.timestamp >= last_end).order_by(reading.timestamp.asc()).first()
        if before:
            base = base.filter(reading.timestamp >= before.timestamp)
        if after:
            base = base.filter(reading.timestamp <= after.timestamp)
        return base.order_by(reading.timestamp.asc(), reading.id.asc()).all()

    def _load_trips(self, db: Session, vin: str, readings: List[Any]) -> List[Any]:
        """Every trip in the span of the readings: a filtered-out trip used the battery as well."""
        trip = database.Trip
        return (
            db.query(*(getattr(trip, name) for name in self.TRIP_COLUMNS))
            .filter(
                trip.vin == vin,
                trip.start_timestamp <= readings[-1].timestamp + TRIP_TOLERANCE,
                func.coalesce(trip.end_timestamp, trip.start_timestamp) >= readings[0].timestamp - TRIP_TOLERANCE,
            )
            .order_by(trip.start_timestamp.asc(), trip.id.asc())
            .all()
        )

    def _assign_trips(self, readings: List[Any], trips: List[Any]) -> Tuple[Dict[int, List[Any]], set]:
        """Trips per interval (index of its first reading), and the intervals a trip only partly falls into."""
        times = [r.timestamp for r in readings]
        assigned: Dict[int, List[Any]] = {}
        split: set = set()
        for trip in trips:
            start, end = trip.start_timestamp, self._end(trip)
            first = max(0, bisect_right(times, start - TRIP_TOLERANCE) - 1)
            last = min(len(times) - 2, bisect_right(times, end + TRIP_TOLERANCE) - 1)
            touched = range(first, last + 1)
            fitting = [
                i for i in touched if times[i] - TRIP_TOLERANCE <= start and end <= times[i + 1] + TRIP_TOLERANCE
            ]
            if not fitting:
                split.update(i for i in touched if times[i] < end and start < times[i + 1])
                continue
            middle = start + (end - start) / 2
            index = next((i for i in fitting if times[i] <= middle < times[i + 1]), fitting[0])
            assigned.setdefault(index, []).append(trip)
        return assigned, split

    def _is_charge_tainted(self, before: Any, after: Any, trips: List[Any]) -> bool:
        """Whether the car may have charged between a reading and the trips, which would hide battery use."""
        if is_charging(before.charging_status):
            if min(t.start_timestamp for t in trips) - before.timestamp > PLUG_IN_GRACE:
                return True
        if is_charging(after.charging_status) or is_charge_complete(after.charging_status):
            return after.timestamp - max(self._end(t) for t in trips) > PLUG_IN_GRACE
        return False

    @staticmethod
    def _odometer_agrees(before: Any, after: Any, distance_km: float) -> bool:
        if before.odometer is None or after.odometer is None:
            return True
        driven = after.odometer - before.odometer
        tolerance = max(ODOMETER_TOLERANCE_KM, ODOMETER_TOLERANCE_SHARE * distance_km)
        return driven >= 0 and abs(driven - distance_km) <= tolerance

    def _match_vehicle(
        self, matches: BatteryMatches, vin: str, selected_ids: set, readings: List[Any], trips: List[Any]
    ) -> None:
        capacity = self.battery_config.capacity_kwh(vin)
        assigned, split = self._assign_trips(readings, trips)
        for index, interval_trips in assigned.items():
            before, after = readings[index], readings[index + 1]
            used_pct = float(before.battery_level) - float(after.battery_level)
            distance = sum(t.distance_km or 0.0 for t in interval_trips)
            if (
                index in split
                or used_pct < 0
                or distance <= 0
                or not self._odometer_agrees(before, after, distance)
                or self._is_charge_tainted(before, after, interval_trips)
            ):
                continue

            kwh = round(used_pct / 100.0 * capacity, 4) if capacity else None
            if len(interval_trips) == 1:
                trip_id = interval_trips[0].id
                if trip_id in selected_ids:
                    matches.by_trip[trip_id] = {
                        "battery_start_pct": round(float(before.battery_level), 1),
                        "battery_end_pct": round(float(after.battery_level), 1),
                        "battery_used_pct": round(used_pct, 2),
                        "battery_consumption_pct_100km": round(used_pct / distance * 100.0, 2),
                        "battery_kwh": kwh,
                        "battery_consumption_kwh_100km": (
                            round(kwh / distance * 100.0, 2) if kwh is not None else None
                        ),
                    }
                continue

            # Which trip used how much is unknown, so only the sum is reported, for the day they share.
            days = {
                time_utils.convert_utc_to_local_aware(t.start_timestamp, self.config_mgr).date()
                for t in interval_trips
            }
            if len(days) == 1 and all(t.id in selected_ids for t in interval_trips):
                matches.intervals.append(
                    {
                        "date": days.pop().isoformat(),
                        "vin": vin,
                        "distance_km": distance,
                        "battery_used_pct": round(used_pct, 2),
                        "battery_kwh": kwh,
                        "pure_ev": all(is_pure_ev(t.fuel_consumption_l_100km) for t in interval_trips),
                    }
                )


class ChargingSessionDetector:
    """Finds charging sessions in the readings of one vehicle, which must be in chronological order."""

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr

    def detect(self, readings: List[Any]) -> List[List[Any]]:
        """The readings of every session, from the last one before the charge to the end of it."""
        parked: List[Any] = []
        sessions: List[List[Any]] = []
        for reading in readings:
            if reading.battery_level is None:
                continue
            if parked and not self._same_place(parked[0], reading):
                sessions.extend(self._split_parked(parked))
                parked = []
            parked.append(reading)
        sessions.extend(self._split_parked(parked))
        return sessions

    @staticmethod
    def _same_place(first: Any, reading: Any) -> bool:
        if first.odometer is None or reading.odometer is None:
            return True
        return abs(reading.odometer - first.odometer) <= PARKED_ODOMETER_KM

    @staticmethod
    def _split_parked(parked: List[Any]) -> List[List[Any]]:
        """Sessions among the readings of a car that did not move."""
        sessions: List[List[Any]] = []
        current: List[Any] = []
        previous = None
        for reading in parked:
            charging = bool(is_charging(reading.charging_status))
            rise = reading.battery_level - previous.battery_level if previous is not None else 0.0
            if charging or (rise > 0 if current else rise >= MIN_UNMARKED_RISE_PCT):
                if not current:
                    # The charge began after the previous reading if the level was lower or the car plugged in then.
                    plugged = previous is not None and (previous.charging_status or "").lower().startswith("plug")
                    current = [previous] if rise > 0 or (plugged and rise == 0) else []
                    sessions.append(current)
                current.append(reading)
            elif (
                current
                and is_charge_complete(reading.charging_status)
                and not is_charge_complete(current[-1].charging_status)
            ):
                current.append(reading)
            else:
                current = []
            previous = reading
        return sessions

    @staticmethod
    def _is_plugged_or_charging(reading: Any) -> bool:
        return bool(is_charging(reading.charging_status)) or (
            reading.charging_status or ""
        ).strip().lower().startswith("plug")

    @classmethod
    def session_bounds(
        cls, rows: List[Any]
    ) -> Tuple[datetime.datetime, datetime.datetime, Optional[int]]:
        """(start_timestamp, end_timestamp, duration_minutes) of a session.

        When rows[0] is an earlier unplugged parked reading (no unchanged polls were stored before plug-in),
        its battery_level is the true pre-charge level, while plug-in time is back-projected from the
        observed charging rate (or omitted when a single post-charge poll followed a multi-hour idle gap).
        """
        first, last = rows[0], rows[-1]
        if cls._is_plugged_or_charging(first) or len(rows) < 2:
            return first.timestamp, last.timestamp, round((last.timestamp - first.timestamp).total_seconds() / 60.0)

        first_active = rows[1]
        ref = next(
            (
                r
                for r in rows[2:]
                if r.battery_level > first_active.battery_level and r.timestamp > first_active.timestamp
            ),
            None,
        )
        if ref is not None:
            rate = (ref.battery_level - first_active.battery_level) / (
                ref.timestamp - first_active.timestamp
            ).total_seconds()
            lead_sec = max(0.0, (first_active.battery_level - first.battery_level) / rate)
            start_dt = max(
                first.timestamp,
                first_active.timestamp - datetime.timedelta(seconds=round(lead_sec)),
            )
            return start_dt, last.timestamp, round((last.timestamp - start_dt).total_seconds() / 60.0)

        if first_active.timestamp - first.timestamp <= MAX_UNPLUGGED_SESSION_GAP:
            return first.timestamp, last.timestamp, round((last.timestamp - first.timestamp).total_seconds() / 60.0)
        return first_active.timestamp, last.timestamp, None

    def describe(self, rows: List[Any], capacity_kwh: Optional[float], latest_id: int) -> Dict[str, Any]:
        first, last = rows[0], rows[-1]
        start_dt, end_dt, duration_minutes = self.session_bounds(rows)
        start_soc, end_soc = float(first.battery_level), float(last.battery_level)
        added_soc = max(0.0, end_soc - start_soc)
        if end_soc >= FULL_SOC_PCT or any(is_charge_complete(r.charging_status) for r in rows[1:]):
            status = "completed"
        elif is_charging(last.charging_status) and last.id == latest_id:
            status = "charging"
        else:
            status = "unplugged"
        return {
            "vin": last.vin,
            "start_timestamp": time_utils.to_local_iso(start_dt, self.config_mgr),
            "end_timestamp": time_utils.to_local_iso(end_dt, self.config_mgr),
            "duration_minutes": duration_minutes,
            "start_soc_pct": round(start_soc, 1),
            "end_soc_pct": round(end_soc, 1),
            "added_soc_pct": round(added_soc, 1),
            "start_range_km": first.battery_range,
            "end_range_km": last.battery_range,
            "added_range_km": _difference(last.battery_range, first.battery_range),
            "added_kwh": round(added_soc / 100.0 * capacity_kwh, 2) if capacity_kwh else None,
            "status": status,
        }


class BatteryAnalyticsService:
    """Battery level history and charging sessions of one or all vehicles."""

    READING_COLUMNS = (
        "id", "vin", "timestamp", "odometer", "battery_level", "battery_range", "charging_status",
    )

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr
        self.battery_config = BatteryConfig(config_mgr)
        self.detector = ChargingSessionDetector(config_mgr)

    def build(
        self,
        db: Session,
        vin: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        cached_vehicles: Iterable[Dict[str, Any]] = (),
    ) -> Dict[str, Any]:
        """Readings and sessions in the date range (local days); raises ValueError for invalid dates."""
        start, end = database.db_manager.local_day_bounds(start_date, end_date, self.config_mgr)
        by_vin = self._load_readings(db, vin)

        def in_range(first: datetime.datetime, last: datetime.datetime) -> bool:
            return (start is None or last >= start) and (end is None or first <= end)

        readings, charges = [], []
        for rows in by_vin.values():
            readings.extend(r for r in rows if r.battery_level is not None and in_range(r.timestamp, r.timestamp))
            for session_rows in self.detector.detect(rows):
                start_dt, end_dt, _ = self.detector.session_bounds(session_rows)
                if in_range(start_dt, end_dt):
                    charges.append((start_dt, session_rows))
        readings.sort(key=lambda r: (r.timestamp, r.id))
        charges.sort(key=lambda item: (item[0], item[1][0].id), reverse=True)
        sessions = [
            self.detector.describe(rows, self.battery_config.capacity_kwh(rows[0].vin), by_vin[rows[0].vin][-1].id)
            for _, rows in charges
        ]

        live = [v for v in cached_vehicles if vin in ("all", v.get("vin"))]
        vins = set(by_vin) if vin == "all" else {vin}
        return {
            "vin": vin,
            "has_battery_data": any(r.battery_level is not None for rows in by_vin.values() for r in rows)
            or any((v.get("dashboard") or {}).get("battery_level") is not None for v in live),
            "capacity_kwh": None if vin == "all" else self.battery_config.capacity_kwh(vin),
            "any_capacity_configured": any(self.battery_config.capacity_kwh(v) for v in vins),
            "readings": [self._reading_dict(r) for r in readings],
            "sessions": sessions,
            "charging_summary": self._summarize(sessions),
        }

    def _load_readings(self, db: Session, vin: str) -> Dict[str, List[Any]]:
        reading = database.VehicleReading
        query = db.query(*(getattr(reading, name) for name in self.READING_COLUMNS)).filter(
            reading.timestamp.is_not(None)
        )
        if vin != "all":
            query = query.filter(reading.vin == vin)
        by_vin: Dict[str, List[Any]] = {}
        for row in query.order_by(reading.timestamp.asc(), reading.id.asc()):
            by_vin.setdefault(row.vin, []).append(row)
        return by_vin

    def _reading_dict(self, reading: Any) -> Dict[str, Any]:
        return {
            "vin": reading.vin,
            "timestamp": time_utils.to_local_iso(reading.timestamp, self.config_mgr),
            "odometer": reading.odometer,
            "battery_level": reading.battery_level,
            "battery_range": reading.battery_range,
            "charging_status": reading.charging_status,
            "is_charging": bool(is_charging(reading.charging_status)),
        }

    @staticmethod
    def _summarize(sessions: List[Dict[str, Any]]) -> Dict[str, Any]:
        def values(key: str) -> List[Optional[float]]:
            return [s[key] for s in sessions]

        return {
            "session_count": len(sessions),
            "total_added_soc_pct": round(sum(values("added_soc_pct")), 1),
            "total_added_kwh": _total(values("added_kwh"), 2),
            "avg_added_soc_pct": _mean(values("added_soc_pct")),
            "avg_added_kwh": _mean(values("added_kwh"), 2),
            "avg_start_soc_pct": _mean(values("start_soc_pct")),
            "avg_end_soc_pct": _mean(values("end_soc_pct")),
        }

    def daily_levels(self, db: Session, vin: str, since: datetime.datetime) -> Dict[str, Dict[str, Optional[float]]]:
        """Average battery level and electric range of every local day with readings."""
        reading = database.VehicleReading
        query = db.query(reading.timestamp, reading.battery_level, reading.battery_range).filter(
            reading.timestamp >= since, reading.battery_level.is_not(None)
        )
        if vin != "all":
            query = query.filter(reading.vin == vin)
        by_day: Dict[str, List[Any]] = {}
        for row in query:
            day = time_utils.convert_utc_to_local_aware(row.timestamp, self.config_mgr).date().isoformat()
            by_day.setdefault(day, []).append(row)
        return {
            day: {
                "battery_level": _mean(r.battery_level for r in rows),
                "battery_range": _mean(r.battery_range for r in rows),
            }
            for day, rows in by_day.items()
        }
