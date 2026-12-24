"""Tests for the generated ``honua_admin.raw`` OpenAPI client."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_admin.raw import (
    ADMIN_API_BASE_PATH,
    ADMIN_API_OPERATION_COUNT,
    ADMIN_API_SERVER_SHA,
    ADMIN_API_SPEC_SHA256,
    ADMIN_OPERATIONS,
    AdminOperationDescriptor,
    AsyncRawAdminClient,
    AsyncRawClientOptions,
    RawAdminClient,
    RawClientOptions,
    RawRequest,
    RawResponse,
)
from honua_admin.raw._codec import normalize_base_path
from honua_sdk import HonuaHttpError


def test_raw_catalog_covers_pinned_admin_operations() -> None:
    assert ADMIN_API_OPERATION_COUNT >= 396
    assert len(ADMIN_OPERATIONS) == ADMIN_API_OPERATION_COUNT
    assert ADMIN_API_BASE_PATH == "/api/v1/admin"
    assert len(ADMIN_API_SERVER_SHA) == 40
    assert len(ADMIN_API_SPEC_SHA256) == 64

    descriptor = ADMIN_OPERATIONS["getConnections"]
    assert isinstance(descriptor, AdminOperationDescriptor)
    assert descriptor.method == "GET"
    assert descriptor.path == "/connections"
    assert descriptor.mutating is False

    # Removed legacy manifest and metadata-resource endpoints must not appear in the catalog.
    paths = {op.path for op in ADMIN_OPERATIONS.values()}
    assert "/manifest" not in paths
    assert "/manifest/apply" not in paths
    assert "/metadata/resources" not in paths


def test_sync_raw_property_and_get_with_path_and_query() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["raw_path"] = request.url.raw_path.decode("ascii")
        seen["query"] = list(request.url.params.multi_items())
        seen["header"] = request.headers.get("x-trace-id")
        return httpx.Response(200, json={"success": True, "data": {"id": "c/1"}})

    transport = httpx.MockTransport(handler)
    with HonuaAdminClient("https://example.test", api_key="k", transport=transport, max_retries=0) as admin:
        raw = admin.raw
        assert len(raw.operations) == ADMIN_API_OPERATION_COUNT
        assert raw.operation("getConnection").method == "GET"
        result = raw.call(
            "getConnection",
            RawRequest(
                path={"id": "c/1"},
                query={"verbose": True, "disabled": False, "skip": None, "tags": ["a", "b"]},
                headers={"X-Trace-Id": "t-1"},
                timeout=5.0,
            ),
        )
        # Borrowed raw client must not close the parent admin client.
        raw.close()
        assert not admin._client.is_closed

    assert isinstance(result, RawResponse)
    assert result.operation_id == "getConnection"
    assert result.status_code == 200
    assert result.data == {"success": True, "data": {"id": "c/1"}}
    assert seen["method"] == "GET"
    assert seen["raw_path"].split("?", 1)[0] == "/api/v1/admin/connections/c%2F1"
    assert seen["query"] == [("verbose", "true"), ("disabled", "false"), ("tags", "a"), ("tags", "b")]
    assert seen["header"] == "t-1"


def test_sync_raw_standalone_url_client_owns_lifecycle_and_posts_json() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content.decode("utf-8"))
        seen["idempotency"] = request.headers.get("idempotency-key")
        seen["api_key"] = request.headers.get("x-api-key")
        return httpx.Response(201, json={"connectionId": "conn-1"})

    options = RawClientOptions(
        api_key="secret-key",
        transport=httpx.MockTransport(handler),
        max_retries=0,
    )
    with RawAdminClient("https://example.test", options=options) as raw:
        result = raw.call(
            "createConnection",
            RawRequest(body={"name": "primary"}, idempotency_key="idem-1"),
        )
        inner_client = raw._admin._client
    assert inner_client.is_closed
    assert result.status_code == 201
    assert result.data == {"connectionId": "conn-1"}
    assert seen["method"] == "POST"
    assert seen["path"] == "/api/v1/admin/connections"
    assert seen["body"] == {"name": "primary"}
    assert seen["idempotency"] == "idem-1"
    assert seen["api_key"] == "secret-key"


def test_sync_raw_response_decoding_variants() -> None:
    responses = [
        httpx.Response(204),
        httpx.Response(200, text="col1,col2\n1,2\n", headers={"Content-Type": "text/csv; charset=utf-8"}),
        httpx.Response(200, content=b"%PDF-1.7", headers={"Content-Type": "application/pdf"}),
    ]
    iterator = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        return next(iterator)

    options = RawClientOptions(transport=httpx.MockTransport(handler), max_retries=0)
    with RawAdminClient("https://example.test", options=options) as raw:
        res_empty = raw.call("deleteConnection", RawRequest(path={"id": "c1"}))
        res_csv = raw.call("getConnections")
        res_bin = raw.call("getConnections")

    assert res_empty.data is None
    assert res_csv.data == "col1,col2\n1,2\n"
    assert res_bin.data == b"%PDF-1.7"


def test_sync_raw_decodes_ndjson_as_text_and_preserves_json_variants() -> None:
    ndjson_payload = '{"id":1,"action":"login"}\n{"id":2,"action":"export"}\n'
    responses = [
        httpx.Response(200, text=ndjson_payload, headers={"Content-Type": "application/x-ndjson"}),
        httpx.Response(200, text=ndjson_payload, headers={"Content-Type": "application/x-ndjson; charset=utf-8"}),
        httpx.Response(200, json={"type": "FeatureCollection", "features": []}, headers={"Content-Type": "application/geo+json"}),
    ]
    iterator = iter(responses)
    seen_requests: list[tuple[str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append((request.headers.get("content-type", ""), request.content))
        return next(iterator)

    options = RawClientOptions(transport=httpx.MockTransport(handler), max_retries=0)
    with RawAdminClient("https://example.test", options=options) as raw:
        res_ndjson = raw.call("exportObservabilityAudit")
        res_ndjson_charset = raw.call("exportObservabilityAudit")
        res_geojson = raw.call(
            "createConnection",
            RawRequest(body=ndjson_payload, content_type="application/x-ndjson"),
        )

    assert res_ndjson.data == ndjson_payload
    assert res_ndjson_charset.data == ndjson_payload
    assert res_geojson.data == {"type": "FeatureCollection", "features": []}
    assert seen_requests[2] == ("application/x-ndjson", ndjson_payload.encode("utf-8"))


def test_sync_raw_request_body_variants() -> None:
    seen: list[tuple[str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.headers.get("content-type", ""), request.content))
        return httpx.Response(200, json={"ok": True})

    options = RawClientOptions(transport=httpx.MockTransport(handler), max_retries=0)
    with RawAdminClient("https://example.test", options=options) as raw:
        raw.call(
            "createConnection",
            RawRequest(body={"x": 1}, content_type="application/merge-patch+json"),
        )
        raw.call(
            "createConnection",
            RawRequest(body=b"\x00\x01", content_type="application/octet-stream"),
        )
        raw.call(
            "createConnection",
            RawRequest(body="<xml/>", content_type="application/xml"),
        )
        raw.call(
            "createConnection",
            RawRequest(body={"TableName": "t1"}, content_type="multipart/form-data"),
        )
        raw.call(
            "createConnection",
            RawRequest(files={"file": ("a.bin", b"abc", "application/octet-stream")}, data={"TableName": "t2"}),
        )

    assert "application/merge-patch+json" in seen[0][0]
    assert seen[1] == ("application/octet-stream", b"\x00\x01")
    assert seen[2] == ("application/xml", b"<xml/>")
    assert "multipart/form-data" in seen[3][0]
    assert b'name="TableName"\r\n\r\nt1\r\n' in seen[3][1]
    assert "multipart/form-data" in seen[4][0]


def test_raw_validation_and_error_paths() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not found"})

    transport = httpx.MockTransport(handler)
    with HonuaAdminClient("https://example.test", transport=transport, max_retries=0) as admin:
        with pytest.raises(ValueError, match="Pass `options` only"):
            RawAdminClient(admin, options=RawClientOptions())

        raw = admin.raw
        with pytest.raises(KeyError, match="Unknown Honua Admin operationId"):
            raw.call("doesNotExist")  # type: ignore[arg-type]

        with pytest.raises(ValueError, match="Missing required admin path parameter: id"):
            raw.call("getConnection")

        with pytest.raises(ValueError, match="Unknown admin path parameter"):
            raw.call("getConnection", RawRequest(path={"id": "c1", "extra": "x"}))

        with pytest.raises(ValueError, match="Provide either `body` or `files`/`data`"):
            raw.call("createConnection", RawRequest(body={"a": 1}, data={"b": "2"}))

        with pytest.raises(ValueError, match="multipart/form-data body must be a mapping"):
            raw.call("createConnection", RawRequest(body="not-a-map", content_type="multipart/form-data"))

        with pytest.raises(HonuaHttpError) as exc_info:
            raw.call("getConnections")
        assert exc_info.value.status_code == 404

    assert normalize_base_path("") == ""
    assert normalize_base_path("api/v1/admin/") == "/api/v1/admin"


def test_async_raw_client_property_and_standalone() -> None:
    seen: list[tuple[str, str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        return httpx.Response(200, json={"items": []})

    async def run() -> None:
        async with AsyncHonuaAdminClient(
            "https://example.test",
            api_key="k",
            transport=httpx.MockTransport(handler),
            max_retries=0,
        ) as admin:
            with pytest.raises(ValueError, match="Pass `options` only"):
                AsyncRawAdminClient(admin, options=AsyncRawClientOptions())
            raw = admin.raw
            assert len(raw.operations) == ADMIN_API_OPERATION_COUNT
            assert raw.operation("getConnections").method == "GET"
            result = await raw.call("getConnections")
            assert result.data == {"items": []}
            await raw.close()
            assert not admin._client.is_closed

        opts = AsyncRawClientOptions(
            api_key="k",
            transport=httpx.MockTransport(handler),
            max_retries=0,
            base_path="/custom/admin/",
        )
        async with AsyncRawAdminClient("https://example.test", options=opts) as raw:
            result2 = await raw.call(
                "createConnection",
                RawRequest(body={"name": "async-conn"}, idempotency_key="async-idem"),
            )
            assert result2.status_code == 200
            inner = raw._admin._client
        assert inner.is_closed

    asyncio.run(run())
    assert seen == [("GET", "/api/v1/admin/connections"), ("POST", "/custom/admin/connections")]


def test_every_generated_operation_is_invocable() -> None:
    """Smoke-dispatch every generated operation descriptor through ``RawAdminClient``."""
    called: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append((request.method, request.url.path))
        return httpx.Response(204)

    options = RawClientOptions(transport=httpx.MockTransport(handler), max_retries=0)
    with RawAdminClient("https://example.test", options=options) as raw:
        for op_id, descriptor in ADMIN_OPERATIONS.items():
            # Supply synthetic values for every {param} in the route template.
            params = {
                part.split("}", 1)[0]: "sample"
                for part in descriptor.path.split("{")[1:]
            }
            response = raw.call(op_id, RawRequest(path=params or None))
            assert response.status_code == 204
            assert response.operation_id == op_id

    assert len(called) == ADMIN_API_OPERATION_COUNT
