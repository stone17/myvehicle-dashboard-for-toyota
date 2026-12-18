import logging

from fastapi import APIRouter, HTTPException

from ..update_checker import update_checker

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/version", tags=["version"])


@router.get("")
def get_version_status():
    """Returns the running version/commit, the last GitHub check result and whether to notify."""
    return update_checker.get_status()


@router.post("/check")
async def check_for_updates():
    """Checks GitHub for a newer version immediately (also allowed while automatic checks are off)."""
    try:
        return await update_checker.check_now()
    except Exception as e:
        _LOGGER.error(f"Manual update check failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Update check failed: {e}")


@router.post("/dismiss")
def dismiss_update():
    """Hides the notification for the currently available update until a newer one appears."""
    try:
        return update_checker.dismiss()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        _LOGGER.error(f"Failed to dismiss update notification: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to dismiss the update: {e}")
