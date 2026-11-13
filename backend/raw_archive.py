import asyncio
import contextvars
import datetime
import json
import logging
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

import aiofiles

from . import config
from .config import config_manager

_LOGGER = logging.getLogger(__name__)

current_poll_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "current_poll_id", default=None
)
current_poll_updates: contextvars.ContextVar[Optional[Dict]] = contextvars.ContextVar(
    "current_poll_updates", default=None
)

RETENTION_SECONDS_MAP: Dict[str, int] = {
    "1_day": 86400,
    "1_week": 604800,
    "1_month": 2592000,
    "1_year": 31536000,
}


class RawResponseArchive:
    """Manages saving, retention cleanup, listing, and safe retrieval of raw API responses."""

    @property
    def raw_dir(self) -> Path:
        return config.DATA_DIR / "raw_responses"

    @staticmethod
    def start_poll(poll_suffix: str) -> None:
        """Initializes poll context variables for a new API session."""
        current_poll_id.set(
            f"{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_{poll_suffix}"
        )
        current_poll_updates.set(
            {"trips": [], "status_updated": False, "odometer": None, "warnings": []}
        )

    @staticmethod
    def _cleanup_old_responses(raw_dir: Path, max_age: int) -> None:
        if not raw_dir.exists():
            return
        now = time.time()
        for entry in raw_dir.iterdir():
            if entry.is_dir() and now - entry.stat().st_mtime > max_age:
                try:
                    shutil.rmtree(entry)
                except Exception as e:
                    _LOGGER.warning(f"Failed to delete expired raw response directory {entry}: {e}")

    async def save_raw_response(self, endpoint: str, response: dict) -> None:
        """Persists a single raw API response JSON payload if enabled in settings."""
        if not config_manager.settings.get("save_raw_responses", False):
            return

        poll_id = current_poll_id.get()
        if not poll_id:
            poll_id = f"{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}_unknown"
            current_poll_id.set(poll_id)

        poll_dir = self.raw_dir / poll_id
        poll_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_endpoint = "".join(c if c.isalnum() else "_" for c in endpoint).strip("_")
        filename = f"{timestamp}_{safe_endpoint}.json"

        try:
            async with aiofiles.open(poll_dir / filename, "w", encoding="utf-8") as f:
                await f.write(json.dumps(response, indent=2))
        except Exception as e:
            _LOGGER.warning(f"Failed to save raw response for {endpoint}: {e}")

    async def save_poll_metadata(self) -> None:
        """Persists poll summary metadata and applies retention pruning."""
        if not config_manager.settings.get("save_raw_responses", False):
            return

        poll_id = current_poll_id.get()
        updates = current_poll_updates.get()
        if not poll_id or not updates:
            return

        base_raw_dir = self.raw_dir
        poll_dir = base_raw_dir / poll_id
        poll_dir.mkdir(parents=True, exist_ok=True)

        metadata = {
            "poll_id": poll_id,
            "timestamp": datetime.datetime.now().isoformat(),
            "updates": updates,
        }
        try:
            async with aiofiles.open(poll_dir / "metadata.json", "w", encoding="utf-8") as f:
                await f.write(json.dumps(metadata, indent=2))
        except Exception as e:
            _LOGGER.warning(f"Failed to save poll metadata for {poll_id}: {e}")

        retention = config_manager.settings.get("raw_responses_retention", "always")
        max_age = RETENTION_SECONDS_MAP.get(retention)
        if max_age:
            loop = asyncio.get_running_loop()
            await loop.run_in_executor(None, self._cleanup_old_responses, base_raw_dir, max_age)

    def list_polls(self) -> List[Dict]:
        """Lists archived raw API poll directories and their file metadata."""
        base_dir = self.raw_dir
        if not base_dir.exists():
            return []

        polls: List[Dict] = []
        for poll_dir in base_dir.iterdir():
            if not poll_dir.is_dir():
                continue

            files = []
            trip_count = None
            metadata_obj = None

            meta_path = poll_dir / "metadata.json"
            if meta_path.exists():
                try:
                    with open(meta_path, "r", encoding="utf-8") as mf:
                        raw_meta = json.load(mf)
                    if isinstance(raw_meta, dict) and "updates" in raw_meta:
                        updates = raw_meta.get("updates") or {}
                        if "trips" in updates and isinstance(updates["trips"], list):
                            trip_count = len(updates["trips"])
                            metadata_obj = {"updates": {"trips": True if trip_count > 0 else []}}
                        else:
                            metadata_obj = {"updates": {}}
                except Exception as e:
                    _LOGGER.warning(f"Failed to read metadata.json in {poll_dir}: {e}")

            for json_file in poll_dir.glob("*.json"):
                if json_file.is_file():
                    stat = json_file.stat()
                    files.append({
                        "filename": json_file.name,
                        "size": stat.st_size,
                        "mtime": stat.st_mtime,
                    })

            files.sort(key=lambda item: item["filename"])
            polls.append({
                "poll_id": poll_dir.name,
                "mtime": poll_dir.stat().st_mtime,
                "files": files,
                "trip_count": trip_count,
                "metadata": metadata_obj,
            })

        polls.sort(key=lambda item: item["poll_id"], reverse=True)
        return polls

    @staticmethod
    def _sanitize_segment(segment: str) -> str:
        return "".join(c for c in segment if c.isalnum() or c in "._-")

    def resolve_poll_dir(self, poll_id: str) -> Path:
        """Resolves and validates a poll directory path against traversal attacks."""
        safe_poll_id = self._sanitize_segment(poll_id)
        base_dir = self.raw_dir.resolve()
        poll_dir = (base_dir / safe_poll_id).resolve()

        poll_dir.relative_to(base_dir)
        if poll_dir == base_dir:
            raise ValueError("Invalid poll directory path.")
        return poll_dir

    def resolve_response_file(self, poll_id: str, filename: str) -> Path:
        """Resolves and validates an archived JSON file path against traversal attacks."""
        poll_dir = self.resolve_poll_dir(poll_id)
        safe_filename = self._sanitize_segment(filename)
        file_path = (poll_dir / safe_filename).resolve()

        file_path.relative_to(poll_dir)
        if file_path == poll_dir:
            raise ValueError("Invalid raw response file path.")
        return file_path

    def create_poll_zip(self, poll_id: str) -> tuple[str, str]:
        """Creates a temporary ZIP archive of a poll directory, returning (temp_path, download_filename)."""
        poll_dir = self.resolve_poll_dir(poll_id)
        if not poll_dir.exists() or not poll_dir.is_dir():
            raise FileNotFoundError(f"Poll directory not found: {poll_id}")

        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
        temp_file.close()

        try:
            with zipfile.ZipFile(temp_file.name, "w", zipfile.ZIP_DEFLATED) as zip_file:
                for json_file in poll_dir.glob("*.json"):
                    if json_file.is_file():
                        zip_file.write(json_file, json_file.name)
        except Exception as e:
            try:
                os.unlink(temp_file.name)
            except OSError as unlink_err:
                _LOGGER.warning(f"Failed to remove temporary zip file '{temp_file.name}': {unlink_err}")
            raise RuntimeError(f"Failed to create zip file for poll {poll_dir.name}: {e}") from e

        return temp_file.name, f"{poll_dir.name}.zip"


raw_archive = RawResponseArchive()
