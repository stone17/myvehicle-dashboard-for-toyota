"""Login wall, multi-user roles and the ALLOW_UNSECURE remote control lockout."""

import json
import re
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from backend import auth as auth_module
from backend.auth import (
    SESSION_COOKIE_NAME,
    AccountNotFoundError,
    AccountValidationError,
    AuthManager,
    LoginRateLimiter,
    PasswordHasher,
    SessionTokenSigner,
    SetupClosedError,
    auth_manager,
)
from backend.command_models import LockCommandRequest
from backend.command_service import RemoteControlDisabledError, command_service
from backend.mqtt import MqttHandler
from conftest import TEST_ACCOUNTS, make_client
from toyota_fakes import VIN

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "frontend" / "templates"
ADMIN = TEST_ACCOUNTS["admin"]
VIEWER = TEST_ACCOUNTS["viewer"]
UNSECURE_TEXT = "ALLOW_UNSECURE"


def session_token(response):
    """The session token a response sets (parsed from Set-Cookie), or None."""
    for header in response.headers.get_list("set-cookie"):
        match = re.match(rf"{SESSION_COOKIE_NAME}=([^;]*)", header)
        if match:
            return match.group(1).strip('"') or None
    return None


def session_set_cookie(response) -> str:
    return next(h for h in response.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE_NAME))


def users_file(data_dir) -> dict:
    return json.loads((data_dir / "dashboard_users.json").read_text(encoding="utf-8"))


async def is_signed_in(token) -> bool:
    """True when the token still authenticates a protected API call."""
    async with make_client(token=token) as ac:
        return (await ac.get("/api/config")).status_code == 200


@pytest.fixture
def unsecure(monkeypatch):
    monkeypatch.setenv("ALLOW_UNSECURE", "true")


@pytest.fixture
def admin_account(test_data_dir):
    auth_manager.users.create(ADMIN["username"], ADMIN["password"], "admin")
    return ADMIN


# --- Unit: mode, helpers, hashing, tokens, rate limiting ---------------------------------------


@pytest.mark.parametrize("name", ["ALLOW_UNSECURE", "ALLOW_INSECURE"])
@pytest.mark.parametrize("value, expected", [("1", True), ("TRUE", True), ("yes", True), ("On", True),
                                             ("false", False), ("0", False), ("", False)])
def test_allow_unsecure_reads_both_spellings(monkeypatch, name, value, expected):
    monkeypatch.setenv(name, value)
    assert auth_manager.allow_unsecure is expected


def test_login_wall_active_by_default():
    assert auth_manager.allow_unsecure is False


@pytest.mark.parametrize(
    "next_param, expected",
    [
        ("/trips?vin=1", "/trips?vin=1"),
        ("/settings#remote", "/settings#remote"),
        ("//evil.com", "/"),
        ("/\\evil.com", "/"),
        ("https://evil.com", "/"),
        ("/login", "/"),
        ("/login?next=/x", "/"),
        ("", "/"),
        (None, "/"),
        ("javascript:alert(1)", "/"),
    ],
)
def test_sanitize_next_path_blocks_open_redirects(next_param, expected):
    assert AuthManager.sanitize_next_path(next_param) == expected


@pytest.mark.parametrize(
    "raw, hours", [(None, 168), ("24", 24), ("0", 1), ("99999", 8760), ("abc", 168)]
)
def test_session_ttl_hours_clamped(monkeypatch, raw, hours):
    if raw is not None:
        monkeypatch.setenv("SESSION_TTL_HOURS", raw)
    assert auth_manager.session_ttl_seconds == hours * 3600


def test_password_hasher_uses_pbkdf2_with_random_salt():
    assert auth_module.PBKDF2_ITERATIONS == 600_000
    first = PasswordHasher.hash_password("correct horse")
    second = PasswordHasher.hash_password("correct horse")
    assert first["salt"] != second["salt"] and first["password_hash"] != second["password_hash"]
    assert len(bytes.fromhex(first["salt"])) == 16
    assert PasswordHasher.verify("correct horse", first) is True
    assert PasswordHasher.verify("wrong horse!", first) is False
    assert PasswordHasher.verify("x", {"username": "broken"}) is False


def test_password_hash_verifies_with_its_stored_iteration_count(monkeypatch):
    stored = PasswordHasher.hash_password("correct horse")
    monkeypatch.setattr(PasswordHasher, "iterations", 2_000)
    assert PasswordHasher.verify("correct horse", stored) is True


def test_session_token_roundtrip_tamper_and_expiry():
    signer = SessionTokenSigner()
    token = signer.sign({"username": "Alice", "session_generation": 3}, ttl_seconds=60, now=1_000)
    payload = signer.verify(token, now=1_030)
    assert payload == {"u": "alice", "iat": 1_000, "exp": 1_060, "gen": 3}

    body, signature = token.split(".")
    assert signer.verify(token, now=1_060) is None
    assert signer.verify(f"{body}.{signature[:-2]}AA", now=1_030) is None
    forged_body = signer._b64encode(json.dumps({"u": "alice", "iat": 1, "exp": 10**10, "gen": 3}).encode())
    assert signer.verify(f"{forged_body}.{signature}", now=1_030) is None
    for malformed in (None, "", "abc", "a.b.c", "!!.??"):
        assert signer.verify(malformed) is None


def test_session_signing_key_is_domain_separated_from_secrets_key():
    cipher = SimpleNamespace(load_key=lambda: b"raw-fernet-key")
    key = SessionTokenSigner(cipher=cipher).key
    assert key != b"raw-fernet-key" and len(key) == 32


def test_rate_limiter_sliding_window():
    limiter = LoginRateLimiter(max_attempts=5, window_seconds=300)
    for i in range(4):
        limiter.record_failure("1.2.3.4", now=1_000 + i)
    assert limiter.retry_after("1.2.3.4", now=1_010) == 0
    limiter.record_failure("1.2.3.4", now=1_010)
    assert 0 < limiter.retry_after("1.2.3.4", now=1_011) <= 300
    assert limiter.retry_after("5.6.7.8", now=1_011) == 0
    assert limiter.retry_after("1.2.3.4", now=1_400) == 0
    limiter.record_failure("1.2.3.4", now=1_401)
    limiter.clear("1.2.3.4")
    assert limiter.retry_after("1.2.3.4", now=1_402) == 0


# --- Unit: account repository ------------------------------------------------------------------


def test_repository_validation_and_case_insensitive_uniqueness(test_data_dir):
    repo = auth_manager.users
    repo.create("Alice", "password-1", "admin")
    with pytest.raises(AccountValidationError, match="already exists"):
        repo.create("alice", "password-2", "viewer")
    for bad_name in ("", "a" * 65, "bad name", "semi;colon", None):
        with pytest.raises(AccountValidationError):
            repo.create(bad_name, "password-1", "viewer")
    with pytest.raises(AccountValidationError, match="at least 8"):
        repo.create("bob", "short", "viewer")
    with pytest.raises(AccountValidationError, match="Role"):
        repo.create("bob", "password-1", "root")
    assert repo.get("ALICE")["username"] == "Alice"
    assert not (test_data_dir / "dashboard_users.json.tmp").exists()
    if auth_module.os.name != "nt":
        assert ((test_data_dir / "dashboard_users.json").stat().st_mode & 0o777) == 0o600


def test_repository_update_and_delete_errors(test_data_dir):
    repo = auth_manager.users
    repo.create("admin1", "password-1", "admin")
    with pytest.raises(AccountNotFoundError):
        repo.update("ghost", role="viewer")
    with pytest.raises(AccountNotFoundError):
        repo.delete("ghost")
    unchanged = repo.update("admin1")
    assert unchanged["session_generation"] == 1


def test_initial_setup_is_atomic(test_data_dir):
    auth_manager.users.create("first", "password-1", "admin", only_if_empty=True)
    with pytest.raises(SetupClosedError) as exc:
        auth_manager.users.create("second", "password-2", "admin", only_if_empty=True)
    assert exc.value.http_status == 403
    assert [u["username"] for u in auth_manager.users.list_users()] == ["first"]


def test_env_bootstrap_requires_both_values_and_min_length(test_data_dir, monkeypatch, caplog):
    monkeypatch.setenv("DASHBOARD_ADMIN_USER", "boss")
    assert auth_manager.configured is False
    monkeypatch.setenv("DASHBOARD_ADMIN_PASSWORD", "short")
    assert auth_manager.configured is False
    assert "Could not bootstrap" in caplog.text
    monkeypatch.setenv("DASHBOARD_ADMIN_PASSWORD", "long-enough-1")
    assert auth_manager.configured is True
    assert auth_manager.users.get("boss")["role"] == "admin"
    monkeypatch.setenv("DASHBOARD_ADMIN_USER", "other")
    assert auth_manager.users.bootstrap_from_env() is False
    assert auth_manager.users.get("other") is None


@pytest.mark.asyncio
async def test_corrupt_accounts_file_denies_sessions_and_logs(client, test_data_dir, caplog):
    (test_data_dir / "dashboard_users.json").write_text("{not json", encoding="utf-8")
    assert (await client.get("/api/config")).status_code == 401
    assert "Could not read dashboard accounts" in caplog.text
    (test_data_dir / "dashboard_users.json").write_text('{"users": "nope"}', encoding="utf-8")
    assert auth_manager.users.list_users() == [] and auth_manager.configured is False


# --- Unauthenticated access with the login wall active -----------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["/", "/trips", "/analytics", "/routes", "/notifications", "/settings", "/logs"])
async def test_pages_redirect_to_login(unauth_client, route):
    response = await unauth_client.get(route)
    assert response.status_code == 303
    assert response.headers["location"] == f"/login?next={urllib.parse.quote(route, safe='')}"


@pytest.mark.asyncio
async def test_redirect_keeps_query_string(unauth_client):
    response = await unauth_client.get("/trips?vin=ABC&x=1")
    assert response.headers["location"] == "/login?next=" + urllib.parse.quote("/trips?vin=ABC&x=1", safe="")


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["/static/js/apiClient.js", "/static/css/login.css", "/login", "/api/auth/status"])
async def test_public_routes_need_no_session(unauth_client, route):
    response = await unauth_client.get(route)
    assert response.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, route",
    [
        ("GET", "/api/config"),
        ("GET", "/api/vehicles"),
        ("GET", "/api/trips?vin=X"),
        ("GET", "/api/credentials"),
        ("GET", "/api/logs"),
        ("GET", "/api/raw_responses"),
        ("GET", "/api/version"),
        ("GET", "/api/auth/users"),
        ("POST", "/api/config"),
        ("POST", "/api/force_poll"),
        ("POST", "/api/auth/password"),
        ("POST", f"/api/vehicles/{VIN}/commands/lock"),
        ("DELETE", "/api/auth/users/testadmin"),
    ],
)
async def test_protected_api_returns_401(unauth_client, method, route):
    response = await unauth_client.request(method, route)
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required."}


@pytest.mark.asyncio
async def test_status_reports_login_wall(unauth_client, admin_account):
    body = (await unauth_client.get("/api/auth/status")).json()
    assert body == {
        "auth_required": True,
        "allow_unsecure": False,
        "configured": True,
        "authenticated": False,
        "username": None,
        "role": None,
    }


@pytest.mark.asyncio
async def test_login_page_renders_and_redirects_when_signed_in(client, unauth_client):
    page = await unauth_client.get("/login")
    assert 'id="login-form"' in page.text and "login.js" in page.text
    for next_param, target in (("/trips", "/trips"), ("//evil.com", "/"), ("https://evil.com", "/"), ("/login", "/")):
        response = await client.get("/login", params={"next": next_param})
        assert response.status_code == 303
        assert response.headers["location"] == target


# --- First-time setup and environment bootstrap ------------------------------------------------


@pytest.mark.asyncio
async def test_initial_setup_creates_hashed_admin(unauth_client, test_data_dir):
    assert (await unauth_client.get("/api/auth/status")).json()["configured"] is False
    assert (await unauth_client.post("/api/auth/login", json={"username": "a", "password": "password-1"})).status_code == 400

    short = await unauth_client.post("/api/auth/setup", json={"username": "owner", "password": "short"})
    assert short.status_code == 400 and "8 characters" in short.json()["detail"]
    bad_name = await unauth_client.post("/api/auth/setup", json={"username": "bad name!", "password": "password-1"})
    assert bad_name.status_code == 400

    response = await unauth_client.post("/api/auth/setup", json={"username": "Owner", "password": "owner-secret-1"})
    assert response.status_code == 200
    assert response.json() == {"message": "Admin account created.", "username": "Owner", "role": "admin"}
    cookie = session_set_cookie(response)
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower() and "Path=/" in cookie
    assert "Secure" not in cookie

    stored = users_file(test_data_dir)
    raw = (test_data_dir / "dashboard_users.json").read_text(encoding="utf-8")
    assert "owner-secret-1" not in raw
    user = stored["users"][0]
    assert user["role"] == "admin" and user["session_generation"] == 1
    assert user["hash_algorithm"] == "pbkdf2_sha256" and len(user["salt"]) == 32
    assert set(user) >= {"username", "role", "password_hash", "salt", "session_generation", "created_at"}

    assert await is_signed_in(session_token(response))
    again = await unauth_client.post("/api/auth/setup", json={"username": "second", "password": "password-22"})
    assert again.status_code == 403


@pytest.mark.asyncio
async def test_env_bootstrap_lets_admin_sign_in(unauth_client, monkeypatch):
    monkeypatch.setenv("DASHBOARD_ADMIN_USER", "envadmin")
    monkeypatch.setenv("DASHBOARD_ADMIN_PASSWORD", "env-password-1")
    assert (await unauth_client.get("/api/auth/status")).json()["configured"] is True
    response = await unauth_client.post("/api/auth/login", json={"username": "envadmin", "password": "env-password-1"})
    assert response.status_code == 200 and response.json()["role"] == "admin"
    assert (await unauth_client.post("/api/auth/setup", json={"username": "x", "password": "password-1"})).status_code == 403


# --- Login, logout, rate limiting, cookies and CSRF --------------------------------------------


@pytest.mark.asyncio
async def test_login_logout_cycle(unauth_client, admin_account):
    bad = await unauth_client.post("/api/auth/login", json={"username": ADMIN["username"], "password": "wrong-pass"})
    assert bad.status_code == 401
    unknown = await unauth_client.post("/api/auth/login", json={"username": "nobody", "password": "wrong-pass"})
    assert unknown.status_code == 401

    response = await unauth_client.post(
        "/api/auth/login", json={"username": ADMIN["username"].upper(), "password": ADMIN["password"]}
    )
    assert response.status_code == 200
    assert response.json() == {"message": "Signed in.", "username": ADMIN["username"], "role": "admin"}
    token = session_token(response)
    async with make_client(token=token) as ac:
        status = (await ac.get("/api/auth/status")).json()
        assert status["authenticated"] is True and status["username"] == ADMIN["username"]
        logout = await ac.post("/api/auth/logout")
        assert logout.status_code == 200 and logout.json() == {"message": "Logged out."}
        cleared = session_set_cookie(logout)
        assert 'mydashboard_session=""' in cleared or "Max-Age=0" in cleared


@pytest.mark.asyncio
async def test_login_rate_limited_after_five_failures(unauth_client, admin_account):
    wrong = {"username": ADMIN["username"], "password": "wrong-pass"}
    for _ in range(5):
        assert (await unauth_client.post("/api/auth/login", json=wrong)).status_code == 401
    blocked = await unauth_client.post("/api/auth/login", json={"username": ADMIN["username"], "password": ADMIN["password"]})
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0 and "Try again" in blocked.json()["detail"]

    auth_manager.rate_limiter.reset()
    for _ in range(4):
        await unauth_client.post("/api/auth/login", json=wrong)
    ok = await unauth_client.post("/api/auth/login", json={"username": ADMIN["username"], "password": ADMIN["password"]})
    assert ok.status_code == 200
    for _ in range(4):
        assert (await unauth_client.post("/api/auth/login", json=wrong)).status_code == 401


@pytest.mark.asyncio
async def test_secure_cookie_behind_https_proxy(unauth_client, admin_account):
    response = await unauth_client.post(
        "/api/auth/login",
        json={"username": ADMIN["username"], "password": ADMIN["password"]},
        headers={"X-Forwarded-Proto": "https, http"},
    )
    assert "Secure" in session_set_cookie(response)


@pytest.mark.asyncio
async def test_session_ttl_sets_cookie_max_age(unauth_client, admin_account, monkeypatch):
    monkeypatch.setenv("SESSION_TTL_HOURS", "2")
    response = await unauth_client.post("/api/auth/login", json={"username": ADMIN["username"], "password": ADMIN["password"]})
    assert "Max-Age=7200" in session_set_cookie(response)


@pytest.mark.asyncio
async def test_cross_origin_requests_blocked(client, unauth_client):
    creds = {"username": ADMIN["username"], "password": ADMIN["password"]}
    evil = {"Origin": "http://evil.example"}
    assert (await unauth_client.post("/api/auth/login", json=creds, headers=evil)).status_code == 403
    assert (await unauth_client.post("/api/auth/login", json=creds, headers={"Origin": "null"})).status_code == 403
    assert (await unauth_client.post("/api/auth/login", json=creds, headers={"Origin": "http://test"})).status_code == 200

    blocked = await client.post("/api/config", json={"unit_system": "metric"}, headers=evil)
    assert blocked.status_code == 403 and blocked.json() == {"detail": "Cross-origin request blocked."}
    proxied = await client.post(
        "/api/config",
        json={"unit_system": "metric"},
        headers={"Origin": "https://car.example.com", "X-Forwarded-Host": "car.example.com"},
    )
    assert proxied.status_code == 200
    assert (await client.get("/api/config", headers=evil)).status_code == 200


@pytest.mark.asyncio
async def test_session_rejected_for_deleted_account(client):
    auth_manager.users.create("temp", "temp-password", "admin")
    token = auth_manager.signer.sign(auth_manager.users.get("temp"), 3600)
    assert await is_signed_in(token)
    assert (await client.delete("/api/auth/users/temp")).status_code == 200
    assert not await is_signed_in(token)


# --- Own password change -----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["admin", "viewer"])
async def test_password_change_invalidates_other_sessions(test_data_dir, role):
    account = TEST_ACCOUNTS[role]
    async with make_client(role) as ac:
        other_session = (await ac.post("/api/auth/login", json={"username": account["username"], "password": account["password"]}))
        old_token = session_token(other_session)
        assert await is_signed_in(old_token)

        wrong = await ac.post("/api/auth/password", json={"current_password": "nope-nope", "new_password": "brand-new-pass"})
        assert wrong.status_code == 401
        short = await ac.post("/api/auth/password", json={"current_password": account["password"], "new_password": "short"})
        assert short.status_code == 400

        response = await ac.post(
            "/api/auth/password", json={"current_password": account["password"], "new_password": "brand-new-pass"}
        )
        assert response.status_code == 200 and response.json()["role"] == role
        new_token = session_token(response)

    assert not await is_signed_in(old_token)
    assert await is_signed_in(new_token)
    assert auth_manager.users.verify_credentials(account["username"], "brand-new-pass") is not None


# --- Account management by admins --------------------------------------------------------------


@pytest.mark.asyncio
async def test_admin_manages_accounts(client, test_data_dir):
    created = await client.post("/api/auth/users", json={"username": "family", "password": "family-pass"})
    assert created.status_code == 200 and created.json()["role"] == "viewer"
    second_admin = await client.post("/api/auth/users", json={"username": "partner", "password": "partner-pass", "role": "admin"})
    assert second_admin.status_code == 200
    duplicate = await client.post("/api/auth/users", json={"username": "FAMILY", "password": "family-pass"})
    assert duplicate.status_code == 400
    assert (await client.post("/api/auth/users", json={"username": "x y", "password": "family-pass"})).status_code == 400
    assert (await client.post("/api/auth/users", json={"username": "kid", "password": "short"})).status_code == 400
    assert (await client.post("/api/auth/users", json={"username": "kid", "password": "kid-password", "role": "root"})).status_code == 422

    listing = (await client.get("/api/auth/users")).json()
    assert [u["username"] for u in listing] == [ADMIN["username"], "family", "partner"]
    assert all(set(u) == {"username", "role", "created_at"} for u in listing)

    family_token = auth_manager.signer.sign(auth_manager.users.get("family"), 3600)
    promoted = await client.patch("/api/auth/users/family", json={"role": "admin"})
    assert promoted.status_code == 200 and promoted.json()["role"] == "admin"
    assert not await is_signed_in(family_token)

    reset = await client.patch("/api/auth/users/partner", json={"password": "reset-pass-1"})
    assert reset.status_code == 200
    assert auth_manager.users.verify_credentials("partner", "reset-pass-1") is not None
    assert (await client.patch("/api/auth/users/partner", json={"password": "short"})).status_code == 400
    assert (await client.patch("/api/auth/users/ghost", json={"role": "viewer"})).status_code == 404

    assert (await client.delete("/api/auth/users/partner")).status_code == 200
    assert (await client.delete("/api/auth/users/partner")).status_code == 404
    assert "partner" not in json.dumps(users_file(test_data_dir))


@pytest.mark.asyncio
async def test_last_admin_cannot_be_deleted_or_demoted(client):
    demote = await client.patch(f"/api/auth/users/{ADMIN['username']}", json={"role": "viewer"})
    assert demote.status_code == 400 and "last remaining admin" in demote.json()["detail"]
    delete = await client.delete(f"/api/auth/users/{ADMIN['username']}")
    assert delete.status_code == 400 and "last remaining admin" in delete.json()["detail"]
    assert auth_manager.users.get(ADMIN["username"])["role"] == "admin"


@pytest.mark.asyncio
async def test_admin_editing_own_account_keeps_session(client):
    await client.post("/api/auth/users", json={"username": "backup", "password": "backup-pass", "role": "admin"})
    response = await client.patch(f"/api/auth/users/{ADMIN['username']}", json={"password": "new-admin-pass"})
    assert response.status_code == 200
    assert await is_signed_in(session_token(response))

    demoted = await client.patch(f"/api/auth/users/{ADMIN['username']}", json={"role": "viewer"})
    async with make_client(token=session_token(demoted)) as ac:
        config = (await ac.get("/api/config")).json()
        assert config["security"]["role"] == "viewer"


# --- View-only accounts ------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route",
    ["/", "/trips", "/analytics", "/routes", "/notifications", "/settings", "/api/vehicles", f"/api/trips?vin={VIN}",
     f"/api/analytics/mileage?vin={VIN}", "/api/auth/status", "/api/version", "/api/config"],
)
async def test_viewer_can_read_vehicle_data(viewer_client, test_db_session, route):
    response = await viewer_client.get(route)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_viewer_pages_hide_admin_controls(viewer_client):
    page = (await viewer_client.get("/")).text
    assert '<body class="view-only">' in page
    assert 'class="role-pill role-viewer"' in page and 'id="logout-btn"' in page
    assert "force-poll admin-only" in page and "edit-stats-btn admin-only" in page
    assert 'class="nav-link admin-only' in page
    assert "collapsible-panel admin-only" in (await viewer_client.get("/trips")).text
    assert "admin-only" in (await viewer_client.get("/notifications")).text


@pytest.mark.asyncio
async def test_viewer_config_is_redacted(viewer_client, test_data_dir):
    from backend.config import config_manager

    config_manager.merge_and_save({"remote_control": {"enabled": True}, "mqtt": {"host": "broker", "password": "pw"}})
    config = (await viewer_client.get("/api/config")).json()
    for hidden in ("mqtt", "geocoding", "weather", "toyota_api", "web_server", "logging"):
        assert hidden not in config
    assert config["remote_control"] == {"enabled": False}
    security = config["security"]
    assert security["role"] == "viewer" and security["can_edit"] is False
    assert security["can_remote_control"] is False
    assert security["remote_control_blocked_reason"] == "viewer_role"
    assert security["remote_control_configured_on_disk"] is False


@pytest.mark.asyncio
async def test_viewer_redirected_from_logs(viewer_client):
    response = await viewer_client.get("/logs")
    assert response.status_code == 303 and response.headers["location"] == "/"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route",
    ["/api/credentials", "/api/logs", "/api/raw_responses", "/api/raw_responses/x/y.json",
     "/api/geocode_status", "/api/weather_status", "/api/auth/users"],
)
async def test_viewer_blocked_from_admin_reads(viewer_client, route):
    response = await viewer_client.get(route)
    assert response.status_code == 403
    assert response.json() == {"detail": "Full access (admin) account required."}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method, route, body",
    [
        ("POST", f"/api/vehicles/{VIN}/commands/lock", {"action": "unlock"}),
        ("POST", f"/api/vehicles/{VIN}/commands/climate", {"command": "start"}),
        ("POST", f"/api/vehicles/{VIN}/commands/refresh", {"target": "status"}),
        ("POST", "/api/config", {"unit_system": "imperial_us"}),
        ("POST", "/api/credentials", {"username": "a", "password": "b"}),
        ("POST", "/api/force_poll", None),
        ("POST", "/api/backfill_weather", None),
        ("POST", "/api/backfill_geocoding", None),
        ("POST", "/api/mqtt/test", None),
        ("POST", f"/api/vehicles/{VIN}/fetch_trips", None),
        ("POST", f"/api/vehicles/{VIN}/service_history", None),
        ("POST", f"/api/analytics/service_plan/{VIN}", {}),
        ("POST", "/api/raw_responses/check_trips", {"items": []}),
        ("POST", "/api/version/check", None),
        ("POST", "/api/version/dismiss", None),
        ("POST", "/api/auth/users", {"username": "evil", "password": "evil-password"}),
        ("PATCH", f"/api/auth/users/{ADMIN['username']}", {"role": "viewer"}),
        ("PATCH", f"/api/auth/users/{VIEWER['username']}", {"role": "admin"}),
        ("DELETE", f"/api/auth/users/{ADMIN['username']}", None),
    ],
)
async def test_viewer_blocked_from_all_mutations(viewer_client, test_data_dir, method, route, body):
    with patch("backend.fetcher.run_fetch_cycle", new_callable=AsyncMock) as fetch, patch.object(
        command_service, "execute", new_callable=AsyncMock
    ) as execute:
        response = await viewer_client.request(method, route, json=body)
    assert response.status_code == 403
    assert response.json() == {"detail": "View-only account cannot perform this action."}
    fetch.assert_not_awaited()
    execute.assert_not_awaited()
    assert not (test_data_dir / "user_config.yaml").exists()
    assert auth_manager.users.get(VIEWER["username"])["role"] == "viewer"
    assert auth_manager.users.get("evil") is None


@pytest.mark.asyncio
async def test_viewer_may_logout_and_cannot_rerun_setup(viewer_client):
    assert (await viewer_client.post("/api/auth/setup", json={"username": "x", "password": "password-1"})).status_code == 403
    assert (await viewer_client.post("/api/auth/logout")).status_code == 200


@pytest.mark.asyncio
async def test_admin_config_reports_full_access(client, remote):
    config = (await client.get("/api/config")).json()
    assert config["remote_control"]["enabled"] is True
    assert config["mqtt"] == {"enabled": False}
    assert config["security"] == {
        "allow_unsecure": False,
        "auth_required": True,
        "authenticated": True,
        "username": ADMIN["username"],
        "role": "admin",
        "can_edit": True,
        "can_remote_control": True,
        "remote_control_blocked_reason": None,
        "remote_control_configured_on_disk": True,
    }


@pytest.mark.asyncio
async def test_admin_page_shows_account_badge(client):
    page = (await client.get("/settings")).text
    assert '<body class="view-only">' not in page
    assert 'class="role-pill role-admin"' in page and ADMIN["username"] in page


# --- ALLOW_UNSECURE=true: no login wall, remote control refused on every layer -----------------


@pytest.mark.asyncio
@pytest.mark.parametrize("env_name", ["ALLOW_UNSECURE", "ALLOW_INSECURE"])
async def test_unsecure_mode_skips_login_wall(unauth_client, test_db_session, monkeypatch, env_name):
    monkeypatch.setenv(env_name, "true")
    assert (await unauth_client.get("/")).status_code == 200
    assert (await unauth_client.get("/api/vehicles")).status_code == 200
    page = (await unauth_client.get("/settings")).text
    assert 'id="logout-btn"' not in page and '<body class="view-only">' not in page
    login = await unauth_client.get("/login", params={"next": "/trips"})
    assert login.status_code == 303 and login.headers["location"] == "/trips"
    status = (await unauth_client.get("/api/auth/status")).json()
    assert status["allow_unsecure"] is True and status["auth_required"] is False and status["authenticated"] is True


@pytest.mark.asyncio
async def test_unsecure_mode_disables_account_endpoints(unauth_client, unsecure):
    creds = {"username": "owner", "password": "owner-pass"}
    for route in ("/api/auth/setup", "/api/auth/login"):
        response = await unauth_client.post(route, json=creds)
        assert response.status_code == 403
    password = await unauth_client.post("/api/auth/password", json={"current_password": "a" * 8, "new_password": "b" * 8})
    assert password.status_code == 403
    users = await unauth_client.get("/api/auth/users")
    assert users.status_code == 403 and UNSECURE_TEXT in users.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("env_name", ["ALLOW_UNSECURE", "ALLOW_INSECURE"])
async def test_unsecure_mode_refuses_enabling_remote_control(unauth_client, test_data_dir, monkeypatch, env_name):
    monkeypatch.setenv(env_name, "yes")
    response = await unauth_client.post("/api/config", json={"remote_control": {"enabled": True, "allow_locks": True}})
    assert response.status_code == 403
    assert UNSECURE_TEXT in response.json()["detail"] and "Full Access" in response.json()["detail"]
    assert not (test_data_dir / "user_config.yaml").exists()

    other = await unauth_client.post("/api/config", json={"remote_control": {"enabled": False}, "unit_system": "metric"})
    assert other.status_code == 200


@pytest.mark.asyncio
async def test_unsecure_mode_refuses_remote_control_configured_on_disk(unauth_client, test_data_dir, unsecure, caplog):
    (test_data_dir / "user_config.yaml").write_text(
        yaml.safe_dump({"remote_control": {"enabled": True, "allow_locks": True, "allow_climate": True,
                                           "allow_mqtt_commands": True}}),
        encoding="utf-8",
    )
    from backend.config import config_manager

    config_manager.load()

    config = (await unauth_client.get("/api/config")).json()
    assert config["remote_control"]["enabled"] is False
    assert config["remote_control"]["allow_locks"] is True
    security = config["security"]
    assert security["allow_unsecure"] is True and security["can_edit"] is True
    assert security["can_remote_control"] is False
    assert security["remote_control_blocked_reason"] == "allow_unsecure"
    assert security["remote_control_configured_on_disk"] is True
    assert config_manager.settings["remote_control"]["enabled"] is True

    with pytest.raises(RemoteControlDisabledError, match=UNSECURE_TEXT) as exc:
        await command_service.execute(VIN, LockCommandRequest(action="unlock").to_command())
    assert exc.value.http_status == 403

    response = await unauth_client.post(f"/api/vehicles/{VIN}/commands/lock", json={"action": "unlock"})
    assert response.status_code == 403 and UNSECURE_TEXT in response.json()["detail"]

    handler = MqttHandler(loop=MagicMock())
    assert handler._mqtt_commands_allowed() is False
    for command in ("door_unlock", "climate_start"):
        with patch("backend.mqtt.asyncio.run_coroutine_threadsafe") as run_threadsafe:
            handler._dispatch_remote_command({"command": command, "vin": VIN})
        run_threadsafe.assert_not_called()
        assert f"Refused MQTT remote command '{command}': ALLOW_UNSECURE=true" in caplog.text


# --- Templates ---------------------------------------------------------------------------------


def test_templates_include_lockout_and_security_elements():
    settings = (TEMPLATES_DIR / "settings.html").read_text(encoding="utf-8")
    assert 'id="remote-control-unsecure-banner" class="security-lockout-banner hidden" role="alert"' in settings
    assert 'data-i18n="settings.remote_control_locked_unsecure"' in settings
    assert 'id="auth-settings-section"' in settings and 'id="language-settings-section"' in settings
    assert "authSettings.js" in settings
    index = (TEMPLATES_DIR / "index.html").read_text(encoding="utf-8")
    assert 'class="remote-lockout-note hidden"' in index
    assert 'href="/settings#remote-control-settings-section"' in index
    login = (TEMPLATES_DIR / "login.html").read_text(encoding="utf-8")
    assert 'id="login-confirm-group"' in login and "login.css" in login
