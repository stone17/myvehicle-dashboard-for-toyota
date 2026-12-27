"""Global login wall and role enforcement for every HTTP request (pure ASGI middleware)."""

import logging
import urllib.parse
from typing import Optional

from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

from .auth import ROLE_VIEWER, UNSAFE_METHODS, auth_manager

_LOGGER = logging.getLogger(__name__)

READ_METHODS = {"GET", "HEAD"}

# C-struct-like access rules: which paths are public and which a view-only account may not use.
ACCESS_RULES = {
    "public_read_prefixes": ("/static/",),
    "public_read_paths": {"/favicon.ico", "/login", "/api/auth/status"},
    "public_write_paths": {"/api/auth/login", "/api/auth/setup", "/api/auth/logout"},
    "viewer_write_paths": {"/api/auth/logout", "/api/auth/password"},
    "viewer_blocked_pages": {"/logs"},
    "viewer_blocked_api_paths": {
        "/api/credentials",
        "/api/logs",
        "/api/raw_responses",
        "/api/geocode_status",
        "/api/weather_status",
        "/api/auth/users",
    },
    "viewer_blocked_api_prefixes": ("/api/raw_responses/", "/api/auth/users/", "/api/database/"),
}

DENIAL_DETAILS = {
    "auth_required": "Authentication required.",
    "cross_origin": "Cross-origin request blocked.",
    "admin_required": "Full access (admin) account required.",
    "view_only": "View-only account cannot perform this action.",
}


class AuthMiddleware:
    """Requires a signed-in account unless ALLOW_UNSECURE=true and restricts view-only accounts."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        request.state.user = None
        denial = self.evaluate(request)
        if denial is not None:
            await denial(scope, receive, send)
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _deny(detail_key: str, status_code: int) -> JSONResponse:
        return JSONResponse({"detail": DENIAL_DETAILS[detail_key]}, status_code=status_code)

    @staticmethod
    def is_api(path: str) -> bool:
        return path == "/api" or path.startswith("/api/")

    @staticmethod
    def is_public(method: str, path: str) -> bool:
        if method in READ_METHODS:
            return path in ACCESS_RULES["public_read_paths"] or path.startswith(ACCESS_RULES["public_read_prefixes"])
        return method == "POST" and path in ACCESS_RULES["public_write_paths"]

    @staticmethod
    def login_redirect(request: Request) -> RedirectResponse:
        target = auth_manager.prefixed_path(request, request.url.path) + (
            f"?{request.url.query}" if request.url.query else ""
        )
        safe_next = auth_manager.sanitize_next_path(target)
        login_url = auth_manager.prefixed_path(request, f"/login?next={urllib.parse.quote(safe_next, safe='')}")
        return RedirectResponse(url=login_url, status_code=303)

    def evaluate(self, request: Request) -> Optional[Response]:
        """Returns the response that denies the request, or None to let it through."""
        if auth_manager.allow_unsecure:
            return None
        method = request.method.upper()
        path = request.url.path
        if self.is_public(method, path):
            return None if auth_manager.check_same_origin(request) else self._deny("cross_origin", 403)

        user = auth_manager.get_authenticated_user(request)
        if user is None:
            if self.is_api(path) or method not in READ_METHODS:
                return self._deny("auth_required", 401)
            return self.login_redirect(request)
        request.state.user = user

        if not auth_manager.check_same_origin(request):
            _LOGGER.warning(f"Blocked cross-origin {method} {path} (Origin: {request.headers.get('origin')}).")
            return self._deny("cross_origin", 403)
        if user["role"] == ROLE_VIEWER:
            return self.evaluate_viewer(request, method, path)
        return None

    def evaluate_viewer(self, request: Request, method: str, path: str) -> Optional[Response]:
        if method in UNSAFE_METHODS:
            return None if path in ACCESS_RULES["viewer_write_paths"] else self._deny("view_only", 403)
        if path in ACCESS_RULES["viewer_blocked_pages"]:
            return RedirectResponse(url=auth_manager.prefixed_path(request, "/"), status_code=303)
        if path in ACCESS_RULES["viewer_blocked_api_paths"] or path.startswith(
            ACCESS_RULES["viewer_blocked_api_prefixes"]
        ):
            return self._deny("admin_required", 403)
        return None
