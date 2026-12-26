"""Replaces the database and brings everything that was derived from the old one in line."""

from pathlib import Path
from typing import Optional

from fastapi.concurrency import run_in_threadpool

from .cache_manager import vehicle_cache
from .database_transfer import database_transfer
from .fetcher import fetcher_service
from .mqtt_insights import NewTripTracker


class DatabaseImporter:
    """Import of a database file into the running dashboard."""

    @staticmethod
    def _replace(path: Path, trip_tracker: NewTripTracker) -> dict:
        with trip_tracker.database_replacement():
            return database_transfer.import_file(path)

    async def run(self, path: Path, trip_tracker: Optional[NewTripTracker] = None) -> dict:
        """Returns the number of imported records. The tracker should be the one that sends the events."""
        counts = await run_in_threadpool(self._replace, path, trip_tracker or NewTripTracker())
        fetcher_service.forget_service_history_refresh()
        await vehicle_cache.clear_service_histories()
        return counts


database_importer = DatabaseImporter()
