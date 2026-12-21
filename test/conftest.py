from contextlib import asynccontextmanager
from typing import Optional

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from unittest.mock import patch

from backend.auth import SESSION_COOKIE_NAME, PasswordHasher, auth_manager
from backend.database import Base
from backend.main import app

AUTH_ENV_VARS = (
    "ALLOW_UNSECURE",
    "ALLOW_INSECURE",
    "DASHBOARD_ADMIN_USER",
    "DASHBOARD_ADMIN_PASSWORD",
    "SESSION_TTL_HOURS",
)
# C-struct-like test accounts used by the authenticated client fixtures.
TEST_ACCOUNTS = {
    "admin": {"username": "testadmin", "password": "admin-password-1", "role": "admin"},
    "viewer": {"username": "testviewer", "password": "viewer-password-1", "role": "viewer"},
}
FAST_TEST_PBKDF2_ITERATIONS = 1_000


def session_cookie_for(username: str) -> str:
    """Signs a valid session token for an existing account."""
    return auth_manager.signer.sign(auth_manager.users.get(username), auth_manager.session_ttl_seconds)


def ensure_account(role: str) -> dict:
    account = TEST_ACCOUNTS[role]
    if auth_manager.users.get(account["username"]) is None:
        auth_manager.users.create(account["username"], account["password"], account["role"])
    return account


@asynccontextmanager
async def make_client(role: Optional[str] = None, token: Optional[str] = None):
    """AsyncClient against the app, signed in as a test account role or with a given session token."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        if role is not None:
            if role == "viewer":
                ensure_account("admin")
            token = session_cookie_for(ensure_account(role)["username"])
        if token is not None:
            ac.cookies.set(SESSION_COOKIE_NAME, token)
        yield ac


@pytest.fixture(autouse=True)
def isolate_auth_state(monkeypatch):
    """Runs every test with the login wall active (auth env cleared), fast hashing and no login throttling."""
    for name in AUTH_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(PasswordHasher, "iterations", FAST_TEST_PBKDF2_ITERATIONS)
    auth_manager.rate_limiter.reset()
    yield
    auth_manager.rate_limiter.reset()


@pytest_asyncio.fixture(scope="function")
async def client(test_data_dir):
    """A test client signed in through the real login wall as a full access (admin) account."""
    async with make_client("admin") as ac:
        yield ac


@pytest_asyncio.fixture(scope="function")
async def viewer_client(test_data_dir):
    """A test client signed in as a view-only account."""
    async with make_client("viewer") as ac:
        yield ac


@pytest_asyncio.fixture(scope="function")
async def unauth_client(test_data_dir):
    """A test client without a session cookie."""
    async with make_client() as ac:
        yield ac


@pytest.fixture(scope="function")
def test_data_dir(tmp_path, monkeypatch):
    """
    Creates a temporary data directory for each test function and patches
    backend.config.DATA_DIR so all services isolate file operations. Auth environment
    variables are cleared so tests run with the login wall active (ALLOW_UNSECURE=false).
    """
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    for name in AUTH_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    auth_manager.rate_limiter.reset()

    with patch("backend.config.DATA_DIR", data_dir):
        from backend.config import config_manager

        config_manager.load()
        yield data_dir


@pytest.fixture(scope="function")
def test_db_session(test_data_dir):
    """
    Provides a clean, in-memory SQLite database session for each test function
    by patching the database engine and SessionLocal factory.
    """
    test_engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    with patch("backend.database.engine", test_engine), patch(
        "backend.database.SessionLocal", TestSessionLocal
    ):
        Base.metadata.create_all(bind=test_engine)
        yield
        Base.metadata.drop_all(bind=test_engine)


@pytest.fixture(scope="function")
def remote(test_data_dir):
    """Write-back (remote control) enabled with auto refresh off and MQTT disabled; tests may mutate it."""
    from backend.config import config_manager

    settings = {
        "enabled": True,
        "allow_locks": True,
        "allow_climate": True,
        "allow_mqtt_commands": False,
        "confirm_actions": True,
        "auto_refresh_after_command": False,
        "refresh_delay_seconds": 15,
    }
    with patch.dict(config_manager.settings, {"remote_control": settings, "mqtt": {"enabled": False}}):
        yield settings
