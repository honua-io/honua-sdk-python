"""Tests for sync and async GeocodeServer batch geocoding (geocodeAddresses)."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk.async_geocoding import (
    AsyncHonuaGeocodingClient,
    BatchGeocodeLocation,
    BatchGeocodeOptions,
    BatchGeocodeRecord,
    BatchGeocodeResult,
)
from honua_sdk.errors import HonuaHttpError, HonuaTransportError
from honua_sdk.geocoding import GeocodeResult, HonuaGeocodingClient


def _decode_form(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {key: values[0] for key, values in parsed.items()}


def test_batch_geocode_sync_correlates_matches_and_unmatched() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["raw_path"] = request.url.raw_path
        seen["content_type"] = request.headers.get("content-type", "")
        seen["custom_header"] = request.headers.get("X-Trace")
        seen["form"] = _decode_form(request)
        return httpx.Response(
            200,
            json={
                "spatialReference": {"wkid": 3857, "latestWkid": 3857},
                "locations": [
                    {
                        "resultId": 2,
                        "address": "",
                        "location": None,
                        "score": 0.0,
                        "attributes": {"ResultID": 2, "Status": "U", "Note": None},
                    },
                    {
                        "resultId": 1,
                        "address": "1600 Pennsylvania Ave NW, Washington, DC",
                        "location": {"x": -77.0365, "y": 38.8977, "spatialReference": {"wkid": 3857}},
                        "score": 100.0,
                        "attributes": {"ResultID": "1", "Status": "M", "Match_addr": "1600 Pennsylvania Ave NW"},
                    },
                    "malformed-entry",
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    with HonuaGeocodingClient(
        "https://geo.example.test/prefix",
        locator_name="My Locator",
        transport=transport,
    ) as client:
        result = client.batch_geocode(
            ["1600 Pennsylvania Ave NW", "Unknown Nowhere", "Missing From Server"],
            BatchGeocodeOptions(
                spatial_reference_wkid=3857,
                country_codes=["US", "CA"],
                out_fields=["Status", "Match_addr"],
                provider="local",
                timeout=12.5,
                extra_headers={"X-Trace": "batch-1"},
            ),
        )

    assert isinstance(result, BatchGeocodeResult)
    assert seen["method"] == "POST"
    assert seen["raw_path"] == b"/prefix/rest/services/My%20Locator/GeocodeServer/geocodeAddresses"
    assert "application/x-www-form-urlencoded" in seen["content_type"]
    assert seen["custom_header"] == "batch-1"

    form = seen["form"]
    assert form["f"] == "json"
    assert form["outSR"] == "3857"
    assert form["countryCodes"] == "US,CA"
    assert form["outFields"] == "Status,Match_addr"
    assert form["provider"] == "local"
    sent_records = json.loads(form["addresses"])["records"]
    assert sent_records == [
        {"attributes": {"OBJECTID": 1, "SingleLine": "1600 Pennsylvania Ave NW"}},
        {"attributes": {"OBJECTID": 2, "SingleLine": "Unknown Nowhere"}},
        {"attributes": {"OBJECTID": 3, "SingleLine": "Missing From Server"}},
    ]

    assert result.spatial_reference_wkid == 3857
    assert len(result.locations) == 3
    first, second, third = result.locations
    assert isinstance(first, BatchGeocodeLocation)
    assert first.result_id == 1
    assert first.input_address == "1600 Pennsylvania Ave NW"
    assert first.matched is True
    assert first.longitude == pytest.approx(-77.0365)
    assert first.latitude == pytest.approx(38.8977)
    assert first.score == 100.0
    assert first.status == "M"
    assert first.attributes["ResultID"] == "1"

    converted = first.to_geocode_result()
    assert isinstance(converted, GeocodeResult)
    assert converted.address == "1600 Pennsylvania Ave NW, Washington, DC"
    assert converted.longitude == pytest.approx(-77.0365)
    assert converted.latitude == pytest.approx(38.8977)

    assert second.result_id == 2
    assert second.input_address == "Unknown Nowhere"
    assert second.matched is False
    assert second.latitude is None
    assert second.longitude is None
    assert second.status == "U"
    assert second.attributes == {"ResultID": "2", "Status": "U", "Note": None}
    assert second.to_geocode_result() is None

    assert third.result_id == 3
    assert third.input_address == "Missing From Server"
    assert third.matched is False
    assert third.status is None
    assert third.attributes == {}

    assert [loc.result_id for loc in result.matched] == [1]
    assert [loc.result_id for loc in result.unmatched] == [2, 3]


def test_batch_geocode_structured_records_and_single_country() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["form"] = _decode_form(request)
        return httpx.Response(
            200,
            json={
                "spatialReference": {"latestWkid": 4326},
                "locations": [
                    {
                        "address": "380 New York St, Redlands, CA 92373",
                        "location": {"x": -117.1957, "y": 34.0561},
                        "score": True,
                        "attributes": {"ResultID": "10", "Status": "M"},
                    },
                    {
                        "address": None,
                        "location": {"x": -117.0, "y": 34.0},
                        "score": 50,
                        "attributes": {"OBJECTID": "20", "Status": "U"},
                    },
                    {
                        "address": "Fallback Position",
                        "location": {"x": -157.85, "y": 21.30},
                        "score": 88.5,
                        "attributes": "not-a-mapping",
                    },
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    with HonuaGeocodingClient("https://geo.example.test", transport=transport) as client:
        result = client.batch_geocode(
            [
                BatchGeocodeRecord(
                    object_id=10,
                    address="380 New York St",
                    city="Redlands",
                    region="CA",
                    postal="92373",
                    country_code="USA",
                ),
                BatchGeocodeRecord(object_id=20, single_line="Unmatched With Coords", city="   "),
                BatchGeocodeRecord(object_id=3, single_line="Positional Fallback"),
            ],
            BatchGeocodeOptions(
                country_codes="USA",
                out_fields="*",
                timeout=httpx.Timeout(10.0),
            ),
        )

    assert seen["form"]["countryCode"] == "USA"
    assert "countryCodes" not in seen["form"]
    assert seen["form"]["outFields"] == "*"
    sent_records = json.loads(seen["form"]["addresses"])["records"]
    assert sent_records[0]["attributes"] == {
        "OBJECTID": 10,
        "Address": "380 New York St",
        "City": "Redlands",
        "Region": "CA",
        "Postal": "92373",
        "CountryCode": "USA",
    }
    assert sent_records[1]["attributes"] == {
        "OBJECTID": 20,
        "SingleLine": "Unmatched With Coords",
        "City": "   ",
    }

    assert result.spatial_reference_wkid == 4326
    assert result.locations[0].input_address == "380 New York St, Redlands, CA, 92373, USA"
    assert result.locations[0].score == 0.0
    assert result.locations[0].matched is True
    assert result.locations[1].matched is False
    assert result.locations[1].address == ""
    assert result.locations[1].latitude is None
    assert result.locations[2].result_id == 3
    assert result.locations[2].matched is True
    assert result.locations[2].attributes == {}


def test_batch_geocode_async_and_empty_short_circuit() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "locations": [
                    {
                        "resultId": True,
                        "ResultID": "bad-int",
                        "address": "Honolulu, HI",
                        "location": {"x": -157.8583, "y": 21.3069},
                        "score": 99.0,
                        "attributes": {"ResultID": "1", "Status": "M"},
                    }
                ]
            },
        )

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with AsyncHonuaGeocodingClient("https://geo.example.test", transport=transport) as client:
            empty = await client.batch_geocode([])
            assert empty.locations == ()
            assert empty.spatial_reference_wkid == 4326
            assert calls == 0

            res = await client.batch_geocode(["Honolulu, HI"])
            assert calls == 1
            assert res.spatial_reference_wkid == 4326
            assert len(res.locations) == 1
            assert res.locations[0].matched is True
            assert res.locations[0].address == "Honolulu, HI"

    asyncio.run(_run())


def test_batch_geocode_errors_surface_typed_honua_errors() -> None:
    def http_500(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"code": 500, "message": "server boom"}})

    with HonuaGeocodingClient("https://geo.example.test", transport=httpx.MockTransport(http_500), max_retries=0) as c:
        with pytest.raises(HonuaHttpError):
            c.batch_geocode(["123 Main St"])

    def envelope_error(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": {"code": 400, "message": "batch rejected"}})

    with HonuaGeocodingClient("https://geo.example.test", transport=httpx.MockTransport(envelope_error)) as c:
        with pytest.raises(HonuaHttpError):
            c.batch_geocode(["123 Main St"])

    def transport_fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    with HonuaGeocodingClient(
        "https://geo.example.test", transport=httpx.MockTransport(transport_fail), max_retries=0
    ) as c:
        with pytest.raises(HonuaTransportError):
            c.batch_geocode(["123 Main St"])


def test_batch_geocode_async_transport_error() -> None:
    def transport_fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    async def _run() -> None:
        async with AsyncHonuaGeocodingClient(
            "https://geo.example.test", transport=httpx.MockTransport(transport_fail), max_retries=0
        ) as client:
            with pytest.raises(HonuaTransportError):
                await client.batch_geocode(["123 Main St"])

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("addresses", "options", "exc_type"),
    [
        ([], BatchGeocodeOptions(spatial_reference_wkid=0), ValueError),
        (["123 Main"], BatchGeocodeOptions(spatial_reference_wkid=True), ValueError),
        ([123], None, TypeError),  # type: ignore[list-item]
        ([BatchGeocodeRecord(object_id=True, single_line="A")], None, ValueError),
        (
            [BatchGeocodeRecord(object_id=5, single_line="A"), BatchGeocodeRecord(object_id=5, single_line="B")],
            None,
            ValueError,
        ),
        (["123 Main"], BatchGeocodeOptions(country_codes=[]), ValueError),
        (["123 Main"], BatchGeocodeOptions(country_codes="US, "), ValueError),
        (["123 Main"], BatchGeocodeOptions(out_fields=""), ValueError),
        (["123 Main"], BatchGeocodeOptions(provider="   "), ValueError),
    ],
)
def test_batch_geocode_validation_errors(
    addresses: list[Any], options: BatchGeocodeOptions | None, exc_type: type[Exception]
) -> None:
    def unexpected(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("network should not be called for invalid inputs")

    with HonuaGeocodingClient("https://geo.example.test", transport=httpx.MockTransport(unexpected)) as client:
        with pytest.raises(exc_type):
            client.batch_geocode(addresses, options)


def test_batch_geocode_non_list_locations_and_non_int_sr_fallback() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"spatialReference": {"wkid": "bad"}, "locations": "unexpected"})

    with HonuaGeocodingClient("https://geo.example.test", transport=httpx.MockTransport(handler)) as client:
        result = client.batch_geocode(["123 Main St"])

    assert result.spatial_reference_wkid == 4326
    assert len(result.locations) == 1
    assert result.locations[0].matched is False
