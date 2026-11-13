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
