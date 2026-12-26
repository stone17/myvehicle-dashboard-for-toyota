"""Replaces the database and brings everything that was derived from the old one in line."""

from pathlib import Path
from typing import Callable, Optional

from fastapi.concurrency import run_in_threadpool

from .cache_manager import vehicle_cache
from .database_transfer import database_transfer
from .fetcher import fetcher_service
from .mqtt_insights import NewTripTracker


class DatabaseImporter:
    """Replaces the database of the running dashboard. The trip tracker should be the one that sends the events."""

    @staticmethod
    async def _run(replace: Callable[[], dict], trip_tracker: Optional[NewTripTracker]) -> dict:
        def replace_silently() -> dict:
            with (trip_tracker or NewTripTracker()).database_replacement():
                return replace()

        counts = await run_in_threadpool(replace_silently)
        fetcher_service.forget_service_history_refresh()
        await vehicle_cache.clear_service_histories()
        return counts

    async def import_file(self, path: Path, trip_tracker: Optional[NewTripTracker] = None) -> dict:
        """Returns the number of imported records."""
        return await self._run(lambda: database_transfer.import_file(path), trip_tracker)

    async def restore_copy(self, name: str, trip_tracker: Optional[NewTripTracker] = None) -> dict:
        """Returns the number of restored records."""
        return await self._run(lambda: database_transfer.restore_copy(name), trip_tracker)


database_importer = DatabaseImporter()
