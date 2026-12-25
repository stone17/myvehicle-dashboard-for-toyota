"""Export and import of the whole trip database as a plain SQLite file.

Both directions use SQLite's online backup, which copies a consistent state while the dashboard keeps
running. An import either replaces the whole content or, if it fails, changes nothing.
"""

import logging
import os
import sqlite3
import tempfile
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterator

from . import config, database

_LOGGER = logging.getLogger(__name__)

SQLITE_HEADER = b"SQLite format 3\x00"
SQLITE_DONE = 101
TEMP_PREFIX = "db_transfer_"
SAFETY_COPY_FILENAME = "before_import.db"
LOCK_TIMEOUT_SECONDS = 30
LEFTOVER_AGE_SECONDS = 24 * 3600
# Columns a trips table cannot do without; init_db() adds the ones that later versions introduced.
REQUIRED_TRIP_COLUMNS = {"id", "vin", "start_timestamp"}


class DatabaseTransferError(Exception):
    """Base class of export and import failures (carries the HTTP status the API answers with)."""

    http_status = 500


class InvalidDatabaseError(DatabaseTransferError):
    """The uploaded file is not a usable database of this dashboard."""

    http_status = 400


class DatabaseBusyError(DatabaseTransferError):
    """The database stayed locked, e.g. by a long-running trip import."""

    http_status = 503


class DatabaseFileValidator:
    """Checks an uploaded file before anything is replaced."""

    @classmethod
    def summary(cls, path: Path) -> dict:
        """Returns the number of trips and readings; raises InvalidDatabaseError if the file is unusable."""
        with open(path, "rb") as f:
            if f.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
                raise InvalidDatabaseError("This file is not an SQLite database.")
        try:
            # immutable: the file is our own temporary copy, and SQLite must not create files next to it.
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?immutable=1", uri=True)) as connection:
                connection.execute("PRAGMA trusted_schema=OFF")
                cls._check_schema(connection)
                problem = connection.execute("PRAGMA integrity_check(1)").fetchone()[0]
                if problem != "ok":
                    raise InvalidDatabaseError(f"The database file is damaged: {problem}")
                counts = {
                    "trips": connection.execute("SELECT COUNT(*) FROM trips").fetchone()[0],
                    "readings": connection.execute("SELECT COUNT(*) FROM readings").fetchone()[0],
                }
        except sqlite3.Error as e:
            raise InvalidDatabaseError(f"The database file cannot be read: {e}") from e
        if not any(counts.values()):
            raise InvalidDatabaseError("The database file contains no trips and no readings.")
        return counts

    @staticmethod
    def _check_schema(connection: sqlite3.Connection) -> None:
        # The dashboard never creates triggers or views; they could run code on later writes.
        extras = connection.execute("SELECT type, name FROM sqlite_master WHERE type NOT IN ('table', 'index')").fetchall()
        if extras:
            raise InvalidDatabaseError(f"The database file contains an unexpected {extras[0][0]} '{extras[0][1]}'.")
        for model in (database.Trip, database.VehicleReading, database.ServiceHistory):
            table = model.__table__
            columns = {row[1] for row in connection.execute(f'PRAGMA table_info("{table.name}")')}
            if not columns:
                if model is database.ServiceHistory:
                    continue  # Older versions did not have it; init_db() creates it.
                raise InvalidDatabaseError(f"This is not a database of this dashboard: the table '{table.name}' is missing.")
            required = REQUIRED_TRIP_COLUMNS if model is database.Trip else {column.name for column in table.columns}
            missing = required - columns
            if missing:
                raise InvalidDatabaseError(
                    f"This is not a database of this dashboard: '{table.name}' lacks {', '.join(sorted(missing))}."
                )


class DatabaseTransfer:
    """Copies the live database to a file and back."""

    def __init__(self):
        self._lock = threading.Lock()

    @property
    def safety_copy_path(self) -> Path:
        """The database as it was before the last import."""
        return config.DATA_DIR / SAFETY_COPY_FILENAME

    @staticmethod
    def _delete_leftovers() -> None:
        """Removes old temporary files, e.g. of a download during which the dashboard was stopped."""
        for path in config.DATA_DIR.glob(f"{TEMP_PREFIX}*"):
            try:
                if time.time() - path.stat().st_mtime > LEFTOVER_AGE_SECONDS:
                    path.unlink()
            except OSError as e:
                _LOGGER.warning(f"Could not delete the old temporary file {path}: {e}")

    @classmethod
    def temp_file(cls) -> Path:
        """An empty temporary file in the data directory, as /tmp may be too small. The caller deletes it."""
        cls._delete_leftovers()
        handle, path = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix=".db", dir=config.DATA_DIR)
        os.close(handle)
        return Path(path)

    @staticmethod
    @contextmanager
    def _live_connection() -> Iterator[sqlite3.Connection]:
        pooled = database.engine.raw_connection()
        try:
            yield pooled.driver_connection
        finally:
            pooled.close()

    @staticmethod
    def _copy(source: sqlite3.Connection, target: sqlite3.Connection) -> None:
        """Copies everything in one step. SQLite rolls the target back if this does not complete."""
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS

        def stop_waiting(status: int, _remaining: int, _total: int) -> None:
            if status != SQLITE_DONE and time.monotonic() > deadline:
                raise DatabaseBusyError("The database is busy, e.g. because trips are being fetched. Try again later.")

        source.backup(target, progress=stop_waiting)

    def _copy_live_to(self, path: Path) -> None:
        with self._live_connection() as live, closing(sqlite3.connect(path)) as target:
            self._copy(live, target)

    def export(self) -> Path:
        """Writes the live database to a temporary file, which the caller deletes."""
        path = self.temp_file()
        try:
            self._copy_live_to(path)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return path

    def import_file(self, path: Path) -> dict:
        """Replaces the live database with the file; the previous content is kept as before_import.db."""
        counts = DatabaseFileValidator.summary(path)
        with self._lock:
            safety_copy = self.export()
            os.replace(safety_copy, self.safety_copy_path)
            with closing(sqlite3.connect(path)) as source, self._live_connection() as live:
                self._copy(source, live)
            database.db_manager.init_db()  # Adds what an older version did not have yet.
        _LOGGER.warning(
            f"Imported a database with {counts['trips']} trips and {counts['readings']} readings. "
            f"The previous database was saved as {self.safety_copy_path}."
        )
        return counts


database_transfer = DatabaseTransfer()
