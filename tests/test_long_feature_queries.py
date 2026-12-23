"""Feature queries too long for a URL are sent as a form POST and stay retryable reads."""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaTimeoutError, HonuaTransportError
from honua_sdk._endpoints import build_query_features_request
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols import H3QueryOptions
import itertools

pytestmark = pytest.mark.anyio

SAFE_URL_LENGTH = 2_000
POINTS = 5_000
GRID = [(oid, float(oid % 20), float(oid // 20)) for oid in range(400)]


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    async def skip(_: float) -> None:
        return None

    monkeypatch.setattr("time.sleep", lambda _: None)
    monkeypatch.setattr("anyio.sleep", skip)
    monkeypatch.setattr("asyncio.sleep", skip)


def _circle(points: int) -> dict[str, Any]:
    ring = [
        [9.5 + 6.2 * math.cos(2 * math.pi * i / points), 9.5 + 6.2 * math.sin(2 * math.pi * i / points)]
        for i in range(points)
    ]
    return {"geometry": {"rings": [[*ring, ring[0]]], "spatialReference": {"wkid": 4326}}}


def _inside(ring: list[list[float]], x: float, y: float) -> bool:
    crossings = 0
    for (x1, y1), (x2, y2) in itertools.pairwise(ring):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            crossings += 1
    return crossings % 2 == 1


def _sent_params(request: httpx.Request) -> dict[str, str]:
    if request.method == "GET":
        return dict(request.url.params)
    assert request.headers["content-type"] == "application/x-www-form-urlencoded"
    assert not request.url.query
    return {key: values[0] for key, values in parse_qs(request.content.decode(), keep_blank_values=True).items()}


class FeatureService:
    """Filter a point grid by the polygon it receives, refusing URLs that are too long."""

    def __init__(self, *failures: httpx.Response | Exception) -> None:
        self.requests: list[httpx.Request] = []
        self._failures = list(failures)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._failures:
            failure = self._failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return failure
        return self._answer(request)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if len(str(request.url)) > SAFE_URL_LENGTH:
            return httpx.Response(414)
        params = _sent_params(request)
        rows = GRID
        if "geometry" in params:
            ring = json.loads(params["geometry"])["rings"][0]
            rows = [row for row in GRID if _inside(ring, row[1], row[2])]
        features = [{"attributes": {"OBJECTID": oid}, "geometry": {"x": x, "y": y}} for oid, x, y in rows]
        return httpx.Response(200, json={"objectIdFieldName": "OBJECTID", "features": features})


def _client(service: Callable[[httpx.Request], httpx.Response], **options: Any) -> HonuaClient:
    return HonuaClient("https://example.test", transport=httpx.MockTransport(service), **options)


def _async_client(service: Callable[[httpx.Request], httpx.Response]) -> AsyncHonuaClient:
    return AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(service))


async def test_long_polygon_filter_returns_the_matching_rows() -> None:
    expected = [oid for oid, x, y in GRID if math.hypot(x - 9.5, y - 9.5) < 6.2]
    assert 0 < len(expected) < len(GRID)
    service = FeatureService()
    with _client(service) as client:
        source = client.layer("roads", 0)
        assert [f.id for f in source.query(spatial_filter=_circle(POINTS)).features] == expected
        assert [f.id for f in source.stream(spatial_filter=_circle(POINTS))] == expected
    async with _async_client(service) as client:
        result = await client.layer("roads", 0).query(spatial_filter=_circle(POINTS))
    assert [f.id for f in result.features] == expected
    assert {request.method for request in service.requests} == {"POST"}


def test_short_query_stays_a_get() -> None:
    service = FeatureService()
    with _client(service) as client:
        client.query_features("roads", 0, where="a = 1")
    assert [request.method for request in service.requests] == ["GET"]
    assert _sent_params(service.requests[0])["where"] == "a = 1"


@pytest.mark.parametrize("base_url", [None, "https://example.test"])
def test_method_switches_at_the_safe_url_length(base_url: str | None) -> None:
    for length in range(1_800, 2_100):
        prepared = build_query_features_request("roads", 0, base_url=base_url, where="x" * length)
        url = str(httpx.URL((base_url or "") + prepared.path, params=prepared.params or prepared.data))
        assert (prepared.method == "GET") == (len(url) <= SAFE_URL_LENGTH), len(url)


def test_post_carries_the_same_parameters_as_the_get() -> None:
    options: dict[str, Any] = {"out_fields": ["a", "b"], "return_geometry": False}
    extra = {"resultOffset": 10, "returnDistinctValues": True, "note": "a&b=c é"}
    service = FeatureService()
    with _client(service) as client:
        client.query_features("roads", 0, where="a = 1", extra_params=extra, **options)
        client.query_features("roads", 0, where="a = 1", extra_params={**extra, "pad": "x" * 3_000}, **options)
    short, long = service.requests
    assert (short.method, long.method) == ("GET", "POST")
    posted = _sent_params(long)
    assert posted.pop("pad") == "x" * 3_000
    assert posted == _sent_params(short)


@pytest.mark.parametrize("response_format", ["arrow", "parquet"])
async def test_long_table_reads_are_posted_and_retried(response_format: str) -> None:
    def respond(requests: list[httpx.Request]) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(503 if len(requests) == 1 else 200, content=b"table")

        return handler

    options = {"where": "x" * 3_000, "response_format": response_format, "base_url": "https://example.test"}
    sync_requests: list[httpx.Request] = []
    with _client(respond(sync_requests)) as client:
        assert client._request_columnar("roads", 0, options).content == b"table"
    async_requests: list[httpx.Request] = []
    async with _async_client(respond(async_requests)) as client:
        assert (await client._request_columnar("roads", 0, options)).content == b"table"
    for request in (*sync_requests, *async_requests):
        assert request.method == "POST"
        assert request.headers["accept"].startswith("application/vnd.apache")
        assert _sent_params(request)["f"] == response_format
    assert (len(sync_requests), len(async_requests)) == (2, 2)


async def test_long_query_is_retried_like_a_get() -> None:
    failures = (httpx.Response(503), httpx.ConnectError("refused"))
    service = FeatureService(*failures)
    with _client(service) as client:
        assert client.query_features("roads", 0, extra_params=_as_params(_circle(POINTS)))["features"]
    assert [request.method for request in service.requests] == ["POST"] * 3
    assert len({request.content for request in service.requests}) == 1
    service = FeatureService(*failures)
    async with _async_client(service) as client:
        assert (await client.query_features("roads", 0, extra_params=_as_params(_circle(POINTS))))["features"]
    assert len(service.requests) == 3


class H3Service(FeatureService):
    """Answer ``queryH3`` with one cell once the failures are used up."""

    def _answer(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"features": [{"attributes": {"cellIndex": "8928308280fffff", "count": 3}}]})


async def test_posted_h3_query_is_retried_like_a_get() -> None:
    failures = (httpx.Response(503), httpx.ConnectError("refused"))
    options = H3QueryOptions(where="a = 1", method="POST")
    service = H3Service(*failures)
    with _client(service) as client:
        assert client.feature_server("roads").query_h3(0, 6, options).cells[0].count == 3
    async_service = H3Service(*failures)
    async with _async_client(async_service) as client:
        assert (await client.feature_server("roads").query_h3(0, 6, options)).cells[0].count == 3
    for requests in (service.requests, async_service.requests):
        assert [request.method for request in requests] == ["POST"] * 3
        assert {_sent_params(request)["where"] for request in requests} == {"a = 1"}
        assert not any("idempotency-key" in request.headers for request in requests)


def test_redirect_never_drops_the_filter_of_a_posted_h3_query() -> None:
    service = H3Service(httpx.Response(302, headers={"location": "https://example.test/elsewhere"}))
    with _client(service, follow_redirects=True) as client, pytest.raises(HonuaHttpError) as caught:
        client.feature_server("roads").query_h3(0, 6, H3QueryOptions(method="POST"))
    assert caught.value.status_code == 302


def test_retry_settings_apply_to_a_long_query() -> None:
    service = FeatureService(httpx.Response(503))
    with _client(service) as client, pytest.raises(HonuaHttpError):
        client.with_options(max_retries=0).query_features("roads", 0, where="x" * 3_000)
    assert len(service.requests) == 1


def test_other_posts_are_not_retried() -> None:
    service = FeatureService(httpx.Response(503))
    with _client(service) as client, pytest.raises(HonuaHttpError):
        client._request("POST", "/anything", data={"a": "b"})
    assert len(service.requests) == 1


def test_redirect_never_drops_the_filter_of_a_long_query() -> None:
    service = FeatureService(httpx.Response(302, headers={"location": "https://example.test/elsewhere"}))
    with _client(service, follow_redirects=True) as client, pytest.raises(HonuaHttpError) as caught:
        client.query_features("roads", 0, where="x" * 3_000)
    assert caught.value.status_code == 302
    assert len(service.requests) == 1


def _as_params(spatial_filter: dict[str, Any]) -> dict[str, str]:
    return {"geometry": json.dumps(spatial_filter["geometry"])}


@pytest.mark.parametrize(
    "error",
    [
        httpx.InvalidURL("URL too long"),
        httpx.StreamConsumed(),
        httpx.CookieConflict("two cookies"),
        httpx.TooManyRedirects("loop"),
    ],
)
async def test_http_library_errors_stay_inside(error: Exception) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise error

    options = {"where": "1=1", "response_format": "arrow", "base_url": "https://example.test"}
    with _client(fail) as client:
        for call in (
            lambda: client.query_features("roads", 0),
            lambda: client._request_columnar("roads", 0, options),
            lambda: client.stream_request("GET", "/x").__enter__(),
        ):
            with pytest.raises(HonuaTransportError):
                call()
    async with _async_client(fail) as client:
        with pytest.raises(HonuaTransportError):
            await client.query_features("roads", 0)
        with pytest.raises(HonuaTransportError):
            await client._request_columnar("roads", 0, options)
        with pytest.raises(HonuaTransportError):
            async with client.stream_request("GET", "/x"):
                pass


@pytest.mark.parametrize("error", [httpx.InvalidURL("URL too long"), httpx.StreamConsumed(), httpx.ReadError("cut")])
def test_http_library_errors_stay_inside_grpc_web(error: Exception) -> None:
    pytest.importorskip("grpc")
    from honua_sdk.grpc._web import GrpcWebRpcError, _transport_errors

    with pytest.raises(GrpcWebRpcError), _transport_errors():
        raise error


async def test_url_the_library_refuses_is_a_transport_error() -> None:
    too_long = "x" * 70_000
    with _client(FeatureService()) as client:
        with pytest.raises(HonuaTransportError, match="URL"):
            client._request("GET", "/items", params={"filter": too_long})
        with pytest.raises(HonuaTransportError, match="URL"):
            client._request("GET", f"/{too_long}")
    async with _async_client(FeatureService()) as client:
        with pytest.raises(HonuaTransportError, match="URL"):
            await client._request("GET", f"/{too_long}")


def test_timeouts_keep_their_own_type() -> None:
    def time_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with _client(time_out, max_retries=0) as client, pytest.raises(HonuaTimeoutError):
        client.query_features("roads", 0, where="x" * 3_000)
