"""Tests for verified reads (verify=True), Source.pages(), and CLI --bbox."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk._source_verify import build_verified_result, parse_bbox_arg
from honua_sdk.cli import main as cli_main
from honua_sdk.models import QueryFeature, Result


def test_source_query_verify_reports_complete_when_unchanged() -> None:
    count_params: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("returnCountOnly") == "true":
            count_params.append(dict(request.url.params))
            return httpx.Response(200, json={"count": 2})
        return httpx.Response(
            200,
            json={
                "objectIdFieldName": "OBJECTID",
                "features": [
                    {"attributes": {"OBJECTID": 1, "name": "a"}},
                    {"attributes": {"OBJECTID": 2, "name": "b"}},
                ],
            },
        )

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(handler)) as client:
        result = client.layer("parcels", 0).query(where="status='open'", bbox=(-10, 0, 10, 20), verify=True)

    assert len(count_params) == 2
    for params in count_params:
        assert params["where"] == "status='open'"
        assert json.loads(params["geometry"]) == {
            "xmin": -10.0,
            "ymin": 0.0,
            "xmax": 10.0,
            "ymax": 20.0,
            "spatialReference": {"wkid": 4326},
        }
    assert result.verification is not None
    assert result.verification.expected == 2
    assert result.verification.received == 2
    assert result.verification.duplicates == 0
    assert result.verification.changed_during_read is False
    assert result.verification.complete is True


def test_source_query_verify_detects_changed_layer_and_duplicates() -> None:
    counts = iter([2, 3])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": next(counts)})
        return httpx.Response(
            200,
            json={
                "objectIdFieldName": "OBJECTID",
                "features": [
                    {"attributes": {"OBJECTID": 1, "name": "a"}},
                    {"attributes": {"OBJECTID": 1, "name": "a"}},
                ],
            },
        )

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(handler)) as client:
        result = client.layer("parcels", 0).query(verify=True)

    assert result.verification is not None
    assert result.verification.expected == 2
    assert result.verification.received == 2
    assert result.verification.duplicates == 1
    assert result.verification.changed_during_read is True
    assert result.verification.complete is False


def test_source_query_verify_rejects_limit_and_offset() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("Should not send a request")

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(handler)) as client:
        layer = client.layer("parcels", 0)
        with pytest.raises(ValueError, match="limit or offset"):
            layer.query(limit=5, verify=True)
        with pytest.raises(ValueError, match="limit or offset"):
            layer.query(offset=1, verify=True)


def test_build_verified_result_handles_missing_rows() -> None:
    res = Result(features=(QueryFeature(id=1, properties={}),))
    verified = build_verified_result(2, 2, res)
    assert verified.verification is not None
    assert verified.verification.changed_during_read is True
    assert verified.verification.complete is False


def test_source_pages_yields_fixed_size_batches_without_dropping_rows() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "objectIdFieldName": "OBJECTID",
                "features": [{"attributes": {"OBJECTID": idx, "name": f"r{idx}"}} for idx in range(1, 6)],
            },
        )

    with HonuaClient("https://gis.example.com", transport=httpx.MockTransport(handler)) as client:
        layer = client.layer("parcels", 0)
        pages = list(layer.pages(page_size=2))
        with pytest.raises(ValueError, match="positive integer"):
            list(layer.pages(page_size=0))

    assert [len(page.features) for page in pages] == [2, 2, 1]
    assert [f.id for page in pages for f in page.features] == [1, 2, 3, 4, 5]


@pytest.mark.anyio
async def test_async_source_verify_and_pages() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("returnCountOnly") == "true":
            return httpx.Response(200, json={"count": 3})
        return httpx.Response(
            200,
            json={
                "objectIdFieldName": "OBJECTID",
                "features": [{"attributes": {"OBJECTID": idx}} for idx in range(1, 4)],
            },
        )

    async with AsyncHonuaClient("https://gis.example.com", transport=httpx.MockTransport(handler)) as client:
        layer = client.layer("parcels", 0)
        verified = await layer.query(verify=True)
        pages = [page async for page in layer.pages(page_size=2)]

    assert verified.verification is not None
    assert verified.verification.complete is True
    assert [len(page.features) for page in pages] == [2, 1]


def test_parse_bbox_arg_and_cli_bbox_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert parse_bbox_arg("-122.5, 37.7, -122.3, 37.8") == "-122.5,37.7,-122.3,37.8"
    assert parse_bbox_arg("170, -10, -170, 10") == "170,-10,-170,10"
    with pytest.raises(ValueError, match="4 values"):
        parse_bbox_arg("-122.5,37.7")
    with pytest.raises(ValueError, match="finite"):
        parse_bbox_arg("-122.5,nan,-122.3,37.8")
    with pytest.raises(ValueError, match="lower bounds"):
        parse_bbox_arg("-122.5,38.0,-122.3,37.8")

    captured: list[dict[str, Any]] = []

    class _FakeClient:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> _FakeClient:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def query_features(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            captured.append({"args": args, "kwargs": kwargs})
            return {"type": "FeatureCollection", "features": []}

    monkeypatch.setattr("honua_sdk.cli.HonuaClient", _FakeClient)
    exit_code = cli_main(
        [
            "query",
            "--base-url",
            "https://gis.example.com",
            "--bbox",
            "-122.5,37.7,-122.3,37.8",
            "parcels",
            "0",
        ],
    )
    assert exit_code == 0
    assert json.loads(capsys.readouterr().out)["type"] == "FeatureCollection"
    extra = captured[0]["kwargs"]["extra_params"]
    assert extra["geometry"] == "-122.5,37.7,-122.3,37.8"
    assert extra["geometryType"] == "esriGeometryEnvelope"
    assert extra["inSR"] == 4326
