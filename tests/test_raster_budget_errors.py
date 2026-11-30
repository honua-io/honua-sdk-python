"""Tests for HonuaRasterBudgetError across RFC 7807, WCS OWS XML, and GeoServices envelopes."""

from __future__ import annotations

import httpx
import pytest

from honua_sdk import (
    HonuaClient,
    HonuaHttpError,
    HonuaRasterBudgetError,
    HonuaRateLimitError,
)


def _problem_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "concurrency" in url:
        return httpx.Response(
            429,
            headers={"Content-Type": "application/problem+json", "Retry-After": "7"},
            json={
                "type": "https://honua.io/problems/raster-concurrency-exceeded",
                "title": "Too Many Requests",
                "status": 429,
                "detail": "Raster concurrency limit reached.",
                "code": "RASTER_CONCURRENCY_EXCEEDED",
                "surface": "ogc-coverages",
                "operation": "get-coverage",
                "dimension": "maxConcurrentPerTenant",
                "requested": 9,
                "limit": 8,
                "retryable": True,
                "retryAfterSeconds": 7,
            },
        )
    if "ordinary-rate-limit" in url:
        return httpx.Response(429, headers={"Retry-After": "3"}, json={"detail": "Rate limit exceeded"})
    return httpx.Response(
        413,
        headers={"Content-Type": "application/problem+json"},
        json={
            "type": "https://honua.io/problems/raster-budget-exceeded",
            "title": "Payload Too Large",
            "status": 413,
            "detail": "Decoded bytes exceed budget.",
            "code": "RASTER_BUDGET_EXCEEDED",
            "surface": "cog",
            "operation": "tile",
            "dimension": "maxDecodedBytes",
            "requested": 104857600,
            "limit": 67108864,
            "promotion": {
                "processId": "raster.resample",
                "submitUrl": "/ogc/processes/processes/raster.resample/execution",
                "guidance": "Use OGC API Processes for large raster exports.",
            },
        },
    )


def test_rfc7807_problem_json_413_and_429_map_to_raster_budget_error() -> None:
    with HonuaClient("https://honua.example", transport=httpx.MockTransport(_problem_handler), max_retries=0) as client:
        with pytest.raises(HonuaRasterBudgetError) as err413:
            client._request("GET", "/ogc/coverages/collections/1/coverage")
        assert isinstance(err413.value, HonuaHttpError)
        assert (err413.value.status_code, err413.value.dimension, err413.value.requested, err413.value.limit) == (
            413,
            "maxDecodedBytes",
            104857600,
            67108864,
        )
        assert (err413.value.surface, err413.value.operation) == ("cog", "tile")
        assert err413.value.promotion is not None
        assert err413.value.promotion.submit_url == "/ogc/processes/processes/raster.resample/execution"

        with pytest.raises(HonuaRasterBudgetError) as err429:
            client._request("GET", "/ogc/coverages/collections/concurrency/coverage")
        assert (err429.value.status_code, err429.value.code, err429.value.retry_after, err429.value.retryable) == (
            429,
            "RASTER_CONCURRENCY_EXCEEDED",
            7.0,
            True,
        )

        with pytest.raises(HonuaRateLimitError) as plain429:
            client._request("GET", "/ordinary-rate-limit")
        assert not isinstance(plain429.value, HonuaRasterBudgetError)
        assert plain429.value.retry_after == 3.0


def _envelope_handler(request: httpx.Request) -> httpx.Response:
    path = str(request.url)
    if "/wcs" in path:
        ows_429 = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<ows:ExceptionReport xmlns:ows="http://www.opengis.net/ows/2.0" version="2.0.0">'
            '<ows:Exception exceptionCode="NoApplicableCode" locator="maxConcurrentGlobal">'
            "<ows:ExceptionText>Raster concurrency limit reached.</ows:ExceptionText>"
            "</ows:Exception></ows:ExceptionReport>"
        )
        return httpx.Response(429, text=ows_429, headers={"Content-Type": "application/xml", "Retry-After": "12"})
    if "http200-envelope" in path:
        return httpx.Response(
            200,
            json={
                "error": {
                    "code": 413,
                    "message": "Raster request exceeded synchronous budget.",
                    "details": [
                        "dimension=maxOutputCells; requested=50000000; limit=16777216",
                        "promotion=/ogc/processes/processes/raster.resample/execution",
                        "Submit via async geoprocessing.",
                    ],
                }
            },
        )
    if "gs-429" in path:
        return httpx.Response(
            429,
            headers={"Retry-After": "5"},
            json={
                "error": {
                    "code": 429,
                    "message": "Raster concurrency limit reached.",
                    "details": ["dimension=maxConcurrentPerTenant; requested=5; limit=4"],
                }
            },
        )
    return httpx.Response(413, text="Payload too large")


def test_wcs_ows_429_and_geoservices_413_429_envelopes_map_to_raster_budget_error() -> None:
    with HonuaClient("https://honua.example", transport=httpx.MockTransport(_envelope_handler), max_retries=0) as client:
        with pytest.raises(HonuaRasterBudgetError) as wcs429:
            client._request("GET", "/ogc/services/img/wcs")
        assert (wcs429.value.status_code, wcs429.value.surface, wcs429.value.dimension, wcs429.value.retry_after) == (
            429,
            "wcs",
            "maxConcurrentGlobal",
            12.0,
        )

        with pytest.raises(HonuaRasterBudgetError) as gs200:
            client.image_server("http200-envelope").metadata()
        assert (gs200.value.status_code, gs200.value.error_code, gs200.value.dimension, gs200.value.requested) == (
            413,
            413,
            "maxOutputCells",
            50000000,
        )
        assert gs200.value.promotion is not None
        assert gs200.value.promotion.process_id == "raster.resample"

        with pytest.raises(HonuaRasterBudgetError) as gs429:
            client._request("GET", "/rest/services/gs-429/ImageServer/exportImage")
        assert (gs429.value.status_code, gs429.value.dimension, gs429.value.retry_after) == (
            429,
            "maxConcurrentPerTenant",
            5.0,
        )

        with pytest.raises(HonuaRasterBudgetError) as plain413:
            client._request("GET", "/plain-413")
        assert (plain413.value.status_code, plain413.value.code) == (413, "RASTER_BUDGET_EXCEEDED")
