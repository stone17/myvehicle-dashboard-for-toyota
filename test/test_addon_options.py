"""The Home Assistant app's switches: "Require login" and "Reset accounts"."""

import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from backend import auth as auth_module
from backend.addon_options import AccountReset, AddonOptions
from backend.auth import auth_manager
from backend.command_service import RemoteControlDisabledError, ToyotaCommandService
from backend.ingress import DEFAULT_INGRESS_USER, SUPERVISOR_INGRESS_IP, IngressInspector
from backend.main import app
from backend.routers import pages

ADDON_ENV = {"APP_INSTALL_CHANNEL": "addon"}
ACCOUNT = {"username": "owner", "password": "owner-password"}
INGRESS_PREFIX = "/api/hassio_ingress/token_abc123"
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


@asynccontextmanager
async def client_from_ip(ip: str, headers: dict | None = None):
    transport = ASGITransport(app=app, client=(ip, 54321))
    async with AsyncClient(transport=transport, base_url="http://test", headers=headers or {}) as ac:
        yield ac


def write_options(data_dir, content) -> None:
    text = content if isinstance(content, str) else json.dumps(content)
    (data_dir / "options.json").write_text(text, encoding="utf-8")


def start_app(data_dir, **options) -> bool:
    """One app start with the given switches; returns whether the accounts were deleted."""
    write_options(data_dir, options)
    return AccountReset(AddonOptions(ADDON_ENV), auth_manager.users).run()


@pytest.fixture
def addon(monkeypatch, test_data_dir):
    """Makes the running app use the given Home Assistant switches."""

    def use(**options):
        write_options(test_data_dir, options)
        current = AddonOptions(ADDON_ENV)
        monkeypatch.setattr(auth_module, "addon_options", current)
        monkeypatch.setattr(pages, "addon_options", current)

    return use


# --- Reading the options -----------------------------------------------------------------------


def test_switches_are_read_from_home_assistant(test_data_dir):
    write_options(test_data_dir, {"require_login": False, "reset_accounts": True, "unknown": 1})
    options = AddonOptions(ADDON_ENV)
    assert options.active and options.require_login is False and options.reset_accounts is True


@pytest.mark.parametrize("environ", [{}, {"APP_INSTALL_CHANNEL": "image"}, {"APP_INSTALL_CHANNEL": "source"}])
def test_options_file_is_ignored_outside_home_assistant(test_data_dir, environ):
    write_options(test_data_dir, {"require_login": False, "reset_accounts": True})
    options = AddonOptions(environ)
    assert not options.active and options.require_login is True and options.reset_accounts is False


@pytest.mark.parametrize(
    "content", [None, "not json", [], {}, {"require_login": "false"}, {"require_login": None}, {"require_login": 0}]
)
def test_login_stays_on_when_the_option_is_missing_or_invalid(test_data_dir, caplog, content):
    if content is not None:
        write_options(test_data_dir, content)
    assert AddonOptions(ADDON_ENV).require_login is True
    assert bool(caplog.text) == (content != {})  # Only a merely absent option is not an error.


# --- Require login -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_login_can_be_switched_off(unauth_client, test_db_session, addon):
    addon(require_login=True)
    assert (await unauth_client.get("/api/config")).status_code == 401

    addon(require_login=False)
    security = (await unauth_client.get("/api/config")).json()["security"]
    assert security["allow_unsecure"] is True and security["can_remote_control"] is False


@pytest.mark.asyncio
async def test_messages_name_the_switch_instead_of_the_compose_file(unauth_client, test_db_session, addon):
    addon(require_login=False)
    refused = await unauth_client.post("/api/config", json={"remote_control": {"enabled": True}})
    users = await unauth_client.get("/api/auth/users")
    with pytest.raises(RemoteControlDisabledError) as command:
        ToyotaCommandService.check_permissions(None)
    assert refused.status_code == users.status_code == 403
    for message in (refused.json()["detail"], users.json()["detail"], str(command.value)):
        assert "'Require login'" in message and "ALLOW_UNSECURE" not in message and "compose" not in message
    for page in ("/", "/settings"):
        html = (await unauth_client.get(page)).text
        assert "_unsecure_addon" in html and "ALLOW_UNSECURE" not in html


@pytest.mark.asyncio
async def test_docker_pages_keep_their_instructions(client):
    html = (await client.get("/settings")).text
    assert "ALLOW_UNSECURE=false in compose.yaml" in html and "_unsecure_addon" not in html


# --- Reset accounts ----------------------------------------------------------------------------


def test_accounts_are_reset_once_per_switch(test_data_dir):
    users = auth_manager.users
    users.create(**ACCOUNT, role="admin")
    assert start_app(test_data_dir, reset_accounts=False) is False and users.has_users()

    assert start_app(test_data_dir, reset_accounts=True) is True and not users.has_users()
    users.create(**ACCOUNT, role="admin")
    # Forgotten on: later restarts must keep the new account.
    assert start_app(test_data_dir, reset_accounts=True) is False and users.has_users()

    # Off and on again resets again.
    assert start_app(test_data_dir, reset_accounts=False) is False and users.has_users()
    assert start_app(test_data_dir, reset_accounts=True) is True and not users.has_users()


def test_reset_keeps_other_data_and_repairs_an_unreadable_file(test_data_dir):
    (test_data_dir / "dashboard_users.json").write_text("broken", encoding="utf-8")
    (test_data_dir / "user_config.yaml").write_text("unit_system: metric\n", encoding="utf-8")
    assert start_app(test_data_dir, reset_accounts=True) is True
    assert not auth_manager.users.has_users()
    assert (test_data_dir / "user_config.yaml").exists() and (test_data_dir / "options.json").exists()


def test_failed_reset_is_logged_and_retried(test_data_dir, monkeypatch, caplog):
    auth_manager.users.create(**ACCOUNT, role="admin")

    def fail():
        raise OSError("disk error")

    with monkeypatch.context() as patched:
        patched.setattr(auth_manager.users, "delete_all", fail)
        assert start_app(test_data_dir, reset_accounts=True) is False
    assert "disk error" in caplog.text and auth_manager.users.has_users()
    assert start_app(test_data_dir, reset_accounts=True) is True


def test_no_reset_outside_home_assistant(test_data_dir):
    auth_manager.users.create(**ACCOUNT, role="admin")
    write_options(test_data_dir, {"reset_accounts": True})
    assert AccountReset(AddonOptions({}), auth_manager.users).run() is False
    assert auth_manager.users.has_users()


# --- Home Assistant Ingress (Supervisor proxy 172.30.32.2) ------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("/api/hassio_ingress/Xs3V", "/api/hassio_ingress/Xs3V"),
        ("/api/hassio_ingress/Xs3V/", "/api/hassio_ingress/Xs3V"),
        ("/", ""),
        ("", ""),
        (None, ""),
        ("//evil.example", ""),
        ("https://evil.example/x", ""),
        ("/api/hassio_ingress/x\\y", ""),
        ("/api/hassio_ingress/x?bad=1", ""),
        ("/api/hassio_ingress/x#frag", ""),
        ("/api/hassio_ingress/x\r\nSet-Cookie: a=1", ""),
    ],
)
def test_ingress_prefix_sanitization(raw, expected):
    assert IngressInspector.sanitize_prefix(raw) == expected


@pytest.mark.asyncio
async def test_ingress_authenticates_supervisor_requests_without_dashboard_login(test_db_session, addon):
    addon(require_login=True)
    headers = {
        "X-Forwarded-Prefix": INGRESS_PREFIX,
        "X-Ingress-Path": "/api/hassio_ingress/legacy_ignored_when_forwarded_prefix_present",
        "X-Remote-User-Display-Name": "Jane Doe",
        "X-Remote-User-Name": "jane",
        "X-Forwarded-Host": "homeassistant.local:8123",
    }
    async with client_from_ip(SUPERVISOR_INGRESS_IP, headers=headers) as ac:
        status = (await ac.get("/api/auth/status")).json()
        assert status == {
            "auth_required": True,
            "allow_unsecure": False,
            "configured": False,
            "authenticated": True,
            "username": "Jane Doe",
            "role": "admin",
            "ingress": True,
        }

        cfg = (await ac.get("/api/config")).json()
        assert cfg["security"]["ingress"] is True
        assert cfg["security"]["can_edit"] is True
        assert cfg["security"]["can_remote_control"] is True
        assert cfg["security"]["username"] == "Jane Doe"

        # Enabling remote control succeeds over Ingress with matching X-Forwarded-Host / Origin.
        save = await ac.post(
            "/api/config",
            json={"remote_control": {"enabled": True, "allow_locks": True}},
            headers={"Origin": "http://homeassistant.local:8123"},
        )
        assert save.status_code == 200

        # Dashboard HTML renders the user badge without a redundant local logout button.
        html = (await ac.get("/")).text
        assert "Jane Doe" in html
        assert 'id="logout-btn"' not in html

        # Visiting /login under Ingress redirects inside the trusted Ingress prefix (applied once).
        login_resp = await ac.get("/login", params={"next": "/trips"})
        assert login_resp.status_code == 303
        assert login_resp.headers["location"] == f"{INGRESS_PREFIX}/trips"


@pytest.mark.asyncio
async def test_ingress_falls_back_to_legacy_ingress_path_and_default_username(test_db_session, addon):
    addon(require_login=True)
    async with client_from_ip(SUPERVISOR_INGRESS_IP, headers={"X-Ingress-Path": f"{INGRESS_PREFIX}/"}) as ac:
        status = (await ac.get("/api/auth/status")).json()
        assert status["username"] == DEFAULT_INGRESS_USER
        assert status["ingress"] is True
        login_resp = await ac.get("/login")
        assert login_resp.headers["location"] == f"{INGRESS_PREFIX}/"


@pytest.mark.asyncio
async def test_ingress_serves_every_page_and_its_static_files(test_db_session, addon):
    """The Supervisor strips the prefix from the path, so passing it on as root_path makes /static answer 404."""
    addon(require_login=True)
    async with client_from_ip(SUPERVISOR_INGRESS_IP, headers={"X-Ingress-Path": INGRESS_PREFIX}) as ac:
        assets = {"static/locales/en.json"}
        for page in ("/", "/trips", "/analytics", "/routes", "/notifications", "/logs", "/settings"):
            response = await ac.get(page)
            assert response.status_code == 200, page
            assets.update(re.findall(r'(?:src|href)="(static/[^"?]+)', response.text))
        assert len(assets) > 10
        for asset in sorted(assets):
            assert (await ac.get(f"/{asset}")).status_code == 200, asset


@pytest.mark.asyncio
async def test_ingress_blocks_password_change_but_allows_managing_direct_port_accounts(test_db_session, addon):
    addon(require_login=True)
    headers = {"X-Remote-User-Name": "owner"}
    async with client_from_ip(SUPERVISOR_INGRESS_IP, headers=headers) as ac:
        pw = await ac.post(
            "/api/auth/password",
            json={"current_password": "old-password", "new_password": "new-password-1"},
        )
        assert pw.status_code == 403
        assert "Home Assistant" in pw.json()["detail"]

        # Ingress admin can still create/manage local accounts for optional direct port access,
        # even when a local account happens to share the same username, without setting cookies.
        first = await ac.post("/api/auth/users", json={"username": "owner", "password": "owner-password", "role": "admin"})
        second = await ac.post("/api/auth/users", json={"username": "tablet", "password": "tablet-password", "role": "viewer"})
        assert first.status_code == 200 and second.status_code == 200
        patched = await ac.patch("/api/auth/users/owner", json={"password": "new-owner-password"})
        assert patched.status_code == 200
        assert "set-cookie" not in patched.headers


@pytest.mark.asyncio
async def test_ingress_never_trusted_outside_addon_or_from_other_ips(test_db_session, addon):
    spoofed_headers = {
        "X-Forwarded-Prefix": INGRESS_PREFIX,
        "X-Ingress-Path": INGRESS_PREFIX,
        "X-Remote-User-Display-Name": "Attacker",
    }
    # 1. Standalone Docker (not addon): even 172.30.32.2 is untrusted.
    async with client_from_ip(SUPERVISOR_INGRESS_IP, headers=spoofed_headers) as ac:
        assert (await ac.get("/api/config")).status_code == 401
        redirect = await ac.get("/trips")
        assert redirect.status_code == 303
        assert redirect.headers["location"] == "/login?next=%2Ftrips"

    # 2. Addon mode, but request arrives on an optional direct LAN port instead of 172.30.32.2.
    addon(require_login=True)
    async with client_from_ip("192.168.1.50", headers=spoofed_headers) as ac:
        assert (await ac.get("/api/config")).status_code == 401
        redirect = await ac.get("/trips")
        assert redirect.status_code == 303
        assert redirect.headers["location"] == "/login?next=%2Ftrips"


def test_frontend_uses_relative_urls_for_ingress_compatibility():
    """Regression guard: root-anchored /api, /static or page links break Home Assistant Ingress."""
    root_anchored = re.compile(
        r"""(["'`])/(?:api|static|login|trips|analytics|routes|notifications|logs|settings)(?![A-Za-z0-9_])|href=["']/["']"""
    )
    offenders = []
    for path in sorted(FRONTEND_DIR.rglob("*")):
        if not path.is_file() or path.suffix not in {".html", ".js", ".css"}:
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(("//", "/*", "*")):
                continue
            if root_anchored.search(line):
                offenders.append(f"{path.relative_to(FRONTEND_DIR)}:{lineno}: {line.strip()}")
    assert offenders == []
