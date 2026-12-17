import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import database
from ..analytics import AnalyticsService
from ..config import config_manager

_LOGGER = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/dataset")
def get_analytics_dataset(
    vin: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    countries: Optional[str] = Query(None),
    min_distance_km: Optional[float] = Query(None, ge=0.0),
    max_distance_km: Optional[float] = Query(None, ge=0.0),
    time_of_day: str = Query("all"),
    db: Session = Depends(database.get_db),
):
    """Returns chronological per-trip and daily driving statistics for free-form graphing."""
    service = AnalyticsService(config_mgr=config_manager)
    try:
        return service.build_dataset(
            db=db,
            vin=vin,
            start_date=start_date,
            end_date=end_date,
            countries=countries,
            min_distance_km=min_distance_km,
            max_distance_km=max_distance_km,
            time_of_day=time_of_day,
        )
    except ValueError as err:
        _LOGGER.warning(f"Invalid analytics filter query parameter: {err}")
        raise HTTPException(status_code=400, detail=str(err))
    except Exception as err:
        _LOGGER.error(f"Unexpected error building analytics dataset for VIN {vin}: {err}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to build analytics dataset.")
