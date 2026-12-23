"""An export never damages the file it replaces, and an import never loses a field."""

from __future__ import annotations

import asyncio
import json
import socketserver
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_admin import (
    AsyncHonuaAdminClient,
    DatasetImportRequest,
    FileImportSource,
    HonuaAdminClient,
    LayerExportRequest,
    TransferPollOptions,
    UrlImportSource,
)
from honua_sdk.errors import HonuaError, HonuaTransportError

EARLIER = b"the earlier export"


def _call(mode: str, server: tuple[str, Any], call: Callable[[Any], Any]) -> Any:
    base_url, transport = server
    if mode == "sync":
        with HonuaAdminClient(base_url, api_key="key", transport=transport, max_retries=0) as client:
            return call(client)

    async def run() -> Any:
        async with AsyncHonuaAdminClient(base_url, api_key="key", transport=transport, max_retries=0) as client:
            return await call(client)

    return asyncio.run(run())


@pytest.fixture(params=["sync", "async"])
def mode(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def earlier_export(tmp_path: Path) -> Path:
    path = tmp_path / "roads.csv"
    path.write_bytes(EARLIER)
    path.chmod(0o640)
    return path


def _export(destination: Any) -> LayerExportRequest:
    return LayerExportRequest(service_name="roads", layer_index=0, format="csv", destination=destination)


class _HalfABody(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        while b"\r\n\r\n" not in self.request.recv(65536):
            pass
        self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/csv\r\nContent-Length: 100\r\n\r\nid,name\n1,Ma")


@pytest.fixture
def half_a_body_url() -> Iterator[str]:
    with socketserver.TCPServer(("127.0.0.1", 0), _HalfABody) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_address[1]}"
        server.shutdown()


def test_a_connection_cut_half_way_keeps_the_earlier_file(mode: str, earlier_export: Path, half_a_body_url: str) -> None:
    with pytest.raises(HonuaTransportError):
        _call(mode, (half_a_body_url, None), lambda client: client.export_layer(_export(earlier_export)))
    assert earlier_export.read_bytes() == EARLIER
    assert list(earlier_export.parent.iterdir()) == [earlier_export]


class _ShortBody(httpx.AsyncByteStream, httpx.SyncByteStream):
    def __iter__(self) -> Iterator[bytes]:
        yield b"half"

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b"half"


def test_a_body_shorter_than_declared_is_not_a_finished_export(mode: str, earlier_export: Path) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, headers={"Content-Length": "8"}, stream=_ShortBody())
    )
    with pytest.raises(HonuaTransportError, match="4 of 8 bytes"):
        _call(mode, ("https://example.test", transport), lambda client: client.export_layer(_export(earlier_export)))
    assert earlier_export.read_bytes() == EARLIER


def test_a_finished_export_replaces_the_file_and_keeps_its_mode(mode: str, earlier_export: Path) -> None:
    link = earlier_export.with_name("latest.csv")
    link.symlink_to(earlier_export)
    earlier_mode = earlier_export.stat().st_mode
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"new"))
    result = _call(mode, ("https://example.test", transport), lambda client: client.export_layer(_export(link)))
    assert result.destination == link and link.is_symlink()
    assert earlier_export.read_bytes() == b"new"
    assert earlier_export.stat().st_mode == earlier_mode
    assert sorted(earlier_export.parent.iterdir()) == [link, earlier_export]


def test_an_export_through_a_link_creates_the_folder_of_its_target(tmp_path: Path) -> None:
    link = tmp_path / "latest.csv"
    link.symlink_to(tmp_path / "exports" / "roads.csv")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"new"))
    _call("sync", ("https://example.test", transport), lambda client: client.export_layer(_export(link)))
    assert (tmp_path / "exports" / "roads.csv").read_bytes() == b"new"


def _finished_job(download_url: str | None, requested: list[str]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.raw_path.decode())
        if request.url.path.endswith("/export"):
            return httpx.Response(202, json={"operationId": "exp-1", "message": "queued", "totalFeatures": 1, "statusUrl": "/x"})
        if "/operations/" in request.url.path:
            return httpx.Response(200, json={"jobId": "exp-1", "status": 2, "downloadUrl": download_url})
        return httpx.Response(200, content=b"new")

    return httpx.MockTransport(handle)


def test_a_finished_export_without_a_download_address_is_an_error(mode: str, earlier_export: Path) -> None:
    poll = TransferPollOptions(poll_interval=0.0, timeout=5.0)
    with pytest.raises(HonuaError, match="download address"):
        _call(
            mode,
            ("https://example.test", _finished_job(None, [])),
            lambda client: client.export_layer(_export(earlier_export), poll=poll),
        )
    assert earlier_export.read_bytes() == EARLIER


@pytest.mark.parametrize("address", ["/files/a%20b.csv?sig=a%2Fb", "/gis/files/a%20b.csv?sig=a%2Fb", "files/a%20b.csv?sig=a%2Fb"])
def test_a_relative_download_address_keeps_the_base_path(mode: str, address: str) -> None:
    requested: list[str] = []
    poll = TransferPollOptions(poll_interval=0.0, timeout=5.0)
    result = _call(
        mode,
        ("https://example.test/gis/", _finished_job(address, requested)),
        lambda client: client.export_layer(_export(None), poll=poll),
    )
    assert result.content == b"new"
    assert requested[-1] == "/gis/files/a%20b.csv?sig=a%2Fb"


SERVER_IMPORT_FIELDS = {
    "TableName", "TargetSchema", "UploadId", "SourceSrid", "SourceLayer", "TargetSrid", "DatumTransformationWkid",
    "DatumTransformationName", "CoordinateEpoch", "LoadMode", "ForceBackground", "TrackProgress",
}  # fmt: skip
URL_IMPORT_FIELDS = SERVER_IMPORT_FIELDS - {"UploadId", "SourceLayer"} | {"SourceUrl", "FileName"}


class _ImportServer:
    """Reads one layer of a two-layer file, and refuses fields it does not know."""

    LAYERS = ("roads", "parcels")

    def __init__(self) -> None:
        self.received: list[dict[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/upload-url"):
            fields = {name[0].upper() + name[1:]: value for name, value in json.loads(request.content).items()}
            unknown = fields.keys() - URL_IMPORT_FIELDS
        else:
            parts = request.content.split(b'form-data; name="')[1:]
            named = [part.decode().split('"', 1) for part in parts]
            fields = {name: rest.split("\r\n\r\n", 1)[1].split("\r\n", 1)[0] for name, rest in named if name != "file"}
            unknown = fields.keys() - SERVER_IMPORT_FIELDS
        if unknown:
            return httpx.Response(400, json={"detail": f"Unknown fields {sorted(unknown)}"})
        self.received.append(fields)
        layer = fields.get("SourceLayer", self.LAYERS[0])
        return httpx.Response(200, json={"success": True, "tableName": layer, "format": "GeoPackage", "featureCount": 1})


def _import(source: Any, **fields: Any) -> DatasetImportRequest:
    return DatasetImportRequest(
        source=source,
        table_name="loaded",
        target_schema="ops",
        source_srid=4326,
        target_srid=3857,
        datum_transformation_wkid=1188,
        datum_transformation_name="shift",
        coordinate_epoch=2025.0,
        overwrite_existing=True,
        force_background=True,
        track_progress=True,
        **fields,
    )


def test_a_file_import_sends_every_field_and_loads_the_named_layer(mode: str) -> None:
    server = _ImportServer()
    request = _import(FileImportSource(b"data", filename="two.gpkg"), source_layer="parcels", upload_id="up-1")
    outcome = _call(mode, ("https://example.test", httpx.MockTransport(server)), lambda client: client.import_dataset(request))
    assert outcome.receipt.table_name == "parcels"
    assert server.received[0].keys() == SERVER_IMPORT_FIELDS
    assert server.received[0]["LoadMode"] == "Replace"


def test_a_url_import_sends_every_field_the_server_takes_and_refuses_the_rest(mode: str) -> None:
    server = _ImportServer()
    source = UrlImportSource("https://files.example/two.gpkg", filename="two.gpkg")

    def run(request: DatasetImportRequest) -> Any:
        return _call(mode, ("https://example.test", httpx.MockTransport(server)), lambda client: client.import_dataset(request))

    for unsupported in ("source_layer", "upload_id"):
        with pytest.raises(ValueError, match=unsupported):
            run(_import(source, **{unsupported: "parcels"}))
    assert server.received == []

    assert run(_import(source)).succeeded
    assert server.received[0].keys() == URL_IMPORT_FIELDS
