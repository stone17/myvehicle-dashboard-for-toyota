"""Groups trips that share the same start and stop place, so repeated trips can be compared."""

import heapq
import logging
import math
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from . import database, time_utils
from .analytics import AnalyticsService
from .battery_analytics import BatteryMatches, summarize_usage
from .config import config_manager

_LOGGER = logging.getLogger(__name__)

# C-struct-like limits of the place radius (metres).
PLACE_RADIUS_M: Dict[str, float] = {"default": 100.0, "min": 10.0, "max": 5000.0}
METERS_PER_DEGREE = 111195.0
# Endpoints closer than radius / SNAP_DIVISOR are treated as one point; this bounds the neighbour search.
SNAP_DIVISOR = 10
# A route needs at least two trips to be comparable.
MIN_ROUTE_TRIPS = 2
# Driven tracks for the map: newest trips only, simplified to this deviation.
MAX_TRACKS = 200
TRACK_TOLERANCE_M = 10.0
# Address values written while geocoding is pending or after it failed.
ADDRESS_PLACEHOLDERS = {None, "", "Unavailable", database.Trip.GEOCODING_PLACEHOLDER}

LatLon = Tuple[float, float]
Cell = Tuple[int, int]


class PlaceClusterer:
    """Assigns GPS points to places: the busiest spot claims every free point within the radius, then the next.

    Growing places from their densest spot keeps usual parking positions in one place, and unlike
    chaining neighbours a place can never become larger than the radius around its centre.
    """

    def __init__(self, radius_m: float = PLACE_RADIUS_M["default"]):
        self.radius_m = radius_m

    def _grid_steps(self, points: List[LatLon], size_m: float) -> Tuple[float, float]:
        """Cell size in degrees; cells are at least size_m wide at every latitude in use."""
        max_abs_lat = max(abs(lat) for lat, _ in points)
        lat_step = size_m / METERS_PER_DEGREE
        return lat_step, lat_step / max(0.01, math.cos(math.radians(max_abs_lat)))

    @staticmethod
    def _cell(point: LatLon, steps: Tuple[float, float]) -> Cell:
        return math.floor(point[0] / steps[0]), math.floor(point[1] / steps[1])

    def _snap(self, points: List[LatLon]) -> Tuple[List[LatLon], List[List[int]]]:
        """Merges nearly identical points; returns the merged positions and their point indices."""
        steps = self._grid_steps(points, self.radius_m / SNAP_DIVISOR)
        members_by_cell: Dict[Cell, List[int]] = {}
        for index, point in enumerate(points):
            members_by_cell.setdefault(self._cell(point, steps), []).append(index)
        members = list(members_by_cell.values())
        nodes = [
            (sum(points[i][0] for i in group) / len(group), sum(points[i][1] for i in group) / len(group))
            for group in members
        ]
        return nodes, members

    def _neighbours(self, nodes: List[LatLon]) -> List[Dict[int, float]]:
        """Nodes within the radius of each node (including itself), weighted 1 at its position to 0 at the edge."""
        steps = self._grid_steps(nodes, self.radius_m)
        grid: Dict[Cell, List[int]] = {}
        for index, node in enumerate(nodes):
            grid.setdefault(self._cell(node, steps), []).append(index)

        limit = self.radius_m**2
        result: List[Dict[int, float]] = []
        for lat, lon in nodes:
            row, col = self._cell((lat, lon), steps)
            lon_scale = METERS_PER_DEGREE * math.cos(math.radians(lat))
            weights: Dict[int, float] = {}
            for cell in ((row + d_row, col + d_col) for d_row in (-1, 0, 1) for d_col in (-1, 0, 1)):
                for other in grid.get(cell, ()):
                    north = (nodes[other][0] - lat) * METERS_PER_DEGREE
                    east = (nodes[other][1] - lon) * lon_scale
                    distance_squared = north * north + east * east
                    if distance_squared <= limit:
                        weights[other] = 1.0 - distance_squared / limit
            result.append(weights)
        return result

    def cluster(self, points: List[LatLon]) -> Tuple[List[int], List[LatLon]]:
        """Returns the place index of every point and the centre of every place."""
        if not points:
            return [], []
        nodes, members = self._snap(points)
        neighbours = self._neighbours(nodes)
        place_of_node: List[Optional[int]] = [None] * len(nodes)
        centers: List[LatLon] = []

        def density(node: int) -> float:
            """Unassigned points around the node; near ones count more, so places centre on the busiest spot."""
            return sum(len(members[n]) * weight for n, weight in neighbours[node].items() if place_of_node[n] is None)

        # Densities only ever shrink, so a stale heap entry is re-queued with its current value.
        heap = [(-density(node), node) for node in range(len(nodes))]
        heapq.heapify(heap)
        while heap:
            queued, node = heapq.heappop(heap)
            if place_of_node[node] is not None:
                continue
            current = density(node)
            if current < -queued:
                heapq.heappush(heap, (-current, node))
                continue
            for other in neighbours[node]:
                if place_of_node[other] is None:
                    place_of_node[other] = len(centers)
            centers.append(nodes[node])

        assignments = [0] * len(points)
        for node, group in enumerate(members):
            for index in group:
                assignments[index] = place_of_node[node]
        return assignments, centers


class TrackSimplifier:
    """Drops track points that deviate less than the tolerance from the simplified line (Douglas-Peucker)."""

    def __init__(self, tolerance_m: float = TRACK_TOLERANCE_M):
        self.tolerance_m = tolerance_m

    @staticmethod
    def _parse(route: Any) -> List[LatLon]:
        if not isinstance(route, list):
            return []
        return [
            (float(p["lat"]), float(p["lon"]))
            for p in route
            if isinstance(p, dict) and p.get("lat") is not None and p.get("lon") is not None
        ]

    def simplify(self, route: Any) -> List[LatLon]:
        """Returns the simplified (lat, lon) track of a stored trip route; empty without GPS points."""
        points = self._parse(route)
        if len(points) < 2:
            return []
        lon_scale = METERS_PER_DEGREE * math.cos(math.radians(points[0][0]))
        flat = [(lat * METERS_PER_DEGREE, lon * lon_scale) for lat, lon in points]
        keep = {0, len(points) - 1}
        stack = [(0, len(points) - 1)]
        while stack:
            first, last = stack.pop()
            farthest, deviation = None, self.tolerance_m
            for index in range(first + 1, last):
                distance = self._segment_distance(flat[index], flat[first], flat[last])
                if distance > deviation:
                    farthest, deviation = index, distance
            if farthest is not None:
                keep.add(farthest)
                stack += [(first, farthest), (farthest, last)]
        return [(round(points[i][0], 5), round(points[i][1], 5)) for i in sorted(keep)]

    @staticmethod
    def _segment_distance(point: LatLon, start: LatLon, end: LatLon) -> float:
        d_north, d_east = end[0] - start[0], end[1] - start[1]
        length_squared = d_north * d_north + d_east * d_east
        share = 0.0
        if length_squared > 0:
            share = ((point[0] - start[0]) * d_north + (point[1] - start[1]) * d_east) / length_squared
            share = max(0.0, min(1.0, share))
        return math.hypot(point[0] - start[0] - share * d_north, point[1] - start[1] - share * d_east)


@dataclass
class TripRoute:
    """Trips between two places; reversed_ids holds the trips driven from end_place to start_place."""

    start_place: int
    end_place: int
    trips: List[Any] = field(default_factory=list)
    reversed_ids: Set[int] = field(default_factory=set)

    @property
    def trip_id(self) -> int:
        """The trip that identifies the route in the API (place numbers change with the radius)."""
        return min(trip.id for trip in self.trips)


@dataclass
class RouteIndex:
    """All located trips of a vehicle grouped by route."""

    routes: List[TripRoute]
    centers: List[LatLon]
    addresses: List[Counter]
    unlocated_count: int

    def route_of(self, trip_id: Optional[int]) -> Optional[TripRoute]:
        if trip_id is None:
            return None
        return next((r for r in self.routes if any(t.id == trip_id for t in r.trips)), None)

    def place(self, index: int) -> Dict[str, Any]:
        lat, lon = self.centers[index]
        names = self.addresses[index].most_common(1)
        return {
            "id": index,
            "label": names[0][0] if names else f"{lat:.5f}, {lon:.5f}",
            "lat": round(lat, 6),
            "lon": round(lon, 6),
        }


class TripRouteService:
    """Finds repeated routes and returns their trips for comparison."""

    ROUTE_COLUMNS = (
        "id", "vin", "start_timestamp", "end_timestamp", "start_lat", "start_lon", "end_lat", "end_lon",
        "start_address", "end_address", "distance_km", "fuel_consumption_l_100km",
    )

    def __init__(self, config_mgr=config_manager):
        self.config_mgr = config_mgr
        self.analytics = AnalyticsService(config_mgr=config_mgr)

    def _build_index(self, db: Session, vin: str, radius_m: float, both_directions: bool) -> RouteIndex:
        """Groups every trip of the vehicle: places never depend on the page filters."""
        query = db.query(*(getattr(database.Trip, name) for name in self.ROUTE_COLUMNS))
        rows = database.db_manager.apply_trip_filters(query, vin=vin, config_mgr=self.config_mgr)
        rows = rows.order_by(database.Trip.start_timestamp, database.Trip.id).all()
        located = [r for r in rows if None not in (r.start_lat, r.start_lon, r.end_lat, r.end_lon)]

        points = [(r.start_lat, r.start_lon) for r in located] + [(r.end_lat, r.end_lon) for r in located]
        assignments, centers = PlaceClusterer(radius_m).cluster(points)
        addresses = [Counter() for _ in centers]
        by_pair: Dict[Tuple[int, int], List[Any]] = {}
        for row, start, end in zip(located, assignments, assignments[len(located):]):
            by_pair.setdefault((start, end), []).append(row)
            for place, address in ((start, row.start_address), (end, row.end_address)):
                if address not in ADDRESS_PLACEHOLDERS:
                    addresses[place][address] += 1

        return RouteIndex(
            routes=self._merge_directions(by_pair) if both_directions else [
                TripRoute(start, end, trips) for (start, end), trips in by_pair.items()
            ],
            centers=centers,
            addresses=addresses,
            unlocated_count=len(rows) - len(located),
        )

    @staticmethod
    def _merge_directions(by_pair: Dict[Tuple[int, int], List[Any]]) -> List[TripRoute]:
        """Joins A→B and B→A; the direction driven more often (first driven on a tie) names the route."""
        routes: List[TripRoute] = []
        first_driven = {pair: order for order, pair in enumerate(by_pair)}
        for (start, end), trips in by_pair.items():
            opposite = by_pair.get((end, start), []) if start != end else []
            if len(opposite) > len(trips):
                continue
            if len(opposite) == len(trips) and first_driven[(end, start)] < first_driven[(start, end)]:
                continue
            routes.append(TripRoute(start, end, trips + opposite, {trip.id for trip in opposite}))
        return routes

    def _matching_ids(self, db: Session, vin: str, filters: Dict[str, Any]) -> Optional[Set[int]]:
        """Trip IDs passing the page filters, or None when no filter is set."""
        if all(
            value is None or (key in ("time_of_day", "drive_mode") and value == "all")
            for key, value in filters.items()
        ):
            return None
        query = self.analytics.build_filtered_query(db, vin, **filters)
        return {trip_id for (trip_id,) in query.with_entities(database.Trip.id)}

    def _match_battery(self, db: Session, routes: List[TripRoute]) -> BatteryMatches:
        return self.analytics.battery_matcher.match(db, (trip for route in routes for trip in route.trips))

    def _summarize(
        self, route: TripRoute, matching: Optional[Set[int]], battery: BatteryMatches
    ) -> Dict[str, Any]:
        trips = [t for t in route.trips if matching is None or t.id in matching]
        distances = [t.distance_km for t in trips if t.distance_km is not None]
        fueled = [t for t in trips if t.distance_km and t.fuel_consumption_l_100km is not None]
        fueled_km = sum(t.distance_km for t in fueled)
        usage = summarize_usage({"distance_km": t.distance_km, **battery.fields(t.id)} for t in trips)
        starts = [t.start_timestamp for t in trips if t.start_timestamp]
        return {
            "trip_id": route.trip_id,
            "start_place": route.start_place,
            "end_place": route.end_place,
            "trip_count": len(trips),
            "total_count": len(route.trips),
            "reverse_count": sum(1 for t in trips if t.id in route.reversed_ids),
            "average_distance_km": round(sum(distances) / len(distances), 3) if distances else None,
            "fuel_consumption_l_100km": (
                round(sum(t.distance_km * t.fuel_consumption_l_100km for t in fueled) / fueled_km, 2)
                if fueled_km > 0
                else None
            ),
            "battery_consumption_kwh_100km": usage["battery_consumption_kwh_100km"],
            "battery_consumption_pct_100km": usage["battery_consumption_pct_100km"],
            "first_trip": time_utils.to_local_iso(min(starts), self.config_mgr) if starts else None,
            "last_trip": time_utils.to_local_iso(max(starts), self.config_mgr) if starts else None,
        }

    @staticmethod
    def _trip_ids(route: TripRoute, matching: Optional[Set[int]]) -> Set[int]:
        return {t.id for t in route.trips if matching is None or t.id in matching}

    def list_routes(
        self,
        db: Session,
        vin: str,
        radius_m: float = PLACE_RADIUS_M["default"],
        both_directions: bool = True,
        selected_trip_id: Optional[int] = None,
        **filters: Any,
    ) -> Dict[str, Any]:
        """Lists every route driven at least twice, most driven first.

        trip_count honours the filters while total_count is all-time. selected_route resolves
        selected_trip_id to the route that contains it (None when it is not in the list).
        """
        matching = self._matching_ids(db, vin, filters)
        index = self._build_index(db, vin, radius_m, both_directions)
        repeated = [r for r in index.routes if len(r.trips) >= MIN_ROUTE_TRIPS]
        battery = self._match_battery(db, repeated)
        summaries = [s for s in (self._summarize(r, matching, battery) for r in repeated) if s["trip_count"] > 0]
        summaries.sort(key=lambda s: (s["trip_count"], s["total_count"], s["last_trip"] or ""), reverse=True)

        selected = index.route_of(selected_trip_id)
        selected_id = selected.trip_id if selected else None
        place_ids = {s[key] for s in summaries for key in ("start_place", "end_place")}
        return {
            "vin": vin,
            "radius_m": radius_m,
            "both_directions": both_directions,
            "places": [index.place(place_id) for place_id in sorted(place_ids)],
            "routes": summaries,
            "selected_route": selected_id if any(s["trip_id"] == selected_id for s in summaries) else None,
            "single_trip_count": len(index.routes) - len(repeated),
            "unlocated_count": index.unlocated_count,
        }

    def get_route(
        self,
        db: Session,
        vin: str,
        trip_id: int,
        radius_m: float = PLACE_RADIUS_M["default"],
        both_directions: bool = True,
        **filters: Any,
    ) -> Optional[Dict[str, Any]]:
        """Returns the analytics records of all trips on the same route as trip_id, or None if unknown."""
        matching = self._matching_ids(db, vin, filters)
        index = self._build_index(db, vin, radius_m, both_directions)
        route = index.route_of(trip_id)
        if route is None:
            return None
        trip_ids = self._trip_ids(route, matching)
        battery = self._match_battery(db, [route])
        records = self.analytics.extract_records(
            self.analytics.build_filtered_query(db, vin).filter(database.Trip.id.in_(trip_ids)), battery
        )
        for record in records:
            record["reversed"] = record["id"] in route.reversed_ids
        return {
            "route": self._summarize(route, matching, battery),
            "start": index.place(route.start_place),
            "end": index.place(route.end_place),
            "trips": records,
        }

    def get_tracks(
        self,
        db: Session,
        vin: str,
        trip_id: int,
        radius_m: float = PLACE_RADIUS_M["default"],
        both_directions: bool = True,
        **filters: Any,
    ) -> Optional[List[Dict[str, Any]]]:
        """Returns the driven GPS tracks of the newest trips on trip_id's route, or None if unknown."""
        matching = self._matching_ids(db, vin, filters)
        route = self._build_index(db, vin, radius_m, both_directions).route_of(trip_id)
        if route is None:
            return None
        rows = (
            db.query(database.Trip.id, database.Trip.route)
            .filter(database.Trip.id.in_(self._trip_ids(route, matching)), database.Trip.route.is_not(None))
            .order_by(database.Trip.start_timestamp.desc())
            .limit(MAX_TRACKS)
        )
        simplifier = TrackSimplifier()
        tracks = [{"trip_id": row.id, "points": simplifier.simplify(row.route)} for row in rows]
        return [track for track in tracks if track["points"]]
