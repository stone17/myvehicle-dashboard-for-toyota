"""Login page, session endpoints and admin-only account management of the optional login wall."""

import logging
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from ..auth import ROLE_ADMIN, ROLE_VIEWER, AuthError, auth_manager
from .pages import render_page

_LOGGER = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])


class CredentialsRequest(BaseModel):
    username: str
    password: str


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


class UserCreateRequest(BaseModel):
    username: str
    password: str
    role: Literal["admin", "viewer"] = ROLE_VIEWER


class UserUpdateRequest(BaseModel):
    role: Optional[Literal["admin", "viewer"]] = None
    password: Optional[str] = None


def _http_error(error: AuthError) -> HTTPException:
    return HTTPException(status_code=error.http_status, detail=str(error))


def _current_user(request: Request) -> Optional[dict]:
    """The middleware's authenticated account, re-validated from the cookie on public routes."""
    return getattr(request.state, "user", None) or auth_manager.get_authenticated_user(request)


def _require_secure_mode() -> None:
    if auth_manager.allow_unsecure:
        text = auth_manager.login_off_text
        raise HTTPException(
            status_code=403,
            detail=f"User accounts are inactive because {text['reason']} (no login wall). {text['hint']} to enable them.",
        )


def _require_user(request: Request) -> dict:
    _require_secure_mode()
    user = _current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return user


def _require_admin(request: Request) -> dict:
    user = _require_user(request)
    if user["role"] != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Full access (admin) account required.")
    return user


def _session_payload(message: str, user: dict) -> dict:
    return {"message": message, "username": user["username"], "role": user["role"]}


# --- Pages & status ----------------------------------------------------------------------------


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: Optional[str] = None):
    """Sign-in / first admin setup page; redirects away when no login is needed."""
    if auth_manager.allow_unsecure or auth_manager.get_authenticated_user(request):
        target = auth_manager.sanitize_next_path(next)
        prefix = auth_manager.ingress_prefix(request)
        if prefix and not (target == prefix or target.startswith(f"{prefix}/")):
            target = f"{prefix}{target}"
        return RedirectResponse(url=target, status_code=303)
    return render_page(request, "login.html")


@router.get("/api/auth/status")
def auth_status(request: Request):
    """Login wall mode and the signed-in account (if any)."""
    allow_unsecure = auth_manager.allow_unsecure
    user = None if allow_unsecure else auth_manager.get_authenticated_user(request)
    payload = {
        "auth_required": not allow_unsecure,
        "allow_unsecure": allow_unsecure,
        "configured": auth_manager.configured,
        "authenticated": bool(user) or allow_unsecure,
        "username": user["username"] if user else None,
        "role": user["role"] if user else None,
    }
    if user and user.get("ingress"):
        payload["ingress"] = True
    return payload


# --- Session lifecycle -------------------------------------------------------------------------


@router.post("/api/auth/setup")
def setup_first_admin(body: CredentialsRequest, request: Request, response: Response):
    """Creates the initial full access account; only allowed while no account exists."""
    if auth_manager.allow_unsecure or auth_manager.configured:
        raise HTTPException(status_code=403, detail="Initial setup is not available.")
    try:
        user = auth_manager.users.create(body.username, body.password, ROLE_ADMIN, only_if_empty=True)
    except AuthError as e:
        raise _http_error(e)
    auth_manager.set_session_cookie(response, request, auth_manager.users.get(user["username"]))
    return _session_payload("Admin account created.", user)


@router.post("/api/auth/login")
def login(body: CredentialsRequest, request: Request, response: Response):
    """Verifies credentials (rate limited per client) and issues the session cookie."""
    _require_secure_mode()
    if not auth_manager.configured:
        raise HTTPException(status_code=400, detail="No account exists yet. Create the first admin account.")
    client_id = auth_manager.client_id(request)
    retry_after = auth_manager.rate_limiter.retry_after(client_id)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed sign-in attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
    user = auth_manager.users.verify_credentials(body.username, body.password)
    if user is None:
        auth_manager.rate_limiter.record_failure(client_id)
        _LOGGER.warning(f"Failed dashboard sign-in for {body.username[:64]!r} from {client_id}.")
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    auth_manager.rate_limiter.clear(client_id)
    auth_manager.set_session_cookie(response, request, user)
    _LOGGER.info(f"Dashboard account '{user['username']}' signed in from {client_id}.")
    return _session_payload("Signed in.", user)


@router.post("/api/auth/logout")
def logout(request: Request, response: Response):
    auth_manager.clear_session_cookie(response, request)
    return {"message": "Logged out."}


@router.post("/api/auth/password")
def change_own_password(body: PasswordChangeRequest, request: Request, response: Response):
    """Changes the signed-in account's password; other sessions of that account are signed out."""
    user = _require_user(request)
    if user.get("ingress"):
        raise HTTPException(
            status_code=403,
            detail="Password changes are managed in Home Assistant for Ingress sessions.",
        )
    if auth_manager.users.verify_credentials(user["username"], body.current_password) is None:
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    try:
        updated = auth_manager.users.update(user["username"], password=body.new_password)
    except AuthError as e:
        raise _http_error(e)
    auth_manager.set_session_cookie(response, request, updated)
    return _session_payload("Password changed.", updated)


# --- Account management (admin only) -----------------------------------------------------------


@router.get("/api/auth/users")
def list_users(request: Request):
    _require_admin(request)
    return auth_manager.users.list_users()


@router.post("/api/auth/users")
def create_user(body: UserCreateRequest, request: Request):
    _require_admin(request)
    try:
        return auth_manager.users.create(body.username, body.password, body.role)
    except AuthError as e:
        raise _http_error(e)


@router.patch("/api/auth/users/{username}")
def update_user(username: str, body: UserUpdateRequest, request: Request, response: Response):
    """Changes an account's role and/or resets its password (signing out that account's sessions)."""
    admin = _require_admin(request)
    try:
        updated = auth_manager.users.update(username, role=body.role, password=body.password)
    except AuthError as e:
        raise _http_error(e)
    if not admin.get("ingress") and updated["username"].lower() == admin["username"].lower():
        auth_manager.set_session_cookie(response, request, updated)
    return auth_manager.users.public_view(updated)


@router.delete("/api/auth/users/{username}")
def delete_user(username: str, request: Request, response: Response):
    admin = _require_admin(request)
    try:
        auth_manager.users.delete(username)
    except AuthError as e:
        raise _http_error(e)
    if not admin.get("ingress") and username.strip().lower() == admin["username"].lower():
        auth_manager.clear_session_cookie(response, request)
    return {"message": f"Account '{username}' deleted."}
