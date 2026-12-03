"""Wire-level unit tests for OData v4 CRUD operations (sync and async)."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError


def _crud_response(request: httpx.Request, body: dict[str, Any] | None) -> httpx.Response:
    if request.method == "POST":
        if request.headers.get("prefer") == "return=minimal":
            return httpx.Response(204, headers={"Preference-Applied": "return=minimal"})
        return httpx.Response(
            201,
            json={"LayerId": 3, "ObjectId": 101, "@odata.etag": 'W/"v1"', **(body or {})},
        )
    if request.headers.get("if-match") == 'W/"stale"':
        return httpx.Response(
            412,
            json={"error": {"code": "PreconditionFailed", "message": "ETag mismatch"}},
        )
    if request.method in {"PUT", "PATCH"}:
        if request.headers.get("prefer") == "return=minimal":
            return httpx.Response(204, headers={"Preference-Applied": "return=minimal"})
        return httpx.Response(
            200,
            json={"LayerId": 3, "ObjectId": 101, "@odata.etag": 'W/"v2"', **(body or {})},
        )
    if request.method == "DELETE":
        return httpx.Response(204)
    return httpx.Response(404)


def _make_crud_handler(recorded: list[dict[str, Any]]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        recorded.append(
            {
                "method": request.method,
                "path": request.url.path,
                "headers": dict(request.headers),
                "body": body,
            }
        )
        return _crud_response(request, body)

    return handler


def test_odata_sync_create_and_replace_wire_contract() -> None:
    recorded: list[dict[str, Any]] = []
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_make_crud_handler(recorded))) as client:
        odata = client.odata()
        created_root = odata.create_entity(
            {"LayerId": 3, "Attributes": {"name": "parcel-a"}},
            idempotency_key="idem-create-1",
        )
        assert created_root["ObjectId"] == 101
        assert recorded[-1]["path"] == "/odata/Features"
        assert recorded[-1]["headers"]["idempotency-key"] == "idem-create-1"

        created_min = odata.create_entity({"Attributes": {"name": "parcel-b"}}, layer_id=3, prefer="minimal")
        assert created_min == {}
        assert recorded[-1]["path"] == "/odata/Layers(3)/Features"
        assert recorded[-1]["headers"]["prefer"] == "return=minimal"

        replaced = odata.update_entity(
            3,
            101,
            {"Attributes": {"name": "parcel-replaced"}},
            if_match='W/"v1"',
            extra_headers={"X-Trace-Note": "replace"},
        )
        assert replaced["@odata.etag"] == 'W/"v2"'
        assert recorded[-1]["method"] == "PUT"
        assert recorded[-1]["path"] == "/odata/Features(LayerId=3,ObjectId=101)"


def test_odata_sync_patch_delete_and_validation() -> None:
    recorded: list[dict[str, Any]] = []
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_make_crud_handler(recorded))) as client:
        odata = client.odata()
        patched = odata.patch_entity(
            3,
            101,
            {"Attributes": {"status": "approved"}},
            if_match='W/"v2"',
            if_none_match='W/"v0"',
        )
        assert patched["Attributes"] == {"status": "approved"}
        assert recorded[-1]["method"] == "PATCH"

        odata.delete_entity(3, 101, if_match='W/"v2"')
        assert recorded[-1]["method"] == "DELETE"

        with pytest.raises(HonuaHttpError) as exc_info:
            odata.patch_entity(3, 101, {"Attributes": {"status": "conflict"}}, if_match='W/"stale"')
        assert exc_info.value.status_code == 412

        with pytest.raises(ValueError, match="if_match"):
            odata.update_entity(3, 101, {}, if_match="   ")
        with pytest.raises(ValueError, match="if_none_match"):
            odata.delete_entity(3, 101, if_none_match="")
        with pytest.raises(ValueError, match="preference"):
            odata.create_entity({}, prefer="invalid")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="layer_id"):
            odata.create_entity({}, layer_id=True)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="object_id"):
            odata.delete_entity(3, False)  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_odata_async_crud_wire_contract() -> None:
    recorded: list[dict[str, Any]] = []
    async with AsyncHonuaClient(
        "https://demo.honua.io",
        transport=httpx.MockTransport(_make_crud_handler(recorded)),
    ) as client:
        odata = client.odata()
        created = await odata.create_entity({"Attributes": {"name": "async-parcel"}}, layer_id=3)
        assert created["ObjectId"] == 101

        updated = await odata.update_entity(3, 101, {"Attributes": {"name": "v2"}}, prefer="minimal")
        assert updated == {}

        patched = await odata.patch_entity(3, 101, {"Attributes": {"name": "v3"}}, if_match='W/"v2"')
        assert patched["Attributes"] == {"name": "v3"}

        await odata.delete_entity(3, 101, if_match='W/"v3"')
        assert recorded[-1]["method"] == "DELETE"

        with pytest.raises(HonuaHttpError) as exc_info:
            await odata.delete_entity(3, 101, if_match='W/"stale"')
        assert exc_info.value.status_code == 412
