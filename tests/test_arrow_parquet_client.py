"""Tests for Arrow IPC (f=arrow) and GeoParquet (f=parquet) client queries and decoding."""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

from honua_sdk import (
    AsyncHonuaClient,
    HonuaClient,
    HonuaError,
    HonuaHttpError,
    ServiceAddress,
)
from honua_sdk._endpoints import (
    build_columnar_query_request,
    build_query_features_request,
    check_binary_response_for_error,
    validate_columnar_options,
)
from honua_sdk.arrow import decode_arrow_ipc, decode_parquet, ensure_pyarrow

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "columnar"
ARROW_FIXTURE = FIXTURES_DIR / "parcels_4326.arrows"
PARQUET_3857_FIXTURE = FIXTURES_DIR / "parcels_3857.parquet"
PARQUET_CRS84_FIXTURE = FIXTURES_DIR / "points_crs84.parquet"


def test_build_columnar_query_request_arrow_defaults_and_options() -> None:
    prep = build_columnar_query_request(
        "parcels",
        0,
        options={
            "response_format": "arrow",
            "where": "assessed_value > 100000",
            "out_fields": ["objectid", "parcel_id"],
            "return_geometry": False,
            "out_sr": 3857,
            "extra_params": {"resultRecordCount": 25, "f": "json"},
        },
    )
    assert prep.method == "GET"
    assert prep.path == "/rest/services/parcels/FeatureServer/0/query"
    assert prep.params == {
        "where": "assessed_value > 100000",
        "outFields": "objectid,parcel_id",
        "returnGeometry": "false",
        "outSR": "3857",
        "resultRecordCount": 25,
        "f": "arrow",
    }
    assert prep.headers == {"Accept": "application/vnd.apache.arrow.stream"}


def test_build_columnar_query_request_parquet_with_folder_service_address() -> None:
    addr = ServiceAddress("/rest/services/Warehouse/Parcels/FeatureServer")
    prep = build_columnar_query_request(
        addr,
        2,
        options={"response_format": "parquet", "base_url": "https://honua.example"},
    )
    assert prep.path == "https://honua.example/rest/services/Warehouse/Parcels/FeatureServer/2/query"
    assert prep.params == {
        "where": "1=1",
        "outFields": "*",
        "returnGeometry": "true",
        "f": "parquet",
    }
    assert prep.headers == {"Accept": "application/vnd.apache.parquet"}


def test_build_columnar_query_request_shares_base_feature_query_encoding() -> None:
    addr = ServiceAddress("/rest/services/Warehouse/Parcels/FeatureServer")
    base = build_query_features_request(
        addr,
        1,
        base_url="https://honua.example",
        where="status = 'active'",
        out_fields=("objectid", "name"),
        return_geometry=False,
        extra_params={"resultOffset": 10, "outSR": "4326"},
    )
    columnar = build_columnar_query_request(
        addr,
        1,
        options={
            "response_format": "arrow",
            "base_url": "https://honua.example",
            "where": "status = 'active'",
            "out_fields": ("objectid", "name"),
            "return_geometry": False,
            "out_sr": 3857,
            "extra_params": {"resultOffset": 10, "outSR": "4326", "f": "json"},
        },
    )
    assert columnar.method == base.method
    assert columnar.path == base.path
    assert columnar.params == {**(base.params or {}), "f": "arrow"}
    assert columnar.headers == {"Accept": "application/vnd.apache.arrow.stream"}


def test_validate_columnar_options_rejects_unknown_kwargs() -> None:
    validate_columnar_options({"out_fields": "*", "out_sr": 4326}, response_format="arrow")
    validate_columnar_options({"as_table": False}, response_format="parquet")

    with pytest.raises(TypeError, match="query_arrow\\(\\) got an unexpected keyword argument 'as_table'"):
        validate_columnar_options({"as_table": False}, response_format="arrow")

    with pytest.raises(TypeError, match="query_parquet\\(\\) got an unexpected keyword argument 'bogus'"):
        validate_columnar_options({"bogus": 1}, response_format="parquet")


def test_check_binary_response_for_error_detects_geoservices_envelope() -> None:
    error_response = httpx.Response(
        200,
        headers={"content-type": "application/json"},
        json={"error": {"code": 400, "message": "Invalid where clause"}},
    )
    with pytest.raises(HonuaHttpError) as exc_info:
        check_binary_response_for_error(error_response)
    assert exc_info.value.status_code == 400
    assert "Invalid where clause" in str(exc_info.value)

    check_binary_response_for_error(httpx.Response(200, content=b""))
    check_binary_response_for_error(
        httpx.Response(200, content=b"PAR1\x00\x01", headers={"content-type": "application/vnd.apache.parquet"})
    )
    check_binary_response_for_error(httpx.Response(200, content=b"{not-json"))


def test_missing_pyarrow_raises_clear_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    monkeypatch.setitem(sys.modules, "pyarrow.ipc", None)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)

    with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
        ensure_pyarrow()
    with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
        decode_arrow_ipc(b"dummy")
    with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
        decode_parquet(b"dummy")

    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=b"")

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
            client.query_arrow("parcels", 0)
        with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
            client.query_parquet("parcels", 0)
    assert not called


@pytest.mark.anyio
async def test_async_missing_pyarrow_raises_clear_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    monkeypatch.setitem(sys.modules, "pyarrow.ipc", None)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)

    called = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, content=b"")

    async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
            await client.query_arrow("parcels", 0)
        with pytest.raises(ImportError, match=r"honua-sdk\[arrow\]"):
            await client.query_parquet("parcels", 0)
    assert not called


def test_sync_query_parquet_raw_bytes_does_not_require_pyarrow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)
    payload = PARQUET_3857_FIXTURE.read_bytes()
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, content=payload, headers={"content-type": "application/vnd.apache.parquet"})

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        raw = client.query_parquet("parcels", 0, where="1=1", as_table=False)

    assert raw == payload
    assert captured[0].url.params["f"] == "parquet"
    assert captured[0].headers["accept"] == "application/vnd.apache.parquet"


@pytest.mark.anyio
async def test_async_query_parquet_raw_bytes_does_not_require_pyarrow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", None)
    payload = PARQUET_CRS84_FIXTURE.read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["f"] == "parquet"
        return httpx.Response(200, content=payload, headers={"content-type": "application/vnd.apache.parquet"})

    async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        raw = await client.query_parquet("points", 0, as_table=False)
    assert raw == payload


def test_client_columnar_dispatch_with_stubbed_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Covers client.py / async_client.py decode branches even in CI without pyarrow."""
    import honua_sdk.arrow as arrow_mod

    monkeypatch.setattr(arrow_mod, "ensure_pyarrow", lambda: object())
    monkeypatch.setattr(arrow_mod, "decode_arrow_ipc", lambda data: {"decoded_arrow": len(data)})
    monkeypatch.setattr(arrow_mod, "decode_parquet", lambda data: {"decoded_parquet": len(data)})

    def handler(request: httpx.Request) -> httpx.Response:
        body = b"ARROW_BYTES" if request.url.params["f"] == "arrow" else b"PARQ_BYTES"
        return httpx.Response(200, content=body)

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        assert client.query_arrow("parcels", 0) == {"decoded_arrow": 11}
        assert client.query_parquet("parcels", 0) == {"decoded_parquet": 10}


@pytest.mark.anyio
async def test_async_client_columnar_dispatch_with_stubbed_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    import honua_sdk.arrow as arrow_mod

    monkeypatch.setattr(arrow_mod, "ensure_pyarrow", lambda: object())
    monkeypatch.setattr(arrow_mod, "decode_arrow_ipc", lambda data: {"decoded_arrow": len(data)})
    monkeypatch.setattr(arrow_mod, "decode_parquet", lambda data: {"decoded_parquet": len(data)})

    def handler(request: httpx.Request) -> httpx.Response:
        body = b"ARROW_BYTES" if request.url.params["f"] == "arrow" else b"PARQ_BYTES"
        return httpx.Response(200, content=body)

    async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        assert await client.query_arrow("parcels", 0) == {"decoded_arrow": 11}
        assert await client.query_parquet("parcels", 0) == {"decoded_parquet": 10}


def test_query_arrow_raises_on_geoservices_error_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    import honua_sdk.arrow as arrow_mod

    monkeypatch.setattr(arrow_mod, "ensure_pyarrow", lambda: object())

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"error": {"code": 400, "message": "Unsupported output SRID"}},
        )

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaHttpError, match="Unsupported output SRID"):
            client.query_arrow("parcels", 0, out_sr=999999)


def test_decode_arrow_ipc_stream_and_file_and_empty() -> None:
    pa = pytest.importorskip("pyarrow")
    pa_ipc = pytest.importorskip("pyarrow.ipc")

    table = decode_arrow_ipc(ARROW_FIXTURE.read_bytes())
    assert isinstance(table, pa.Table)
    assert table.num_rows == 3
    assert table.column_names == ["objectid", "parcel_id", "assessed_value", "geometry"]
    assert table.schema.field("geometry").metadata[b"ARROW:extension:name"] == b"geoarrow.wkb"

    sink = pa.BufferOutputStream()
    with pa_ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table)
    assert decode_arrow_ipc(sink.getvalue().to_pybytes()).equals(table)

    with pytest.raises(HonuaError, match="empty Arrow IPC"):
        decode_arrow_ipc(b"")


def test_decode_parquet_fixtures_and_empty() -> None:
    pa = pytest.importorskip("pyarrow")

    t_3857 = decode_parquet(PARQUET_3857_FIXTURE.read_bytes())
    assert isinstance(t_3857, pa.Table)
    assert t_3857.column("parcel_id").to_pylist() == ["HI-3857"]

    t_crs84 = decode_parquet(PARQUET_CRS84_FIXTURE.read_bytes())
    assert t_crs84.column("name").to_pylist() == ["Honolulu", "Hilo"]

    with pytest.raises(HonuaError, match="empty GeoParquet"):
        decode_parquet(b"")


def test_sync_client_query_arrow_and_parquet_fixtures() -> None:
    pa = pytest.importorskip("pyarrow")
    arrow_bytes = ARROW_FIXTURE.read_bytes()
    parquet_bytes = PARQUET_3857_FIXTURE.read_bytes()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("f") == "arrow":
            return httpx.Response(200, content=arrow_bytes, headers={"content-type": "application/vnd.apache.arrow.stream"})
        return httpx.Response(200, content=parquet_bytes, headers={"content-type": "application/vnd.apache.parquet"})

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        arrow_table = client.query_arrow(
            "parcels",
            0,
            where="assessed_value > 100000",
            out_fields=["objectid", "parcel_id", "assessed_value"],
            out_sr=4326,
            extra_headers={"X-Trace": "arrow-1"},
        )
        parquet_table = client.query_parquet("parcels", 0, where="1=1", out_sr=3857)
        parquet_raw = client.query_parquet("parcels", 0, where="1=1", as_table=False)

    assert isinstance(arrow_table, pa.Table)
    assert arrow_table.num_rows == 3
    assert "geometry" in arrow_table.column_names
    assert isinstance(parquet_table, pa.Table)
    assert parquet_table.num_rows == 1
    assert parquet_raw == parquet_bytes
    assert requests[0].url.params["f"] == "arrow"
    assert requests[0].url.params["outFields"] == "objectid,parcel_id,assessed_value"
    assert requests[0].headers["x-trace"] == "arrow-1"
    assert requests[1].url.params["f"] == "parquet"


@pytest.mark.anyio
async def test_async_client_query_arrow_and_parquet_fixtures() -> None:
    pa = pytest.importorskip("pyarrow")
    arrow_bytes = ARROW_FIXTURE.read_bytes()
    parquet_bytes = PARQUET_CRS84_FIXTURE.read_bytes()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("f") == "arrow":
            return httpx.Response(200, content=arrow_bytes, headers={"content-type": "application/vnd.apache.arrow.stream"})
        return httpx.Response(200, content=parquet_bytes, headers={"content-type": "application/vnd.apache.parquet"})

    async with AsyncHonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        arrow_table = await client.query_arrow("parcels", 0, where="1=1")
        parquet_table = await client.query_parquet("points", 0, where="1=1")

    assert isinstance(arrow_table, pa.Table)
    assert arrow_table.num_rows == 3
    assert isinstance(parquet_table, pa.Table)
    assert parquet_table.num_rows == 2


def test_columnar_query_enforces_max_response_bytes() -> None:
    from honua_sdk.errors import HonuaError

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"X" * 128,
            headers={"content-type": "application/vnd.apache.parquet"},
        )

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaError, match="exceeded 32-byte limit"):
            client.query_parquet("points", 0, as_table=False, max_response_bytes=32)
        with pytest.raises(ValueError, match="positive integer"):
            client.query_parquet("points", 0, as_table=False, max_response_bytes=0)


def test_columnar_streamed_http200_geoservices_error_recovers_via_retry() -> None:
    attempts = 0

    class _JsonErrStream(httpx.SyncByteStream):
        def __iter__(self) -> object:
            yield b'{"error":{"code":429,"message":"busy","retryAfterSeconds":0}}'

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(200, headers={"content-type": "application/json"}, stream=_JsonErrStream())
        return httpx.Response(200, content=b"PAR1", headers={"content-type": "application/vnd.apache.parquet"})

    with HonuaClient("https://honua.example", transport=httpx.MockTransport(handler), max_retries=1) as client:
        assert client.query_parquet("points", 0, as_table=False) == b"PAR1"
    assert attempts == 2
