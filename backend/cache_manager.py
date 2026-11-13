import asyncio
import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

import aiofiles
import aiofiles.os

from . import config

_LOGGER = logging.getLogger(__name__)


class VehicleCacheRepository:
    """Centralizes async read/write access and atomic updates for vehicle_data.json."""

    def __init__(self):
        self.lock = asyncio.Lock()

    @property
    def cache_file(self) -> Path:
        return config.DATA_DIR / "vehicle_data.json"

    async def read_cache(self, recover_if_corrupt: bool = False) -> Dict:
        """Reads the cached JSON payload under lock, optionally resetting corrupted files."""
        target = self.cache_file
        async with self.lock:
            if not target.exists():
                return {"last_updated": None, "vehicles": []}

            try:
                async with aiofiles.open(target, "r", encoding="utf-8") as f:
                    content = await f.read()
                if not content.strip():
                    raise json.JSONDecodeError("Empty cache file content", "", 0)
                return json.loads(content)
            except (IOError, json.JSONDecodeError) as e:
                _LOGGER.warning(f"Vehicle cache file unreadable or corrupted ({e}).")
                empty_payload = {"last_updated": None, "vehicles": []}
                if recover_if_corrupt:
                    try:
                        await self._write_unlocked(empty_payload)
                    except IOError as write_err:
                        _LOGGER.error(f"Failed to recreate empty cache file: {write_err}")
                return empty_payload

    async def get_vehicles(self) -> List[Dict]:
        """Returns the list of cached vehicle dictionaries."""
        data = await self.read_cache(recover_if_corrupt=False)
        return data.get("vehicles", [])

    async def write_vehicles(self, vehicles: List[Dict], last_updated: Optional[str]) -> None:
        """Atomically writes vehicle data and timestamp to the cache file."""
        payload = {
            "last_updated": last_updated,
            "vehicles": vehicles,
        }
        async with self.lock:
            await self._write_unlocked(payload)

    async def update_vehicle_service_history(self, vin: str, service_histories: List[Dict]) -> bool:
        """Updates service_history for a single VIN inside the cache atomically."""
        target = self.cache_file
        async with self.lock:
            if not target.exists():
                _LOGGER.warning("Cache file does not exist; skipping cache update for service history.")
                return False

            try:
                async with aiofiles.open(target, "r", encoding="utf-8") as f:
                    content = await f.read()
                data = json.loads(content)
            except (IOError, json.JSONDecodeError) as e:
                _LOGGER.warning(f"Failed to read cache file while saving service history: {e}")
                return False

            matched = False
            for vehicle in data.get("vehicles", []):
                if vehicle.get("vin") == vin:
                    vehicle["service_history"] = service_histories
                    matched = True
                    break

            if not matched:
                _LOGGER.warning(f"VIN {vin} not found in cache file while saving service history.")
                return False

            try:
                await self._write_unlocked(data)
                return True
            except IOError as e:
                _LOGGER.error(f"Failed to write updated service history to cache: {e}")
                return False

    async def _write_unlocked(self, payload: Dict) -> None:
        target = self.cache_file
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = target.with_suffix(".tmp")
        async with aiofiles.open(tmp_file, "w", encoding="utf-8") as f:
            await f.write(json.dumps(payload, indent=2, default=str))
        await aiofiles.os.replace(tmp_file, target)


vehicle_cache = VehicleCacheRepository()
