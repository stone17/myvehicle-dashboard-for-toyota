"""The Home Assistant app's switches: "Require login" and "Reset accounts"."""

import json

import pytest

from backend import auth as auth_module
from backend.addon_options import AccountReset, AddonOptions
from backend.auth import auth_manager
from backend.command_service import RemoteControlDisabledError, ToyotaCommandService
from backend.routers import pages

ADDON_ENV = {"APP_INSTALL_CHANNEL": "addon"}
ACCOUNT = {"username": "owner", "password": "owner-password"}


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
