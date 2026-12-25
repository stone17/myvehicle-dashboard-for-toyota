"""Creates a runnable copy of the dashboard with a synthetic vehicle, e.g. for the README screenshots.

    python tools/demo/create_demo.py /tmp/demo

Everything is made up: a fake VIN, public landmarks in and around Munich, and generated trip values.
The demo gets its own folder, so the data/ folder of a real installation is never touched.
"""

import argparse
import datetime as dt
import json
import math
import random
import shutil
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

REPO_DIR = Path(__file__).resolve().parents[2]
ROADS_FILE = Path(__file__).resolve().parent / "roads.json"
MARKER_NAME = ".dashboard-demo"

VIN = "DEMO0VIN000000001"
TZ_NAME = "Europe/Berlin"
TZ = ZoneInfo(TZ_NAME)
HISTORY_DAYS = 480
START_ODOMETER_KM = 17_400.0
HOME = "Marienplatz"

# Place name -> (address, latitude, longitude, how often it is visited)
PLACES = {
    HOME: ("Marienplatz, 80331 München", 48.1374, 11.5755, 0),
    "Olympiapark": ("Spiridon-Louis-Ring, 80809 München", 48.1755, 11.5518, 10),
    "Nymphenburg": ("Schloß Nymphenburg 1, 80638 München", 48.1583, 11.5033, 8),
    "Messe": ("Messegelände, 81829 München", 48.1361, 11.6929, 6),
    "Arena": ("Werner-Heisenberg-Allee 25, 80939 München", 48.2188, 11.6247, 4),
    "Airport": ("Nordallee 25, 85356 Flughafen München", 48.3538, 11.7861, 3),
    "Starnberg": ("Bahnhofplatz 1, 82319 Starnberg", 47.9990, 11.3414, 2),
    "Augsburg": ("Rathausplatz 2, 86150 Augsburg", 48.3689, 10.8978, 1),
    "Garmisch": ("Richard-Strauss-Platz 1, 82467 Garmisch-Partenkirchen", 47.4925, 11.0956, 1),
    "Salzburg": ("Residenzplatz, 5020 Salzburg", 47.7981, 13.0465, 0.4),
}
COUNTRIES = {"Salzburg": ["DE", "AT"]}
# Roads per route, most likely first.
ROAD_WEIGHTS = (6, 3, 2, 1)

USER_CONFIG = f"""timezone: {TZ_NAME}
update_check:
  enabled: false
dashboard_sensors:
  ev_level: false
  ev_range: false
  charging_status: false
"""


class DemoFolder:
    """Prepares the folder of the demo; refuses to touch any folder it did not create itself."""

    def __init__(self, path: Path):
        self.path = path.resolve()
        self.data_dir = self.path / "data"

    def prepare(self) -> None:
        marker = self.path / MARKER_NAME
        if self.path.exists() and not marker.exists() and (not self.path.is_dir() or any(self.path.iterdir())):
            raise SystemExit(f"{self.path} already exists and is not a demo folder. Choose a new or empty folder.")
        self.path.mkdir(parents=True, exist_ok=True)
        marker.touch()
        for name in ("backend", "frontend"):
            shutil.rmtree(self.path / name, ignore_errors=True)
            shutil.copytree(REPO_DIR / name, self.path / name, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.rmtree(self.data_dir, ignore_errors=True)
        self.data_dir.mkdir()
        (self.data_dir / "user_config.yaml").write_text(USER_CONFIG, encoding="utf-8")


class TripGenerator:
    """Generates plausible trips: the car always leaves from where the previous trip ended."""

    def __init__(self, database, rng: random.Random):
        self.database = database
        self.rng = rng
        self.roads = json.loads(ROADS_FILE.read_text(encoding="utf-8"))["routes"]
        self.position = HOME
        self.trips = []

    @staticmethod
    def to_utc(local: dt.datetime) -> dt.datetime:
        """The database stores naive UTC timestamps."""
        return local.replace(tzinfo=TZ).astimezone(dt.timezone.utc).replace(tzinfo=None)

    def generate(self, first_day: dt.date, last_day: dt.date) -> list:
        for offset in range((last_day - first_day).days):
            day = first_day + dt.timedelta(days=offset)
            count = self.rng.choice([0, 1, 2, 2, 3, 4] if day.weekday() < 5 else [0, 0, 1, 2])
            self._drive_day(day, self.rng.choice([7, 7, 8, 9, 11, 14]), [None] * count)
        # The last day always has trips and ends at home, where the dashboard shows the car.
        last_stops = ["Olympiapark", HOME] if self.position == HOME else [HOME, "Olympiapark", HOME]
        self._drive_day(last_day, 9, last_stops)
        return self.trips

    def _drive_day(self, day: dt.date, hour: int, stops: list) -> None:
        """Drives to each stop; None picks a random one."""
        for stop in stops:
            start = dt.datetime.combine(day, dt.time(hour, self.rng.randint(0, 59)))
            end = self._add_trip(start, stop)
            hour = end.hour + self.rng.randint(1, 4)
            if hour > 22 or end.date() != day:
                break

    def _pick_stop(self) -> str:
        if self.position != HOME:
            return HOME
        return self.rng.choices(list(PLACES), weights=[place[3] for place in PLACES.values()])[0]

    def _temperature(self, start: dt.datetime) -> float:
        seasonal = 9.5 - 10.5 * math.cos(2 * math.pi * (start.timetuple().tm_yday - 15) / 365)
        return round(seasonal + 4.0 * math.sin(2 * math.pi * (start.hour - 9) / 24) + self.rng.gauss(0, 2.5), 1)

    def _parked_at(self, place: str) -> tuple:
        """The car is never parked on exactly the same spot."""
        return tuple(value + self.rng.gauss(0, 0.00012) for value in PLACES[place][1:3])

    def _add_trip(self, start: dt.datetime, stop: str = None) -> dt.datetime:
        rng = self.rng
        source = self.position
        origin = self._parked_at(source)
        if stop is None and rng.random() < 0.04:  # Only moving the car to another parking space.
            stop = source
            target = (origin[0] + 0.002, origin[1] + 0.002)
            distance = round(rng.uniform(0.3, 1.5), 2)
            points = [origin, target]
        else:
            stop = stop or self._pick_stop()
            target = self._parked_at(stop)
            options = self.roads[f"{source}|{stop}"]
            road = rng.choices(options, weights=ROAD_WEIGHTS[: len(options)])[0]
            distance = round(road["km"] * rng.uniform(0.99, 1.02), 2)
            points = road["pts"]
        self.position = stop

        highway_share = min(0.85, max(0.0, (distance - 15) / 60))
        speed = max(12.0, 24 + highway_share * 75 + rng.gauss(0, 4))
        duration = int(distance / speed * 3600)
        end = start + dt.timedelta(seconds=duration)
        temperature = self._temperature(start)
        ev_share = 0.62 - highway_share * 0.5 - max(0, 5 - temperature) * 0.02 + rng.gauss(0, 0.06)
        ev_share = max(0.05, min(0.75, ev_share))
        # Cold weather, short trips and highways need more fuel, so the statistics have something to find.
        consumption = 3.6 + max(0.0, 12 - temperature) * 0.07 + 3.5 / max(distance, 0.5) ** 0.7
        consumption = round(max(2.5, consumption + highway_share * 1.3 + rng.gauss(0, 0.25)), 2)
        acceleration, braking = rng.randint(55, 95), rng.randint(60, 98)
        route = self._route(points, ev_share, highway_share)

        self.trips.append(
            self.database.Trip(
                vin=VIN,
                api_id=f"demo-{len(self.trips):05d}",
                start_timestamp=self.to_utc(start),
                end_timestamp=self.to_utc(end),
                start_address=PLACES[source][0],
                start_lat=origin[0],
                start_lon=origin[1],
                end_address=PLACES[stop][0],
                end_lat=target[0],
                end_lon=target[1],
                countries=COUNTRIES.get(stop) or COUNTRIES.get(source) or ["DE"],
                distance_km=distance,
                duration_seconds=duration,
                fuel_consumption_l_100km=consumption,
                average_speed_kmh=round(speed, 2),
                max_speed_kmh=round(speed * rng.uniform(1.4, 1.9), 1),
                ev_distance_km=round(distance * ev_share, 2),
                ev_duration_seconds=int(duration * min(0.9, ev_share * 1.2)),
                length_highway_km=round(distance * highway_share, 2),
                duration_highway_seconds=int(duration * highway_share * 0.7),
                length_overspeed_km=round(distance * rng.uniform(0, 0.03), 2),
                duration_overspeed_seconds=rng.randint(0, 120),
                night_trip=start.hour >= 21 or start.hour < 6,
                score_acceleration=acceleration,
                score_braking=braking,
                score_global=max(40, min(100, (acceleration + braking) // 2 + rng.randint(-5, 5))),
                score_constant_speed=rng.randint(50, 95),
                score_advice=rng.randint(0, 3),
                outside_temp_c=temperature,
                route=route,
                behaviours=self._events(route, self.to_utc(start), duration),
            )
        )
        return end

    def _route(self, points: list, ev_share: float, highway_share: float) -> list:
        """Adds the EV, highway and over-speed flags the trip map can show to every point."""
        count = len(points)
        highway = range(int(count * (0.5 - highway_share / 2)), int(count * (0.5 + highway_share / 2)))
        fast_from = (highway.start + highway.stop) // 2
        fast = range(fast_from, fast_from + (max(3, count // 25) if highway_share else 0))
        route, is_ev, remaining = [], self.rng.random() < 0.6, 0
        for index, (lat, lon) in enumerate(points):
            if remaining <= 0:
                is_ev = not is_ev
                share = ev_share if is_ev else 1 - ev_share
                remaining = max(2, int(count * self.rng.uniform(0.16, 0.4) * share))
            remaining -= 1
            on_highway = index in highway
            route.append(
                {"lat": lat, "lon": lon, "is_ev": is_ev and not on_highway, "highway": on_highway, "overspeed": index in fast}
            )
        return route

    def _events(self, route: list, start_utc: dt.datetime, duration: int) -> list:
        """Acceleration (A) and braking (B) events along the route."""
        count = len(route)
        events = []
        for _ in range(self.rng.randint(3, 6) if count > 10 else 0):
            index = self.rng.randrange(count // 10, count - count // 10)
            events.append(
                {
                    "type": self.rng.choice("AB"),
                    "good": self.rng.random() < 0.6,
                    "lat": route[index]["lat"],
                    "lon": route[index]["lon"],
                    "ts": (start_utc + dt.timedelta(seconds=duration * index / count)).isoformat() + "+00:00",
                }
            )
        return events


class DemoSeeder:
    """Fills the database and the vehicle cache of a prepared demo folder."""

    def __init__(self, folder: DemoFolder, last_day: dt.date):
        self.folder = folder
        self.last_day = last_day
        self.first_day = last_day - dt.timedelta(days=HISTORY_DAYS)
        self.rng = random.Random(42)

    def seed(self) -> int:
        # Imported from the copy, because the backend keeps its data next to its own code.
        sys.path.insert(0, str(self.folder.path))
        from backend import database

        database.init_db()
        trips = TripGenerator(database, self.rng).generate(self.first_day, self.last_day)
        session = database.SessionLocal(expire_on_commit=False)
        try:
            session.add_all(trips)
            session.add_all(self._readings(database, trips))
            session.add_all(self._services(database, trips))
            session.commit()
        finally:
            session.close()
        self._write_vehicle(trips)
        return len(trips)

    @staticmethod
    def _odometer(trips: list, day: dt.date) -> float:
        return round(START_ODOMETER_KM + sum(t.distance_km for t in trips if t.start_timestamp.date() <= day), 1)

    def _readings(self, database, trips: list) -> list:
        days = [self.first_day + dt.timedelta(days=offset) for offset in range(HISTORY_DAYS + 1)]
        return [
            database.VehicleReading(
                vin=VIN,
                timestamp=dt.datetime.combine(day, dt.time(20, 0)),
                odometer=self._odometer(trips, day),
                fuel_level=self.rng.randint(20, 95),
                total_range=self.rng.randint(250, 700),
            )
            for day in days
        ]

    def _services(self, database, trips: list) -> list:
        last_service = self.last_day - dt.timedelta(days=280)
        previous_service = last_service - dt.timedelta(days=365)
        records = ((previous_service, START_ODOMETER_KM - 4000), (last_service, self._odometer(trips, last_service)))
        return [
            database.ServiceHistory(
                id=f"demo-{index}",
                vin=VIN,
                service_date=dt.datetime.combine(day, dt.time()),
                mileage=round(mileage),
                unit="km",
                service_provider="Demo Service",
                service_category="MNT",
                customer_created_record=False,
                operations_performed=[],
            )
            for index, (day, mileage) in enumerate(records)
        ]

    def _write_vehicle(self, trips: list) -> None:
        now = dt.datetime.combine(self.last_day, dt.time(19, 30), tzinfo=TZ).isoformat()
        address, latitude, longitude, _ = PLACES[HOME]
        today = [t for t in trips if t.start_timestamp.date() == self.last_day]
        distance = sum(t.distance_km for t in today)
        fuel = sum(t.distance_km * t.fuel_consumption_l_100km / 100 for t in today)
        corners = ("front_left", "front_right", "rear_left", "rear_right")
        heating = {"front_defroster": True, "rear_defogger": True, "steering_heater": True}
        vehicle = {
            "vin": VIN,
            "alias": "Demo Corolla",
            "is_hybrid": True,
            "model_name": "Corolla Touring Sports Hybrid",
            "dashboard": {
                "odometer": round(self._odometer(trips, self.last_day)),
                "fuel_level": 64,
                "total_range": 612,
                "fuel_range": 612,
                "latitude": latitude,
                "longitude": longitude,
                "address": address,
            },
            "statistics": {
                "overall": {},
                "daily": {
                    "distance": round(distance, 1),
                    "fuel_consumed": round(fuel, 2),
                    "calculated_fuel_consumption_l_100km": round(fuel / distance * 100, 2),
                },
            },
            "status": {
                "doors": {corner: {"closed": True, "locked": True} for corner in corners},
                "windows": {corner: {"closed": True} for corner in corners},
                "hood_closed": True,
                "trunk_closed": True,
                "trunk_locked": True,
                "last_update_timestamp": now,
                "error": False,
            },
            "climate": {
                "available": True,
                "error": False,
                "status": "running",
                "is_on": True,
                "started_at": now,
                "updated_at": now,
                "duration_minutes": 20,
                "current_temp_c": 18.5,
                "target_temp_c": 21.5,
                "using_preset": False,
                "heating": heating,
                "seat_heaters": {"driver_seat": "high", "passenger_seat": "medium"},
                "preset": {"target_temp_c": 21.5, "duration_minutes": 20, "heating": {}, "seat_heaters": {}},
            },
            "capabilities": {
                "climate": True,
                "door_lock": True,
                "trunk_lock": True,
                "status_refresh": True,
                **heating,
                "seat_heaters": {"driver_seat": True, "passenger_seat": True},
            },
            "notifications": [],
            "last_updated": now,
        }
        cache = {"last_updated": now, "vehicles": [vehicle]}
        (self.folder.data_dir / "vehicle_data.json").write_text(json.dumps(cache, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a dashboard with a synthetic demo vehicle.")
    parser.add_argument("folder", type=Path, help="new folder for the demo (an existing demo is replaced)")
    parser.add_argument("--last-day", type=dt.date.fromisoformat, help="day of the last trip (default: yesterday)")
    args = parser.parse_args()

    folder = DemoFolder(args.folder)
    folder.prepare()
    last_day = args.last_day or dt.datetime.now(TZ).date() - dt.timedelta(days=1)
    count = DemoSeeder(folder, last_day).seed()
    print(f"Created {count} trips. Start the demo with:")
    print(f"  cd {folder.path} && ALLOW_UNSECURE=true uvicorn backend.main:app")


if __name__ == "__main__":
    main()
