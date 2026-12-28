"""Export and import of the whole trip database as a plain SQLite file.

Both directions use SQLite's online backup, which copies a consistent state while the dashboard keeps
running. An import either replaces the whole content or, if it fails, changes nothing. The previous database
is kept as a copy (see database_copies.py).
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
from .database_copies import database_copies

_LOGGER = logging.getLogger(__name__)

SQLITE_HEADER = b"SQLite format 3\x00"
SQLITE_DONE = 101
TEMP_PREFIX = "db_transfer_"
LOCK_TIMEOUT_SECONDS = 30
LEFTOVER_AGE_SECONDS = 24 * 3600
# Columns a table cannot do without; init_db() adds the ones that later versions introduced.
REQUIRED_COLUMNS = {
    database.Trip: {"id", "vin", "start_timestamp"},
    database.VehicleReading: {"id", "vin", "timestamp", "odometer"},
}
# Tables that SQLite creates by itself, e.g. when someone ran ANALYZE.
SQLITE_TABLES = {"sqlite_sequence", "sqlite_stat1", "sqlite_stat4"}
STORED_MODELS = (database.Trip, database.VehicleReading, database.ServiceHistory)


class DatabaseTransferError(Exception):
    """Base class of export and import failures (carries the HTTP status the API answers with)."""

    http_status = 500


class InvalidDatabaseError(DatabaseTransferError):
    """The uploaded file is not a usable database of this dashboard."""

    http_status = 400


class DatabaseBusyError(DatabaseTransferError):
    """The database stayed locked, e.g. by a long-running trip import."""

    http_status = 503


class UnknownCopyError(DatabaseTransferError):
    """There is no saved copy with this name."""

    http_status = 404


class DatabaseFileValidator:
    """Checks a file before anything is replaced."""

    @classmethod
    def summary(cls, path: Path, own_copy: bool = False) -> dict:
        """Returns the number of records of each kind; raises InvalidDatabaseError if the file is unusable.

        A copy that the dashboard made itself may contain additional tables that someone added.
        """
        with open(path, "rb") as f:
            if f.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
                raise InvalidDatabaseError("This file is not an SQLite database.")
        try:
            # immutable: the file is our own temporary copy, and SQLite must not create files next to it.
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?immutable=1", uri=True)) as connection:
                connection.execute("PRAGMA trusted_schema=OFF")
                if not own_copy:
                    cls._check_objects(connection)
                cls._check_schema(connection)
                problem = connection.execute("PRAGMA integrity_check(1)").fetchone()[0]
                if problem != "ok":
                    raise InvalidDatabaseError(f"The database file is damaged: {problem}")
                counts = cls.counts(connection)
        except sqlite3.Error as e:
            raise InvalidDatabaseError(f"The database file cannot be read: {e}") from e
        if not any(counts.values()):
            raise InvalidDatabaseError("The database file contains no trips, readings or service records.")
        return counts

    @staticmethod
    def _columns(connection: sqlite3.Connection, model) -> set:
        """Column names of the model's table in the file; empty if the table is missing."""
        return {row[1] for row in connection.execute(f'PRAGMA table_info("{model.__tablename__}")')}

    @classmethod
    def _count(cls, connection: sqlite3.Connection, model) -> int:
        if not cls._columns(connection, model):
            return 0
        return connection.execute(f'SELECT COUNT(*) FROM "{model.__tablename__}"').fetchone()[0]

    @classmethod
    def counts(cls, connection: sqlite3.Connection) -> dict:
        return {
            "trips": cls._count(connection, database.Trip),
            "readings": cls._count(connection, database.VehicleReading),
            "service_records": cls._count(connection, database.ServiceHistory),
        }

    @staticmethod
    def _check_objects(connection: sqlite3.Connection) -> None:
        """Refuses everything the dashboard never creates: triggers, views, virtual and unknown tables."""
        known_tables = set(database.Base.metadata.tables) | SQLITE_TABLES
        for kind, name, root_page, sql in connection.execute("SELECT type, name, rootpage, sql FROM sqlite_master"):
            if kind == "table" and (not root_page or (sql or "").upper().startswith("CREATE VIRTUAL")):
                kind = "virtual table"
            if kind == "index" or (kind == "table" and name.lower() in known_tables):
                continue
            raise InvalidDatabaseError(
                f"This is not a database of this dashboard: it contains the unexpected {kind} '{name}'."
            )

    @classmethod
    def _check_schema(cls, connection: sqlite3.Connection) -> None:
        for model in STORED_MODELS:
            table = model.__table__
            columns = cls._columns(connection, model)
            if not columns:
                if model is database.ServiceHistory:
                    continue  # Older versions did not have it; init_db() creates it.
                raise InvalidDatabaseError(f"This is not a database of this dashboard: the table '{table.name}' is missing.")
            required = REQUIRED_COLUMNS.get(model) or {column.name for column in table.columns}
            missing = required - columns
            if missing:
                raise InvalidDatabaseError(
                    f"This is not a database of this dashboard: '{table.name}' lacks {', '.join(sorted(missing))}."
                )


class DatabaseTransfer:
    """Copies the live database to a file and back."""

    def __init__(self):
        self._lock = threading.Lock()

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

    def _write_live(self, path: Path) -> None:
        with closing(sqlite3.connect(path)) as source, self._live_connection() as live:
            source.execute("PRAGMA trusted_schema=OFF")
            # The journal mode is part of the file: without this, a WAL file would switch the live database.
            source.execute("PRAGMA journal_mode=DELETE")
            self._copy(source, live)

    @staticmethod
    def _upgrade_live() -> None:
        """Adds what an older version did not have yet, and makes sure that the dashboard can read the result."""
        database.db_manager.init_db()
        with closing(database.SessionLocal()) as db:
            for model in STORED_MODELS:
                db.query(model).first()

    def _replace_live(self, path: Path, previous: Path) -> None:
        """Replaces the live database, or raises and leaves it as saved in 'previous'."""
        try:
            self._write_live(path)
        except Exception:
            previous.unlink(missing_ok=True)  # Nothing was replaced.
            raise
        try:
            self._upgrade_live()
        except Exception as e:
            _LOGGER.error(f"The new database is not usable, going back to the previous one: {e}", exc_info=True)
            try:
                self._write_live(previous)
            except Exception as revert_error:
                _LOGGER.critical(f"Could not go back to the previous database {previous}: {revert_error}", exc_info=True)
                raise DatabaseTransferError(
                    "The new database is not usable, and going back failed. Restore the newest saved copy."
                ) from revert_error
            previous.unlink(missing_ok=True)
            raise InvalidDatabaseError(f"The database is not usable, so the previous one was kept: {e}") from e

    def _import(self, path: Path, own_copy: bool = False) -> dict:
        """Replaces the live database with the file and saves the previous one as a copy. Needs the lock."""
        counts = DatabaseFileValidator.summary(path, own_copy)
        with self._live_connection() as live:
            had_data = any(DatabaseFileValidator.counts(live).values())
        previous = database_copies.add(self.export())
        self._replace_live(path, previous)
        if not had_data:
            previous.unlink(missing_ok=True)
        return counts

    def import_file(self, path: Path) -> dict:
        """Replaces the live database with an uploaded file; returns the number of records of each kind."""
        with self._lock:
            counts = self._import(path)
            database_copies.delete_surplus()
        _LOGGER.warning(
            f"Imported a database with {counts['trips']} trips, {counts['readings']} readings and "
            f"{counts['service_records']} service records."
        )
        return counts

    @staticmethod
    def _find_copy(name: str) -> Path:
        path = database_copies.find(name)
        if path is None:
            raise UnknownCopyError("This copy does not exist anymore.")
        return path

    def restore_copy(self, name: str) -> dict:
        """Swaps the live database and a saved copy, so this can be undone and needs no more space."""
        with self._lock:
            path = self._find_copy(name)
            counts = self._import(path, own_copy=True)
            path.unlink(missing_ok=True)
        _LOGGER.warning(f"Restored the database copy {name} with {counts['trips']} trips.")
        return counts

    def delete_copy(self, name: str) -> None:
        with self._lock:
            self._find_copy(name).unlink()
        _LOGGER.info(f"Deleted the database copy {name}.")

    def overview(self) -> dict:
        """The size of the database and the saved copies; waits for a running import, which changes both."""
        with self._lock:
            return {
                "size_bytes": Path(database.engine.url.database).stat().st_size,
                "copies": database_copies.list(),
            }


database_transfer = DatabaseTransfer()
