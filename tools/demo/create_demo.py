"""Creates a runnable copy of the dashboard with synthetic HEV, PHEV, or BEV vehicles.

    python tools/demo/create_demo.py /tmp/demo           # Corolla Hybrid (default, used for screenshots)
    python tools/demo/create_demo.py /tmp/demo --phev    # RAV4 Plug-in Hybrid (pure-EV + mixed trips)
    python tools/demo/create_demo.py /tmp/demo --bev     # Toyota bZ4X (pure battery electric)
    python tools/demo/create_demo.py /tmp/demo --all     # All three vehicles in one demo

Everything is made up: fake VINs, public landmarks in and around Munich, and generated trip values.
The demo gets its own folder, so the data/ folder of a real installation is never touched.
"""

import argparse
import datetime as dt
import json
import math
import os
import random
import shlex
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

REPO_DIR = Path(__file__).resolve().parents[2]
ROADS_FILE = Path(__file__).resolve().parent / "roads.json"
MARKER_NAME = ".dashboard-demo"

TZ_NAME = "Europe/Berlin"
TZ = ZoneInfo(TZ_NAME)
HISTORY_DAYS = 480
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

# C-struct-like specifications of each synthetic vehicle profile.
PROFILE_SPECS: Dict[str, Dict[str, object]] = {
    "hev": {
        "vin": "DEMO0VIN000000001",
        "alias": "Demo Corolla",
        "model_name": "Corolla Touring Sports Hybrid",
        "is_hybrid": True,
        "seed": 42,
        "start_odometer_km": 17_400.0,
    },
    "phev": {
        "vin": "DEMO0VIN000000002",
        "alias": "Demo RAV4 Plug-in",
        "model_name": "RAV4 Plug-in Hybrid",
        "is_hybrid": True,
        "seed": 43,
        "start_odometer_km": 12_850.0,
        "capacity_kwh": 18.1,
    },
    "bev": {
        "vin": "DEMO0VIN000000003",
        "alias": "Demo bZ4X",
        "model_name": "Toyota bZ4X",
        "is_hybrid": False,
        "seed": 44,
        "start_odometer_km": 9_200.0,
        "capacity_kwh": 64.0,
    },
}

# Dashboard tiles hidden per profile mode so single-powertrain demos look natural out of the box.
HIDDEN_DASHBOARD_SENSORS: Dict[str, Tuple[str, ...]] = {
    "hev": ("ev_level", "ev_range", "charging_status"),
    "phev": (),
    "bev": ("fuel_level", "consumption", "total_fuel", "total_ev_distance"),
    "all": (),
}


def profile_keys(profile_mode: str) -> Tuple[str, ...]:
    return tuple(PROFILE_SPECS) if profile_mode == "all" else (profile_mode,)


def build_user_config(profile_mode: str) -> str:
    lines = [f"timezone: {TZ_NAME}", "update_check:", "  enabled: false"]
    hidden = HIDDEN_DASHBOARD_SENSORS.get(profile_mode, ())
    if hidden:
        lines.append("dashboard_sensors:")
        lines.extend(f"  {sensor}: false" for sensor in hidden)
    batteries = [PROFILE_SPECS[key] for key in profile_keys(profile_mode) if "capacity_kwh" in PROFILE_SPECS[key]]
    if batteries:
        lines += ["battery:", "  vehicles:"]
        for spec in batteries:
            lines += [f"    {spec['vin']}:", f"      capacity_kwh: {spec['capacity_kwh']}"]
    return "\n".join(lines) + "\n"


class DemoFolder:
    """Prepares the folder of the demo; refuses to touch any folder it did not create itself."""

    def __init__(self, path: Path):
        self.path = path.resolve()
        self.data_dir = self.path / "data"

    def prepare(self, profile_mode: str = "hev") -> None:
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
        (self.data_dir / "user_config.yaml").write_text(build_user_config(profile_mode), encoding="utf-8")


class VehicleProfile:
    """Base powertrain profile defining trip energy metrics, readings, and live dashboard telemetry."""

    key: str = "hev"
    # Shortest stop between two trips, so that a plug-in car can charge on the way.
    min_stop = dt.timedelta(0)

    def __init__(self, spec: Dict[str, object]):
        self.vin = str(spec["vin"])
        self.alias = str(spec["alias"])
        self.model_name = str(spec["model_name"])
        self.is_hybrid = bool(spec["is_hybrid"])
        self.seed = int(spec["seed"])
        self.start_odometer_km = float(spec["start_odometer_km"])

    def start_day(self, _day: dt.date, _rng: random.Random) -> None:
        """Resets daily battery state (used by plug-in profiles for overnight charging)."""

    def trip_powertrain_fields(
        self,
        distance: float,
        duration: int,
        highway_share: float,
        temperature: float,
        points: list,
        rng: random.Random,
    ) -> Dict[str, object]:
        """Computes consumption, EV distance/duration, and route points for a single trip."""
        raise NotImplementedError

    def build_readings(
        self, database, days: List[dt.date], odometer_for_day, trips: list, rng: random.Random
    ) -> list:
        """Builds historical VehicleReading rows across the demo period."""
        raise NotImplementedError

    def live_dashboard_fields(self, odometer: int) -> Dict[str, object]:
        """Returns powertrain-specific live fields for vehicle_data.json['dashboard']."""
        raise NotImplementedError

    @staticmethod
    def _route_with_ev_segments(
        points: list,
        ev_share: Optional[float],
        highway_share: float,
        rng: random.Random,
        allow_highway_ev: bool = False,
    ) -> list:
        """Adds EV, highway, and overspeed flags to GPS points; ev_share=None omits is_ev (BEV)."""
        count = len(points)
        highway = range(int(count * (0.5 - highway_share / 2)), int(count * (0.5 + highway_share / 2)))
        fast_from = (highway.start + highway.stop) // 2
        fast = range(fast_from, fast_from + (max(3, count // 25) if highway_share else 0))

        if ev_share is None:
            return [
                {"lat": lat, "lon": lon, "is_ev": None, "highway": index in highway, "overspeed": index in fast}
                for index, (lat, lon) in enumerate(points)
            ]

        if ev_share >= 1.0:
            return [
                {"lat": lat, "lon": lon, "is_ev": True, "highway": index in highway, "overspeed": index in fast}
                for index, (lat, lon) in enumerate(points)
            ]

        route, is_ev, remaining = [], rng.random() < 0.6, 0
        for index, (lat, lon) in enumerate(points):
            if remaining <= 0:
                is_ev = not is_ev
                share = ev_share if is_ev else 1 - ev_share
                remaining = max(2, int(count * rng.uniform(0.16, 0.4) * share))
            remaining -= 1
            on_highway = index in highway
            ev_flag = is_ev if allow_highway_ev else (is_ev and not on_highway)
            route.append(
                {"lat": lat, "lon": lon, "is_ev": ev_flag, "highway": on_highway, "overspeed": index in fast}
            )
        return route


class HevProfile(VehicleProfile):
    """Self-charging full hybrid (Corolla): identical trip generation to the original screenshot demo."""

    key = "hev"

    def trip_powertrain_fields(
        self,
        distance: float,
        duration: int,
        highway_share: float,
        temperature: float,
        points: list,
        rng: random.Random,
    ) -> Dict[str, object]:
        ev_share = 0.62 - highway_share * 0.5 - max(0, 5 - temperature) * 0.02 + rng.gauss(0, 0.06)
        ev_share = max(0.05, min(0.75, ev_share))
        # Cold weather, short trips and highways need more fuel, so the statistics have something to find.
        consumption = 3.6 + max(0.0, 12 - temperature) * 0.07 + 3.5 / max(distance, 0.5) ** 0.7
        consumption = round(max(2.5, consumption + highway_share * 1.3 + rng.gauss(0, 0.25)), 2)
        return {
            "fuel_consumption_l_100km": consumption,
            "ev_distance_km": round(distance * ev_share, 2),
            "ev_duration_seconds": int(duration * min(0.9, ev_share * 1.2)),
            "route": self._route_with_ev_segments(points, ev_share, highway_share, rng),
        }

    def build_readings(
        self, database, days: List[dt.date], odometer_for_day, trips: list, rng: random.Random
    ) -> list:
        return [
            database.VehicleReading(
                vin=self.vin,
                timestamp=TripGenerator.to_utc(dt.datetime.combine(day, dt.time(20, 0))),
                odometer=odometer_for_day(day),
                fuel_level=rng.randint(20, 95),
                total_range=rng.randint(250, 700),
            )
            for day in days
        ]

    def live_dashboard_fields(self, odometer: int) -> Dict[str, object]:
        return {
            "odometer": odometer,
            "fuel_level": 64,
            "total_range": 612,
            "fuel_range": 612,
        }


class PlugInProfile(VehicleProfile):
    """Battery simulation shared by PHEV and BEV: every trip drains it, and stops may charge it.

    The trips are generated first and note their battery use in the plan; the readings then replay it.
    """

    full_ev_range_km: float = 72.0
    reserve_soc_pct: float = 0.0
    charge_pct_per_hour: float = 20.0
    tank_l: float = 0.0
    tank_range_km: float = 0.0
    min_stop = dt.timedelta(minutes=40)
    # Chance that no poll happens between two trips of a day, so both share one pair of readings.
    missed_poll_chance = 0.12

    def __init__(self, spec: Dict[str, object]):
        super().__init__(spec)
        self.soc = 100.0
        self.charge_to: Optional[float] = None
        self.plan: List[Dict[str, Optional[float]]] = []  # Per trip: charge_to (before it) and soc (after it)
        self.live_soc = 0
        self.live_fuel_l = 0.0

    def _plan_charge(self, target: float) -> None:
        if target - self.soc >= 5:
            self.charge_to = self.soc = target

    def _plan_trip(self, used_pct: float) -> None:
        self.soc = max(0.0, self.soc - used_pct)
        self.plan.append({"charge_to": self.charge_to, "soc": self.soc})
        self.charge_to = None

    def _ev_range_for_soc(self, soc_pct: float) -> float:
        usable_fraction = max(0.0, (soc_pct - self.reserve_soc_pct) / (100.0 - self.reserve_soc_pct))
        return round(self.full_ev_range_km * usable_fraction, 1)

    def _reading(self, database, when: dt.datetime, odometer: float, soc: float, fuel_l: float, status: str):
        """Toyota reports whole kilometres and percent."""
        ev_range = self._ev_range_for_soc(round(soc))
        has_tank = self.tank_l > 0
        return database.VehicleReading(
            vin=self.vin,
            timestamp=when.replace(microsecond=0),
            odometer=float(int(odometer)),
            fuel_level=round(fuel_l / self.tank_l * 100) if has_tank else None,
            total_range=round(ev_range + (fuel_l / self.tank_l * self.tank_range_km if has_tank else 0.0), 1),
            battery_level=float(round(soc)),
            battery_range=ev_range,
            charging_status=status,
        )

    def _charge_steps(
        self, start: dt.datetime, end: dt.datetime, soc: float, target: float
    ) -> List[Tuple[dt.datetime, float, str]]:
        """Hourly polls of a parked car from plugging in until it is full; faster if it has to leave earlier."""
        hours = min((target - soc) / self.charge_pct_per_hour, (end - start).total_seconds() / 3600)
        polls = max(2, math.ceil(hours))
        return [
            (
                start + dt.timedelta(hours=hours * step / polls),
                soc + (target - soc) * step / polls,
                "charging" if step < polls else "chargeComplete",
            )
            for step in range(polls + 1)
        ]

    def build_readings(
        self, database, days: List[dt.date], odometer_for_day, trips: list, rng: random.Random
    ) -> list:
        odometer, soc, fuel_l = self.start_odometer_km, 100.0, self.tank_l * 0.8
        parked_since = trips[0].start_timestamp - dt.timedelta(hours=1)
        readings = [self._reading(database, parked_since, odometer, soc, fuel_l, "none")]
        for index, (trip, step) in enumerate(zip(trips, self.plan)):
            if step["charge_to"] is not None:
                charging = self._charge_steps(
                    parked_since + dt.timedelta(minutes=3),
                    trip.start_timestamp - dt.timedelta(minutes=5),
                    soc,
                    step["charge_to"],
                )
                readings += [self._reading(database, when, odometer, level, fuel_l, state) for when, level, state in charging]
            odometer += trip.distance_km
            soc = step["soc"]
            fuel_l -= trip.distance_km * trip.fuel_consumption_l_100km / 100
            if fuel_l < self.tank_l * 0.15:
                fuel_l = self.tank_l

            following = trips[index + 1] if index + 1 < len(trips) else None
            if (
                following
                and following.start_timestamp.date() == trip.start_timestamp.date()
                and self.plan[index + 1]["charge_to"] is None
                and rng.random() < self.missed_poll_chance
            ):
                continue
            parked_since = trip.end_timestamp + dt.timedelta(minutes=rng.randint(2, 20))
            readings.append(self._reading(database, parked_since, odometer, soc, fuel_l, "none"))

        # The demo shows the car while it charges at home on the last evening.
        plugged_in = TripGenerator.to_utc(dt.datetime.combine(days[-1], dt.time(18, 0)))
        level = (soc + min(98.0, soc + (100 - soc) * 0.7)) / 2
        for hours, charged in ((0, soc), (0.75, level), (1.5, 2 * level - soc)):
            when = max(plugged_in, parked_since) + dt.timedelta(hours=hours)
            readings.append(self._reading(database, when, odometer, charged, fuel_l, "charging"))
        self.live_soc = round(2 * level - soc)
        self.live_fuel_l = fuel_l
        return readings

    def live_dashboard_fields(self, odometer: int) -> Dict[str, object]:
        ev_range = self._ev_range_for_soc(self.live_soc)
        fuel_range = round(self.live_fuel_l / self.tank_l * self.tank_range_km) if self.tank_l else None
        return {
            "odometer": odometer,
            "fuel_level": round(self.live_fuel_l / self.tank_l * 100) if self.tank_l else None,
            "fuel_range": fuel_range,
            "total_range": round((fuel_range or 0) + ev_range),
            "battery_level": self.live_soc,
            "battery_range": round(ev_range),
            "battery_range_with_ac": round(ev_range * 0.92),
            "charging_status": "charging",
            "charge_minutes_remaining": max(5, round((100 - self.live_soc) / self.charge_pct_per_hour * 60)),
        }


class PhevProfile(PlugInProfile):
    """Plug-in hybrid (RAV4 Plug-in): pure-EV 0.0 L/100km commutes plus mixed/depleted longer trips."""

    key = "phev"
    full_ev_range_km = 74.0
    reserve_soc_pct = 22.0  # Toyota PHEVs keep ~20-25% gross SOC as the hybrid buffer when EV range hits 0.
    tank_l = 55.0
    tank_range_km = 680.0

    def start_day(self, _day: dt.date, rng: random.Random) -> None:
        # Charged overnight on most days; the others start with what the day before left.
        if rng.random() < 0.78:
            self._plan_charge(100.0)

    @property
    def remaining_ev_km(self) -> float:
        return self.full_ev_range_km * max(0.0, self.soc - self.reserve_soc_pct) / (100.0 - self.reserve_soc_pct)

    def _use_ev_km(self, rated_km: float) -> None:
        self._plan_trip(min(rated_km, self.remaining_ev_km) / self.full_ev_range_km * (100.0 - self.reserve_soc_pct))

    def trip_powertrain_fields(
        self,
        distance: float,
        duration: int,
        highway_share: float,
        temperature: float,
        points: list,
        rng: random.Random,
    ) -> Dict[str, object]:
        # Cold weather shrinks effective EV range per % of charge.
        weather_penalty = 1.0 + max(0.0, 15.0 - temperature) * 0.02 + highway_share * 0.35 + rng.gauss(0, 0.04)
        available_real_ev_km = self.remaining_ev_km / weather_penalty

        # Short/medium urban & suburban trips with enough battery run in pure EV mode (0.0 L/100km).
        if distance <= available_real_ev_km and (highway_share < 0.55 or distance < 35.0):
            self._use_ev_km(distance * weather_penalty)
            return {
                "fuel_consumption_l_100km": 0.0,
                "ev_distance_km": round(distance, 2),
                "ev_duration_seconds": duration,
                "route": self._route_with_ev_segments(points, 1.0, highway_share, rng, allow_highway_ev=True),
            }

        # Mixed / charge-sustaining trip: uses remaining plug-in range first, then runs as a hybrid.
        plug_ev_km = min(distance * 0.85, available_real_ev_km)
        self._use_ev_km(plug_ev_km * weather_penalty)
        hybrid_km = max(0.0, distance - plug_ev_km)

        hev_ev_share = max(0.08, min(0.55, 0.44 - highway_share * 0.32 + rng.gauss(0, 0.05)))
        total_ev_km = min(distance, plug_ev_km + hybrid_km * hev_ev_share)
        ev_share = total_ev_km / distance if distance > 0 else 0.0

        ice_rate_l100 = 5.4 + max(0.0, 12 - temperature) * 0.08 + highway_share * 1.6 + rng.gauss(0, 0.3)
        ice_rate_l100 = max(4.2, ice_rate_l100)
        fuel_liters = (hybrid_km * ice_rate_l100) / 100.0
        blended_l100 = round(max(0.4, (fuel_liters / distance) * 100.0), 2)

        return {
            "fuel_consumption_l_100km": blended_l100,
            "ev_distance_km": round(total_ev_km, 2),
            "ev_duration_seconds": int(duration * min(0.96, ev_share * 1.1)),
            "route": self._route_with_ev_segments(points, ev_share, highway_share, rng, allow_highway_ev=True),
        }


class BevProfile(PlugInProfile):
    """Pure battery-electric vehicle (Toyota bZ4X): matches Toyota's fuel-less / HDC-less BEV payloads."""

    key = "bev"
    full_ev_range_km = 415.0
    charge_pct_per_hour = 16.0
    mild_kwh_100km = 15.0

    def __init__(self, spec: Dict[str, object]):
        super().__init__(spec)
        self.capacity_kwh = float(spec["capacity_kwh"])

    def start_day(self, _day: dt.date, rng: random.Random) -> None:
        if self.soc < 45 or rng.random() < 0.12:
            self._plan_charge(rng.choice([80.0, 90.0, 100.0]))

    def trip_powertrain_fields(
        self,
        distance: float,
        duration: int,
        highway_share: float,
        temperature: float,
        points: list,
        rng: random.Random,
    ) -> Dict[str, object]:
        # Verified against live bZ4X payloads: Toyota omits summary.fuelConsumption and the hybrid HDC block,
        # which TripAnalyzer stores as fuel_consumption_l_100km=0.0, ev_distance_km=None, ev_duration_seconds=0,
        # and route point is_ev=None.
        # Heating in winter, some cooling in summer, and air drag on the highway.
        kwh_100km = self.mild_kwh_100km + max(0.0, 15 - temperature) * 0.32 + max(0.0, temperature - 24) * 0.25
        kwh_100km += highway_share * 6.5 + rng.gauss(0, 0.7)
        used_pct = distance * kwh_100km / self.capacity_kwh
        if self.soc - used_pct < 8:
            self._plan_charge(90.0)
        self._plan_trip(used_pct)
        return {
            "fuel_consumption_l_100km": 0.0,
            "ev_distance_km": None,
            "ev_duration_seconds": 0,
            "route": self._route_with_ev_segments(points, None, highway_share, rng),
        }


PROFILE_CLASSES = {
    "hev": HevProfile,
    "phev": PhevProfile,
    "bev": BevProfile,
}


def resolve_profiles(profile_mode: str) -> List[VehicleProfile]:
    return [PROFILE_CLASSES[key](PROFILE_SPECS[key]) for key in profile_keys(profile_mode)]


class TripGenerator:
    """Generates plausible trips for one vehicle: the car always leaves from where the previous trip ended."""

    def __init__(self, database, profile: VehicleProfile, rng: random.Random):
        self.database = database
        self.profile = profile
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
            self.profile.start_day(day, self.rng)
            count = self.rng.choice([0, 1, 2, 2, 3, 4] if day.weekday() < 5 else [0, 0, 1, 2])
            self._drive_day(day, self.rng.choice([7, 7, 8, 9, 11, 14]), [None] * count)
        # The last day always has trips and ends at home, where the dashboard shows the car.
        self.profile.start_day(last_day, self.rng)
        last_stops = ["Olympiapark", HOME] if self.position == HOME else [HOME, "Olympiapark", HOME]
        self._drive_day(last_day, 9, last_stops)
        return self.trips

    def _drive_day(self, day: dt.date, hour: int, stops: list) -> None:
        """Drives to each stop; None picks a random one."""
        end = None
        for stop in stops:
            start = dt.datetime.combine(day, dt.time(hour, self.rng.randint(0, 59)))
            if end:
                start = max(start, end + self.profile.min_stop)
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

        powertrain = self.profile.trip_powertrain_fields(distance, duration, highway_share, temperature, points, rng)
        acceleration, braking = rng.randint(55, 95), rng.randint(60, 98)
        route = powertrain["route"]
        api_prefix = "demo" if self.profile.key == "hev" else f"demo-{self.profile.key}"

        self.trips.append(
            self.database.Trip(
                vin=self.profile.vin,
                api_id=f"{api_prefix}-{len(self.trips):05d}",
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
                fuel_consumption_l_100km=powertrain["fuel_consumption_l_100km"],
                average_speed_kmh=round(speed, 2),
                max_speed_kmh=round(speed * rng.uniform(1.4, 1.9), 1),
                ev_distance_km=powertrain["ev_distance_km"],
                ev_duration_seconds=powertrain["ev_duration_seconds"],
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

    def __init__(self, folder: DemoFolder, last_day: dt.date, profiles: List[VehicleProfile]):
        self.folder = folder
        self.last_day = last_day
        self.first_day = last_day - dt.timedelta(days=HISTORY_DAYS)
        self.profiles = profiles

    def seed(self) -> int:
        # Pin APP_DATA_DIR to the demo's own data folder before importing backend modules so an inherited
        # APP_DATA_DIR environment variable (e.g. inside Docker or a test runner) can never redirect writes.
        os.environ["APP_DATA_DIR"] = str(self.folder.data_dir)
        sys.path.insert(0, str(self.folder.path))
        from backend import database

        database.init_db()
        days = [self.first_day + dt.timedelta(days=offset) for offset in range(HISTORY_DAYS + 1)]
        vehicles_cache = []
        total_trips = 0

        session = database.SessionLocal(expire_on_commit=False)
        try:
            for profile in self.profiles:
                rng = random.Random(profile.seed)
                trips = TripGenerator(database, profile, rng).generate(self.first_day, self.last_day)
                odometer_for_day = lambda day, p=profile, t=trips: self._odometer(p, t, day)
                session.add_all(trips)
                session.add_all(profile.build_readings(database, days, odometer_for_day, trips, rng))
                session.add_all(self._services(database, profile, trips))
                vehicles_cache.append(self._build_vehicle_entry(profile, trips))
                total_trips += len(trips)
            session.commit()
        finally:
            session.close()

        now = dt.datetime.combine(self.last_day, dt.time(19, 30), tzinfo=TZ).isoformat()
        cache = {"last_updated": now, "vehicles": vehicles_cache}
        (self.folder.data_dir / "vehicle_data.json").write_text(json.dumps(cache, indent=2), encoding="utf-8")
        return total_trips

    @staticmethod
    def _odometer(profile: VehicleProfile, trips: list, day: dt.date) -> float:
        return round(profile.start_odometer_km + sum(t.distance_km for t in trips if t.start_timestamp.date() <= day), 1)

    def _services(self, database, profile: VehicleProfile, trips: list) -> list:
        last_service = self.last_day - dt.timedelta(days=280)
        previous_service = last_service - dt.timedelta(days=365)
        records = (
            (previous_service, profile.start_odometer_km - 4000),
            (last_service, self._odometer(profile, trips, last_service)),
        )
        id_prefix = "demo" if profile.key == "hev" else f"demo-{profile.key}"
        return [
            database.ServiceHistory(
                id=f"{id_prefix}-{index}",
                vin=profile.vin,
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

    def _build_vehicle_entry(self, profile: VehicleProfile, trips: list) -> dict:
        now = dt.datetime.combine(self.last_day, dt.time(19, 30), tzinfo=TZ).isoformat()
        address, latitude, longitude, _ = PLACES[HOME]
        today = [t for t in trips if t.start_timestamp.date() == self.last_day]
        distance = sum(t.distance_km for t in today)
        fuel = sum(t.distance_km * (t.fuel_consumption_l_100km or 0.0) / 100 for t in today)
        non_ev_dist = sum(max(0.0, t.distance_km - (t.ev_distance_km or 0.0)) for t in today)
        fuel_basis = non_ev_dist if profile.is_hybrid and non_ev_dist > 0 else distance
        daily_l100 = round(fuel / fuel_basis * 100, 2) if fuel > 0 and fuel_basis > 0 else 0.0

        corners = ("front_left", "front_right", "rear_left", "rear_right")
        doors = {corner: {"closed": True, "locked": True} for corner in corners}
        windows = {corner: {"closed": True} for corner in corners}
        heating = {"front_defroster": True, "rear_defogger": True, "steering_heater": True}
        odometer = round(self._odometer(profile, trips, self.last_day))

        return {
            "vin": profile.vin,
            "alias": profile.alias,
            "is_hybrid": profile.is_hybrid,
            "model_name": profile.model_name,
            "dashboard": {
                **profile.live_dashboard_fields(odometer),
                "latitude": latitude,
                "longitude": longitude,
                "address": address,
            },
            "statistics": {
                "overall": {},
                "daily": {
                    "distance": round(distance, 1),
                    "fuel_consumed": round(fuel, 2),
                    "calculated_fuel_consumption_l_100km": daily_l100,
                },
            },
            "status": {
                "doors": doors,
                "windows": windows,
                "hood_closed": True,
                "trunk_closed": True,
                "trunk_locked": True,
                "last_update_timestamp": now,
                "error": False,
                "reported": {
                    "doors": {corner: {"closed": True, "locked": True} for corner in corners},
                    "windows": {corner: {"closed": True} for corner in corners},
                    "hood": {"closed": True},
                    "trunk": {"closed": True, "locked": True},
                },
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


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create a dashboard with synthetic demo vehicle(s).")
    parser.add_argument("folder", type=Path, help="new folder for the demo (an existing demo is replaced)")
    parser.add_argument("--last-day", type=dt.date.fromisoformat, help="day of the last trip (default: yesterday)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--profile",
        choices=("hev", "phev", "bev", "all"),
        default="hev",
        help="vehicle profile to generate (default: hev)",
    )
    group.add_argument("--hev", dest="profile", action="store_const", const="hev", help="Corolla full hybrid (default)")
    group.add_argument("--phev", dest="profile", action="store_const", const="phev", help="RAV4 Plug-in Hybrid")
    group.add_argument("--bev", dest="profile", action="store_const", const="bev", help="Toyota bZ4X electric")
    group.add_argument("--all", dest="profile", action="store_const", const="all", help="all three vehicles together")
    return parser.parse_args(argv)


def start_commands(path, windows: bool = os.name == "nt") -> list:
    """The command that starts the demo; Windows shells set environment variables in their own ways."""
    server = "python -m uvicorn backend.main:app"
    if windows:
        return [
            f'Command Prompt:  cd /d "{path}" && set "ALLOW_UNSECURE=true" && {server}',
            f'PowerShell:      cd "{path}"; $env:ALLOW_UNSECURE="true"; {server}',
        ]
    return [f"cd {shlex.quote(str(path))} && ALLOW_UNSECURE=true {server}"]


def main() -> None:
    args = parse_args()
    folder = DemoFolder(args.folder)
    folder.prepare(args.profile)
    last_day = args.last_day or dt.datetime.now(TZ).date() - dt.timedelta(days=1)
    profiles = resolve_profiles(args.profile)
    count = DemoSeeder(folder, last_day, profiles).seed()
    summary = ", ".join(f"{p.alias} ({p.key.upper()})" for p in profiles)
    print(f"Created {count} trips across {len(profiles)} vehicle(s): {summary}. Start the demo with:")
    print("\n".join(f"  {line}" for line in start_commands(folder.path)))


if __name__ == "__main__":
    main()
