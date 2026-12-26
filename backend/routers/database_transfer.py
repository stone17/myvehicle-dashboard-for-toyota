import logging
from pathlib import Path
from typing import Optional

import aiofiles
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from .. import time_utils
from ..config import config_manager
from ..database_copies import database_copies
from ..database_importer import database_importer
from ..database_transfer import DatabaseTransferError, database_transfer
from ..mqtt_insights import NewTripTracker

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/database", tags=["database"])

UPLOAD_CONTENT_TYPE = "application/octet-stream"
MAX_UPLOAD_BYTES = 2 * 1024**3


def _http_error(action: str, error: Exception) -> HTTPException:
    if isinstance(error, DatabaseTransferError):
        _LOGGER.warning(f"Database {action} refused: {error}")
        return HTTPException(status_code=error.http_status, detail=str(error))
    _LOGGER.error(f"Database {action} failed: {error}", exc_info=error)
    return HTTPException(status_code=500, detail=f"Database {action} failed: {error}")


@router.get("/export")
def export_database():
    """Downloads a consistent copy of the whole database as an SQLite file."""
    try:
        path = database_transfer.export()
    except Exception as e:
        raise _http_error("export", e)
    return FileResponse(
        path,
        media_type="application/vnd.sqlite3",
        filename=f"toyota_dashboard_{time_utils.get_local_today(config_manager)}.db",
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


def _trip_tracker(request: Request) -> Optional[NewTripTracker]:
    mqtt_handler = getattr(request.app.state, "mqtt_handler", None)
    return mqtt_handler.trip_tracker if mqtt_handler else None


async def _save_upload(request: Request, path: Path) -> None:
    size = 0
    async with aiofiles.open(path, "wb") as f:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="The file is too large.")
            await f.write(chunk)


@router.post("/import")
async def import_database(request: Request):
    """Replaces the whole database with the SQLite file sent as the request body."""
    # Browsers only send this type across sites after a CORS preflight, which is not answered. So without
    # a login wall, another website still cannot replace the database.
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != UPLOAD_CONTENT_TYPE:
        raise HTTPException(status_code=415, detail=f"Send the file as {UPLOAD_CONTENT_TYPE}.")
    path = database_transfer.temp_file()
    try:
        await _save_upload(request, path)
        return await database_importer.import_file(path, _trip_tracker(request))
    except HTTPException:
        raise
    except Exception as e:
        raise _http_error("import", e)
    finally:
        path.unlink(missing_ok=True)


@router.get("/copies")
def list_copies():
    """The size of the database and the copies saved before imports, newest first."""
    try:
        return {"size_bytes": database_transfer.live_size_bytes(), "copies": database_copies.list()}
    except Exception as e:
        raise _http_error("copy list", e)


# PUT and DELETE: like the content type above, they keep other websites out when there is no login wall.
@router.put("/copies/{name}/restore")
async def restore_copy(name: str, request: Request):
    """Swaps the database and a saved copy."""
    try:
        return await database_importer.restore_copy(name, _trip_tracker(request))
    except Exception as e:
        raise _http_error("restore", e)


@router.delete("/copies/{name}")
def delete_copy(name: str):
    """Deletes a saved copy."""
    try:
        database_transfer.delete_copy(name)
        return {"message": "Copy deleted."}
    except Exception as e:
        raise _http_error("copy deletion", e)
