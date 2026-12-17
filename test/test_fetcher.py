import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.fetcher import ToyotaFetcherService

_close_client = ToyotaFetcherService._close_client


def _session(is_closed=False):
    return SimpleNamespace(is_closed=is_closed, aclose=AsyncMock())


@pytest.mark.asyncio
async def test_close_client_prefers_aclose():
    session = _session()
    client = SimpleNamespace(aclose=AsyncMock(), _session=session)

    await _close_client(client)

    client.aclose.assert_awaited_once()
    session.aclose.assert_not_awaited()


@pytest.mark.asyncio
async def test_close_client_falls_back_to_session():
    client = SimpleNamespace(_session=_session())

    await _close_client(client)

    client._session.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_close_client_skips_closed_or_missing_session():
    closed = _session(is_closed=True)

    await _close_client(SimpleNamespace(_session=closed))
    await _close_client(SimpleNamespace(_session=None))
    await _close_client(SimpleNamespace())

    closed.aclose.assert_not_awaited()


@pytest.mark.asyncio
async def test_close_client_logs_errors(caplog):
    client = SimpleNamespace(aclose=AsyncMock(side_effect=RuntimeError("pool broken")))

    with caplog.at_level(logging.WARNING, logger="backend.fetcher"):
        await _close_client(client)

    assert "pool broken" in caplog.text


@pytest.mark.asyncio
async def test_reverse_geocode_trip_resolves_pending_end_address_only(test_db_session, monkeypatch):
    """A trip whose end address is still pending gets geocoded even if the start is resolved."""
    import datetime
    from unittest.mock import patch

    from backend import database
    from backend.config import config_manager

    db = database.SessionLocal()
    db.add(
        database.Trip(
            id=1,
            vin="GEOVIN",
            start_timestamp=datetime.datetime(2026, 6, 1, 8, 0),
            start_address="Known Start 1",
            start_lat=52.5,
            start_lon=13.4,
            end_address=database.Trip.GEOCODING_PLACEHOLDER,
            end_lat=0.0,
            end_lon=0.0,
            countries=["DE"],
        )
    )
    db.commit()
    db.close()

    geocoder = SimpleNamespace(reverse_geocode=AsyncMock(return_value=("Null Island 0", "XX")))
    monkeypatch.setitem(config_manager.settings, "reverse_geocode_enabled", True)
    with patch("backend.fetcher.GeocoderFactory.get_geocoder", return_value=geocoder):
        await ToyotaFetcherService().reverse_geocode_trip(1)

    geocoder.reverse_geocode.assert_awaited_once_with(0.0, 0.0)
    db = database.SessionLocal()
    try:
        trip = db.query(database.Trip).filter(database.Trip.id == 1).one()
        assert trip.start_address == "Known Start 1"
        assert trip.end_address == "Null Island 0"
    finally:
        db.close()
