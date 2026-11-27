import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

router = APIRouter(tags=["pages"])
TEMPLATES_DIR = Path(__file__).resolve().parent.parent.parent / "frontend" / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def get_cache_buster() -> int:
    return int(time.time())


@router.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return templates.TemplateResponse(
        request=request, name="index.html", context={"cache_buster": get_cache_buster()}
    )


@router.get("/settings", response_class=HTMLResponse)
async def read_settings(request: Request):
    return templates.TemplateResponse(
        request=request, name="settings.html", context={"cache_buster": get_cache_buster()}
    )


@router.get("/trips", response_class=HTMLResponse)
async def read_trips(request: Request):
    return templates.TemplateResponse(
        request=request, name="trips.html", context={"cache_buster": get_cache_buster()}
    )


@router.get("/analytics", response_class=HTMLResponse)
async def read_analytics_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="analytics.html", context={"cache_buster": get_cache_buster()}
    )


@router.get("/logs", response_class=HTMLResponse)
async def read_logs_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="logs.html", context={"cache_buster": get_cache_buster()}
    )


@router.get("/notifications", response_class=HTMLResponse)
async def read_notifications_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="notifications.html", context={"cache_buster": get_cache_buster()}
    )
