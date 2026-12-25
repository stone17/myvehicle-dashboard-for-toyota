import time
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from ..addon_options import addon_options
from ..auth import auth_manager

router = APIRouter(tags=["pages"])
TEMPLATES_DIR = Path(__file__).resolve().parent.parent.parent / "frontend" / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def get_cache_buster() -> int:
    return int(time.time())


def render_page(request: Request, name: str):
    """Renders a template with the cache buster and the signed-in account (None without a login wall)."""
    return templates.TemplateResponse(
        request=request,
        name=name,
        context={
            "cache_buster": get_cache_buster(),
            "current_user": getattr(request.state, "user", None),
            "allow_unsecure": auth_manager.allow_unsecure,
            "is_addon": addon_options.active,
        },
    )


@router.get("/", response_class=HTMLResponse)
async def read_root(request: Request):
    return render_page(request, "index.html")


@router.get("/settings", response_class=HTMLResponse)
async def read_settings(request: Request):
    return render_page(request, "settings.html")


@router.get("/trips", response_class=HTMLResponse)
async def read_trips(request: Request):
    return render_page(request, "trips.html")


@router.get("/analytics", response_class=HTMLResponse)
async def read_analytics_page(request: Request):
    return render_page(request, "analytics.html")


@router.get("/routes", response_class=HTMLResponse)
async def read_routes_page(request: Request):
    return render_page(request, "routes.html")


@router.get("/logs", response_class=HTMLResponse)
async def read_logs_page(request: Request):
    return render_page(request, "logs.html")


@router.get("/notifications", response_class=HTMLResponse)
async def read_notifications_page(request: Request):
    return render_page(request, "notifications.html")
