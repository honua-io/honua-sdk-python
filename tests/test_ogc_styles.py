"""Wire-level unit tests for OGC API - Styles sync and async clients."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError
from honua_sdk.protocols.ogc_styles import (
    MAPBOX_STYLE_MEDIA_TYPE,
    SLD_10_MEDIA_TYPE,
    SLD_11_MEDIA_TYPE,
    AsyncOgcStylesClient,
    OgcStyleEncoding,
    OgcStylesClient,
)


def _styles_get_response(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/ogc/styles":
        return httpx.Response(
            200,
            json={
                "default": "streets",
                "styles": [{"id": "streets", "title": "Streets", "links": [{"href": "/ogc/styles/streets", "rel": "stylesheet"}]}],
                "links": [{"href": "/ogc/styles", "rel": "self"}],
            },
        )
    if request.url.path == "/ogc/styles/conformance":
        return httpx.Response(200, json={"conformsTo": ["http://www.opengis.net/spec/ogcapi-styles-1/1.0/conf/core"]})
    if request.url.path == "/ogc/styles/streets":
        accept = request.headers.get("accept", "")
        if "sld+xml" in accept:
            return httpx.Response(200, headers={"Content-Type": accept}, text="<StyledLayerDescriptor version='1.1.0'/>")
        return httpx.Response(
            200,
            headers={"Content-Type": MAPBOX_STYLE_MEDIA_TYPE},
            text=json.dumps({"version": 8, "name": "Streets", "sources": {}, "layers": []}),
        )
    if request.url.path == "/ogc/styles/streets/metadata":
        return httpx.Response(
            200,
            json={
                "id": "streets",
                "title": "Streets",
                "description": "Default basemap style",
                "keywords": ["basemap", "vector"],
                "license": "CC-BY-4.0",
                "version": "3",
                "links": [{"href": "/ogc/styles/streets", "rel": "stylesheet"}],
            },
        )
    return httpx.Response(404, json={"title": "Not Found"})


def _make_styles_handler(recorded: list[dict[str, Any]]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(
            {
                "method": request.method,
                "path": request.url.path,
                "params": dict(request.url.params),
                "headers": dict(request.headers),
            }
        )
        if request.method == "GET":
            return _styles_get_response(request)
        if request.method == "POST" and request.url.path == "/ogc/styles":
            return httpx.Response(201, headers={"Location": "/ogc/styles/custom-1"})
        if request.method in {"PUT", "DELETE"} and request.url.path == "/ogc/styles/custom-1":
            return httpx.Response(204)
        return httpx.Response(404, json={"title": "Not Found"})

    return handler


def test_ogc_styles_sync_reads_and_encodings() -> None:
    recorded: list[dict[str, Any]] = []
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_make_styles_handler(recorded))) as client:
        styles = OgcStylesClient(client)
        listing = styles.list_styles()
        assert listing.default == "streets"
        assert listing.styles[0].id == "streets"
        assert styles.conformance()["conformsTo"]

        mb_sheet = styles.get_stylesheet("streets")
        assert mb_sheet.media_type == MAPBOX_STYLE_MEDIA_TYPE
        assert mb_sheet.as_json()["version"] == 8

        sld10 = styles.get_stylesheet("streets", encoding=OgcStyleEncoding.SLD_10)
        assert recorded[-1]["headers"]["accept"] == SLD_10_MEDIA_TYPE
        assert "<StyledLayerDescriptor" in sld10.content

        sld11 = styles.get_stylesheet("streets", encoding=OgcStyleEncoding.SLD_11)
        assert recorded[-1]["headers"]["accept"] == SLD_11_MEDIA_TYPE
        assert sld11.encoding is OgcStyleEncoding.SLD_11

        meta = styles.get_style_metadata("streets")
        assert meta.keywords == ("basemap", "vector")


def test_ogc_styles_sync_writes_and_validation() -> None:
    recorded: list[dict[str, Any]] = []
    with HonuaClient("https://demo.honua.io", transport=httpx.MockTransport(_make_styles_handler(recorded))) as client:
        styles = OgcStylesClient(client)
        location = styles.create_style(
            {"version": 8, "name": "Custom", "sources": {}, "layers": []},
            handling="strict",
            validation="validate",
            idempotency_key="style-create-1",
        )
        assert location == "/ogc/styles/custom-1"
        assert recorded[-1]["headers"]["prefer"] == "handling=strict"
        assert recorded[-1]["params"] == {"validate": "yes"}

        styles.update_style("custom-1", '{"version":8,"layers":[]}', handling="strict")
        assert recorded[-1]["method"] == "PUT"
        styles.delete_style("custom-1")
        assert recorded[-1]["method"] == "DELETE"

        with pytest.raises(HonuaHttpError) as exc_info:
            styles.get_style_metadata("missing")
        assert exc_info.value.status_code == 404
        with pytest.raises(ValueError, match="style_id"):
            styles.get_stylesheet("   ")
        with pytest.raises(ValueError, match="non-empty"):
            styles.update_style("custom-1", "   ")
        with pytest.raises(ValueError, match="handling"):
            styles.create_style("{}", handling="bad")  # type: ignore[arg-type]


@pytest.mark.anyio
async def test_ogc_styles_async_client_wire_contract() -> None:
    recorded: list[dict[str, Any]] = []
    async with AsyncHonuaClient(
        "https://demo.honua.io",
        transport=httpx.MockTransport(_make_styles_handler(recorded)),
    ) as client:
        styles = AsyncOgcStylesClient(client)
        assert (await styles.list_styles()).styles[0].id == "streets"
        assert "conformsTo" in await styles.conformance()
        assert (await styles.get_stylesheet("streets")).as_json()["name"] == "Streets"
        assert (await styles.get_style_metadata("streets")).license == "CC-BY-4.0"
        assert await styles.create_style({"version": 8, "layers": []}) == "/ogc/styles/custom-1"
        await styles.update_style("custom-1", {"version": 8, "layers": []}, validation="validate")
        assert recorded[-1]["params"] == {"validate": "yes"}
        await styles.delete_style("custom-1")
        assert recorded[-1]["method"] == "DELETE"
