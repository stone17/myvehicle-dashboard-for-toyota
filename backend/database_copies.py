"""Copies of the database that are saved before an import replaces it."""

import datetime
import logging
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import List, Optional

from . import config
from .config import config_manager

_LOGGER = logging.getLogger(__name__)

DIRECTORY_NAME = "database_copies"
NAME_FORMAT = "%Y-%m-%d_%H-%M-%S-%f"  # UTC; sorts by age.
DEFAULT_COPIES_TO_KEEP = 3
MIN_COPIES_TO_KEEP = 1  # An import always stays reversible.
MAX_COPIES_TO_KEEP = 10


class DatabaseCopies:
    """The saved copies in the data directory. A copy is identified by its file name without the ending."""

    @property
    def directory(self) -> Path:
        return config.DATA_DIR / DIRECTORY_NAME

    @staticmethod
    def copies_to_keep() -> int:
        value = (config_manager.settings.get("database") or {}).get("copies_to_keep", DEFAULT_COPIES_TO_KEEP)
        try:
            return min(MAX_COPIES_TO_KEEP, max(MIN_COPIES_TO_KEEP, int(value)))
        except (TypeError, ValueError):
            _LOGGER.warning(f"Ignoring the invalid number of database copies to keep: {value!r}")
            return DEFAULT_COPIES_TO_KEEP

    @staticmethod
    def _saved_at(path: Path) -> Optional[datetime.datetime]:
        """When the copy was made; None for a file that is not one of ours."""
        try:
            return datetime.datetime.strptime(path.stem, NAME_FORMAT).replace(tzinfo=datetime.timezone.utc)
        except ValueError:
            return None

    def _paths(self) -> List[Path]:
        """All copies, newest first."""
        return sorted((path for path in self.directory.glob("*.db") if self._saved_at(path)), reverse=True)

    def find(self, name: str) -> Optional[Path]:
        return next((path for path in self._paths() if path.stem == name), None)

    def add(self, file: Path) -> Path:
        """Moves a finished file into the copies."""
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{datetime.datetime.now(datetime.timezone.utc).strftime(NAME_FORMAT)}.db"
        os.replace(file, path)
        return path

    def delete_surplus(self) -> None:
        """Deletes the oldest copies beyond the configured number."""
        for path in self._paths()[self.copies_to_keep():]:
            try:
                path.unlink()
                _LOGGER.info(f"Deleted the old database copy {path.name}.")
            except OSError as e:
                _LOGGER.error(f"Could not delete the old database copy {path}: {e}")

    @staticmethod
    def _trip_count(path: Path) -> Optional[int]:
        try:
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?immutable=1", uri=True)) as connection:
                connection.execute("PRAGMA trusted_schema=OFF")
                return connection.execute("SELECT COUNT(*) FROM trips").fetchone()[0]
        except sqlite3.Error as e:
            _LOGGER.warning(f"Could not read the database copy {path}: {e}")
            return None

    def list(self) -> List[dict]:
        return [
            {
                "name": path.stem,
                "saved_at": self._saved_at(path).isoformat(),
                "size_bytes": path.stat().st_size,
                "trips": self._trip_count(path),
            }
            for path in self._paths()
        ]


database_copies = DatabaseCopies()
