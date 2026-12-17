import logging

import httpx
import pytest

from backend.geocoder import (
    BaseGeocoder,
    NominatimGeocoder,
    OpenCageGeocoder,
    redact_secrets,
)


@pytest.fixture
def mock_http(monkeypatch):
    """Routes the shared geocoder HTTP client through an httpx.MockTransport."""
    captured = {"requests": []}

    def install(handler):
        def recording_handler(request):
            captured["requests"].append(request)
            return handler(request)

        monkeypatch.setattr(
            BaseGeocoder,
            "_http_client",
            httpx.AsyncClient(transport=httpx.MockTransport(recording_handler)),
        )
        return captured

    yield install
    BaseGeocoder._http_client = None


def test_redact_secrets_masks_key_query_values():
    text = "Client error for url 'https://x.test/geo?q=1,2&key=SuperSecret123&lang=en'"
    redacted = redact_secrets(text)
    assert "SuperSecret123" not in redacted
    assert "key=***REDACTED***&lang=en" in redacted


@pytest.mark.asyncio
async def test_fetch_json_error_log_never_contains_api_key(mock_http, caplog):
    mock_http(lambda request: httpx.Response(403, request=request))
    geocoder = OpenCageGeocoder(api_key="TopSecretKey42")
    geocoder.rate_limit_seconds = 0

    with caplog.at_level(logging.ERROR, logger="backend.geocoder"):
        address, country = await geocoder.reverse_geocode(52.5, 13.4)

    assert (address, country) == ("Unavailable", None)
    assert "OpenCage error" in caplog.text
    assert "***REDACTED***" in caplog.text
    assert "TopSecretKey42" not in caplog.text


@pytest.mark.asyncio
async def test_nominatim_accepts_zero_coordinates(mock_http):
    captured = mock_http(
        lambda request: httpx.Response(
            200,
            json={"address": {"road": "Null Island Rd", "city": "Atlantic", "country_code": "xx"}},
            request=request,
        )
    )
    geocoder = NominatimGeocoder()
    geocoder.rate_limit_seconds = 0

    address, country = await geocoder.reverse_geocode(0.0, 0.0)

    assert address == "Null Island Rd, Atlantic"
    assert country == "XX"
    params = captured["requests"][0].url.params
    assert params["lat"] == "0.0"
    assert params["lon"] == "0.0"


@pytest.mark.asyncio
async def test_nominatim_skips_missing_coordinates(mock_http):
    captured = mock_http(lambda request: httpx.Response(500, request=request))
    geocoder = NominatimGeocoder()

    assert await geocoder.reverse_geocode(None, 13.4) == (None, None)
    assert captured["requests"] == []
