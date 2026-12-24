import datetime
import logging
import math
from typing import Any, Dict, List, Optional, Tuple

from . import time_utils
from .trip_analyzer import RouteMetricsCalculator

_LOGGER = logging.getLogger(__name__)


def _finite_coords(point: Any) -> Optional[Tuple[float, float]]:
    """Extracts a finite (lat, lon) pair from a dict-like point, or None."""
    if not isinstance(point, dict):
        return None
    raw_lat, raw_lon = point.get("lat"), point.get("lon")
    if (
        raw_lat is None
        or raw_lon is None
        or isinstance(raw_lat, bool)
        or isinstance(raw_lon, bool)
    ):
        return None
    try:
        lat, lon = float(raw_lat), float(raw_lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    return lat, lon


class BehaviourLocator:
    """Resolves map coordinates for Toyota driving-behaviour events on a trip.

    Toyota's trip payload attaches GPS coordinates (``lat``/``lon``) directly to
    behaviour events—or, in some schemas, an ``indexInPoints`` pointer into ``route``.
    Exact coordinates are always preferred. Only when an event carries a timestamp
    without coordinates or a valid route index (e.g. stripped by an older parser) do
    we fall back to interpolating along the GPS route by elapsed-time share and mark
    ``estimated=True``.
    """

    def __init__(self, route: Optional[List[Dict]]):
        self._raw_route = route if isinstance(route, list) else []
        self._points: List[Tuple[float, float]] = [
            coords for p in self._raw_route if (coords := _finite_coords(p)) is not None
        ]
        self._cumulative_km = [0.0]
        for (lat1, lon1), (lat2, lon2) in zip(self._points, self._points[1:]):
            step_km = RouteMetricsCalculator._haversine(lat1, lon1, lat2, lon2)
            self._cumulative_km.append(self._cumulative_km[-1] + step_km)

    def _position_at_fraction(self, fraction: float) -> Tuple[float, float]:
        target_km = fraction * self._cumulative_km[-1]
        for index in range(1, len(self._points)):
            if self._cumulative_km[index] >= target_km:
                segment_km = self._cumulative_km[index] - self._cumulative_km[index - 1]
                ratio = (target_km - self._cumulative_km[index - 1]) / segment_km if segment_km > 0 else 0.0
                (lat1, lon1), (lat2, lon2) = self._points[index - 1], self._points[index]
                return lat1 + (lat2 - lat1) * ratio, lon1 + (lon2 - lon1) * ratio
        return self._points[-1]

    def _coords_from_route_index(self, behaviour: Dict) -> Optional[Tuple[float, float]]:
        raw_idx = (
            behaviour.get("index_in_points")
            if behaviour.get("index_in_points") is not None
            else behaviour.get("indexInPoints")
        )
        if raw_idx is None or isinstance(raw_idx, bool):
            return None
        try:
            idx = int(raw_idx)
        except (TypeError, ValueError):
            return None
        if 0 <= idx < len(self._raw_route):
            return _finite_coords(self._raw_route[idx])
        return None

    def _resolve_position(
        self,
        behaviour: Dict,
        ts: Optional[datetime.datetime],
        start_ts: Optional[datetime.datetime],
        trip_seconds: float,
    ) -> Optional[Tuple[float, float, bool]]:
        direct = _finite_coords(behaviour)
        if direct is not None:
            return direct[0], direct[1], False

        indexed = self._coords_from_route_index(behaviour)
        if indexed is not None:
            return indexed[0], indexed[1], False

        if ts is not None and len(self._points) >= 2 and start_ts is not None and trip_seconds > 0:
            fraction = min(max((ts - start_ts).total_seconds() / trip_seconds, 0.0), 1.0)
            lat, lon = self._position_at_fraction(fraction)
            return lat, lon, True

        return None

    def locate(
        self,
        behaviours: Optional[List[Dict]],
        start_ts: Optional[datetime.datetime],
        end_ts: Optional[datetime.datetime],
        config_mgr=None,
    ) -> Optional[List[Dict]]:
        """Returns positioned behaviour events, or None when behaviours were not recorded for the trip."""
        if behaviours is None:
            return None
        if not behaviours:
            return []

        trip_seconds = (
            (end_ts - start_ts).total_seconds()
            if start_ts is not None and end_ts is not None
            else 0.0
        )

        located = []
        for behaviour in behaviours:
            if not isinstance(behaviour, dict):
                continue
            raw_ts = behaviour.get("ts")
            if isinstance(raw_ts, datetime.datetime):
                ts = time_utils.convert_to_naive_utc(raw_ts)
            else:
                ts = time_utils.parse_iso_to_naive_utc(raw_ts)

            resolved = self._resolve_position(behaviour, ts, start_ts, trip_seconds)
            if resolved is None:
                _LOGGER.debug(f"Skipping unpositionable behaviour event: {behaviour}")
                continue

            lat, lon, estimated = resolved
            item: Dict[str, Any] = {
                "lat": lat,
                "lon": lon,
                "estimated": estimated,
                "ts": time_utils.to_local_iso(ts, config_mgr) if ts is not None else None,
                "type": behaviour.get("type"),
                "params": behaviour.get("params") or [],
            }
            if isinstance(behaviour.get("good"), bool):
                item["good"] = behaviour["good"]
            located.append(item)
        return located
