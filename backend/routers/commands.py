import logging

from fastapi import APIRouter, HTTPException, Request

from ..command_models import ClimateCommandRequest, LockCommandRequest, RefreshCommandRequest
from ..command_service import BaseRemoteCommand, RemoteCommandError, command_service

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/vehicles/{vin}/commands", tags=["commands"])


async def _execute(request: Request, vin: str, command: BaseRemoteCommand) -> dict:
    """Runs a remote command and maps domain errors to their HTTP status codes."""
    try:
        return await command_service.execute(
            vin, command, mqtt_handler=getattr(request.app.state, "mqtt_handler", None)
        )
    except RemoteCommandError as e:
        _LOGGER.warning(f"Remote command '{command.name}' for VIN {vin} refused: {e}")
        raise HTTPException(status_code=e.http_status, detail=str(e))
    except Exception as e:
        _LOGGER.error(f"Unexpected error during remote command '{command.name}' for VIN {vin}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="An internal error occurred while sending the command.")


@router.post("/lock")
async def lock_command(vin: str, body: LockCommandRequest, request: Request):
    """Locks or unlocks the doors or the trunk."""
    return await _execute(request, vin, body.to_command())


@router.post("/climate")
async def climate_command(vin: str, body: ClimateCommandRequest, request: Request):
    """Starts climate with bundled heater options, or stops it."""
    return await _execute(request, vin, body.to_command())


@router.post("/refresh")
async def refresh_command(vin: str, body: RefreshCommandRequest, request: Request):
    """Wakes the vehicle to refresh its lock or climate status."""
    return await _execute(request, vin, body.to_command())
