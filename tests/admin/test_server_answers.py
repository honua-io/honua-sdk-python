"""The administration client reports failures and unknown values as the server states them."""

from __future__ import annotations

import inspect
import json
from dataclasses import MISSING, fields
from email import message_from_bytes
from io import BytesIO
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, DatasetImportRequest, FileImportSource, HonuaAdminClient
from honua_admin import _models as models
from honua_admin.cli import main as admin_main
from honua_admin.raw import RawRequest
from honua_sdk import HonuaHttpError
from honua_sdk.cli import main as sdk_main

pytestmark = pytest.mark.anyio

_CONNECTION_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"


@pytest.fixture(params=[HonuaAdminClient, AsyncHonuaAdminClient])
def client_type(request: pytest.FixtureRequest) -> Any:
    return request.param


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


def _client(client_type: Any, handler: Any) -> Any:
    return client_type("https://gis.example.test", transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(
    "answer",
    [
        {"json": {"success": False, "message": "connection is in use by 3 layers"}},
        {"json": {"error": {"code": 498, "message": "Invalid token"}}},
        {"html": "<!DOCTYPE html><html><body>Sign in</body></html>"},
    ],
)
@pytest.mark.parametrize(
    "write",
    [
        lambda client: client.connections.delete(_CONNECTION_ID),
        lambda client: client.styles.update("roads", {"version": 8}),
    ],
)
async def test_a_write_that_failed_inside_a_success_status_is_raised(client_type: Any, write: Any, answer: Any) -> None:
    client = _client(client_type, lambda _: httpx.Response(200, **answer))

    with pytest.raises(HonuaHttpError):
        await _finish(write(client))


@pytest.mark.parametrize("total", [{}, {"total": None}])
async def test_every_service_is_listed_when_the_server_gives_no_total(client_type: Any, total: dict[str, Any]) -> None:
    def server(request: httpx.Request) -> httpx.Response:
        page, size = int(request.url.params["page"]), int(request.url.params["pageSize"])
        names = [f"service-{number}" for number in range(250)][(page - 1) * size : page * size]
        items = [{"serviceName": name, "layerCount": 1, "enabledProtocols": []} for name in names]
        return httpx.Response(200, json={"data": {"items": items, "page": page, "pageSize": size, **total}})

    client = _client(client_type, server)

    assert len(await _finish(client.list_services())) == 250
    assert (await _finish(client.services.list_page())).total is None


async def test_nulls_that_the_server_leaves_out_are_none(client_type: Any) -> None:
    layer = {
        "storageLayerId": 1, "layerName": "roads", "schema": "public", "table": "roads", "fieldCount": 2, "enabled": True,
    }
    client = _client(client_type, lambda _: httpx.Response(200, json={"data": {"items": [layer], "total": 1}}))

    (listed,) = await _finish(client.list_layers(_CONNECTION_ID))

    assert (listed.layer_name, listed.description, listed.srid) == ("roads", None, None)


async def test_a_required_value_that_is_missing_is_still_an_error(client_type: Any) -> None:
    client = _client(client_type, lambda _: httpx.Response(200, json={"data": {"items": [{"layerCount": 1}], "total": 1}}))

    with pytest.raises(HonuaHttpError, match="service_name"):
        await _finish(client.list_services())


async def test_a_null_list_of_a_finished_import_is_empty(client_type: Any) -> None:
    source = FileImportSource(b"{}", filename="roads.geojson")
    result = {"success": True, "tableName": "roads", "format": "GeoJson", "warnings": None, "validationErrors": None}
    client = _client(client_type, lambda _: httpx.Response(200, json=result))

    outcome = await _finish(client.import_dataset(DatasetImportRequest(source=source, table_name="roads")))

    assert (outcome.status, outcome.warnings, outcome.validation_errors) == ("completed", (), ())
    assert outcome.result.warnings == []


async def test_an_explicit_setting_wins_in_every_spelling(client_type: Any) -> None:
    sent: list[dict[str, Any]] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"data": {"serviceName": "roads"}})

    client = _client(client_type, server)
    for spelling in ("maxImageWidth", "max_image_width"):
        await _finish(
            client.services.update_mapserver_settings(
                "roads", max_image_width=100, extra_settings={spelling: 9999, "newSetting": 1}
            )
        )

    assert sent == [{"maxImageWidth": 100, "newSetting": 1}] * 2


@pytest.mark.parametrize("argument", ["body", "data"])
async def test_a_multipart_body_keeps_its_files(client_type: Any, argument: str) -> None:
    requests: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": {}})

    values = {"TableName": "roads", "Replace": True, "file": b"\x00abc", "photo": ("a.png", BytesIO(b"png"), "image/png")}
    call = RawRequest(content_type="multipart/form-data", **{argument: values})
    await _finish(_client(client_type, server).raw.call("importFormXlsForm", call))

    content_type = requests[0].headers["Content-Type"].encode()
    parts = message_from_bytes(b"Content-Type: " + content_type + b"\r\n\r\n" + requests[0].content).get_payload()
    received = {part.get_param("name", header="content-disposition"): part for part in parts}
    assert {name: part.get_payload(decode=True) for name, part in received.items()} == {
        "TableName": b"roads", "Replace": b"true", "file": b"\x00abc", "photo": b"png",
    }
    assert [received[name].get_filename() for name in ("TableName", "file", "photo")] == [None, "file", "a.png"]


@pytest.mark.parametrize("arguments", [["layer", "list", ""], ["layer", "list", ".."], ["datasource", "test", ""]])
def test_an_unusable_identifier_is_a_usage_error(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    for main in (admin_main, sdk_main):
        assert main([*arguments, "--base-url", "https://gis.example.test"]) == 2
        assert "error:" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (models.TableDiscoveryResponse, "tables"),
        (models.TableInfo, "columns"),
        (models.ManifestApplyResult, "entries"),
        (models.MetadataManifest, "resources"),
        (models.MetadataManifest, "drifted_resources"),
        (models.AdminCompatibilityMetadata, "metadata_schemas"),
        (models.ServiceSettingsResponse, "enabled_protocols"),
        (models.ServiceSettingsResponse, "available_protocols"),
        (models.AccessPolicyResponse, "allowed_write_roles"),
    ],
)
def test_a_null_list_of_a_model_is_empty(model: Any, field: str) -> None:
    required = {item.name: None for item in fields(model) if item.default is MISSING and item.default_factory is MISSING}

    assert getattr(model.from_dict({**required, field: None}), field) == []
