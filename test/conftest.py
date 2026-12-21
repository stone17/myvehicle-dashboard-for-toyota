import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from unittest.mock import patch

from backend.database import Base
from backend.main import app


@pytest_asyncio.fixture(scope="function")
async def client():
    """A test client for making requests to the FastAPI application."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture(scope="function")
def test_data_dir(tmp_path):
    """
    Creates a temporary data directory for each test function and patches
    backend.config.DATA_DIR so all services isolate file operations.
    """
    data_dir = tmp_path / "data"
    data_dir.mkdir()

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
