"""Tests for GP artifact origins, signed downloads, spilled streams, and error cases."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import FailureKind, HonuaAuthError, HonuaError, HonuaHttpError, HonuaTransportError
from honua_sdk.geoprocessing import (
    CommittedSinkReceipt,
    ExecutionOptions,
    GeoprocessingJobError,
    LayerDestination,
    LayerReference,
    WaitOptions,
    encode_geojson_data_uri,
    StorageLayerId,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _status(job_id: str, status: str, process_id: str = "sink.honua-layer") -> dict[str, Any]:
    return {"jobID": job_id, "status": status, "processID": process_id, "type": "process"}


def test_approved_signed_artifact_fetches_without_credentials_and_refuses_redirects() -> None:
    seen_headers: list[dict[str, str]] = []
    fc = {"type": "FeatureCollection", "features": []}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path == "/signed/good.geojson":
            return httpx.Response(200, json=fc)
        if request.url.path == "/signed/redirect":
            return httpx.Response(302, headers={"Location": "https://other.example/steal"})
        if request.url.path == "/signed/fail":
            return httpx.Response(404, json={"title": "gone", "status": 404})
        raise httpx.RemoteProtocolError("broken pipe", request=request)

    with HonuaClient(
        "https://api.example.test", api_key="top-secret-key", transport=httpx.MockTransport(handler)
    ) as client:
        gp = client.geoprocessing().with_approved_artifact_origins(["https://artifacts.example.test"])
        assert (
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://artifacts.example.test/signed/good.geojson?sig=abc"}}
            )
            == fc
        )
        lower_keys = {k.lower() for k in seen_headers[0]}
        assert "x-api-key" not in lower_keys and "authorization" not in lower_keys

        with pytest.raises(HonuaError, match="Refusing redirect"):
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://artifacts.example.test/signed/redirect"}}
            )
        with pytest.raises(HonuaHttpError) as signed_404:
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://artifacts.example.test/signed/fail"}}
            )
        assert signed_404.value.status_code == 404
        with pytest.raises(HonuaTransportError):
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://artifacts.example.test/signed/drop"}}
            )
        with pytest.raises(HonuaError, match="outside the client's configured origin"):
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://untrusted.example.test/good.geojson"}}
            )
        with pytest.raises(ValueError, match="must use https://"):
            gp.with_approved_artifact_origins(["http://artifacts.example.test"])
        with pytest.raises(ValueError, match="scheme and host"):
            gp.with_approved_artifact_origins(["not-a-url"])


@pytest.mark.anyio
async def test_async_approved_signed_artifact_and_spilled_stream_refusal() -> None:
    seen_headers: list[dict[str, str]] = []
    fc = {"type": "FeatureCollection", "features": []}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.url.path == "/signed/drop":
            raise httpx.RemoteProtocolError("eof", request=request)
        return httpx.Response(200, json=fc)

    async with AsyncHonuaClient(
        "https://api.example.test", api_key="top-secret-key", transport=httpx.MockTransport(handler)
    ) as client:
        gp = client.geoprocessing().with_approved_artifact_origins(["https://artifacts.example.test"])
        assert (
            await gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://artifacts.example.test/out.geojson?sig=1"}}
            )
            == fc
        )
        assert "x-api-key" not in {k.lower() for k in seen_headers[0]}
        with pytest.raises(HonuaTransportError):
            await gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://artifacts.example.test/signed/drop"}}
            )
        spilled = {
            "out": {
                "kind": "FeatureLayer",
                "href": "honua-feature-stream:v1;ndjson;path=/srv/streams/1.ndjson;count=99;bytes=2000000",
            }
        }
        with pytest.raises(HonuaError, match="spilled feature stream"):
            await gp.result_feature_collection(spilled)


@pytest.mark.usefixtures("catalog_sink_offered")
def test_zero_feature_expired_missing_corrupt_and_forbidden_results() -> None:
    empty_fc = {"type": "FeatureCollection", "features": []}
    empty_results = {"out": {"kind": "FeatureLayer", "href": encode_geojson_data_uri(empty_fc)}}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/artifacts/expired":
            return httpx.Response(
                410,
                headers={"X-Correlation-ID": "corr-exp"},
                json={"title": "Artifact expired", "status": 410, "code": "artifact_expired"},
            )
        if path == "/artifacts/missing":
            return httpx.Response(404, json={"title": "Not found", "status": 404})
        if path == "/artifacts/corrupt":
            return httpx.Response(200, content=b'{"type":"FeatureCollection","features":[truncated')
        if request.method == "POST" and path.endswith("/sink.honua-layer/execution"):
            return httpx.Response(
                403,
                headers={"X-Correlation-ID": "corr-forb"},
                json={"title": "Forbidden", "status": 403, "code": "destination_forbidden"},
            )
        raise AssertionError(f"unexpected {request.method} {path}")

    with HonuaClient("https://api.example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        assert gp.result_feature_collection(empty_results) == empty_fc

        with pytest.raises(HonuaHttpError) as exp:
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://api.example.test/artifacts/expired"}}
            )
        assert exp.value.status_code == 410 and exp.value.receipt.code == "artifact_expired"

        with pytest.raises(HonuaHttpError) as miss:
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://api.example.test/artifacts/missing"}}
            )
        assert miss.value.receipt.kind is FailureKind.NOT_FOUND

        with pytest.raises(HonuaError, match="not valid JSON"):
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "https://api.example.test/artifacts/corrupt"}}
            )
        with pytest.raises(HonuaError, match="not valid base64"):
            gp.result_feature_collection(
                {"out": {"kind": "FeatureLayer", "href": "data:application/geo+json;base64,!!!"}}
            )
        with pytest.raises(HonuaError, match="protocol-relative"):
            gp.result_feature_collection({"out": {"kind": "FeatureLayer", "href": "//evil.test/x"}})
        with pytest.raises(HonuaAuthError) as forb:
            gp.persist_layer(
                LayerReference.from_geojson(empty_fc),
                LayerDestination(layer="restricted_layer", target_srid=3857),
            )
        assert forb.value.receipt.kind is FailureKind.AUTHORIZATION and forb.value.receipt.code == "destination_forbidden"


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog_sink_offered")
async def test_sink_receipt_remote_fetch_and_sync_failed_sink() -> None:
    receipt_payload = {"processId": "sink.honua-layer", "committed": True, "featuresWritten": 1}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json=_status("job-fail", "accepted"))
        if request.url.path == "/artifacts/receipt.json":
            return httpx.Response(200, json=receipt_payload)
        if request.url.path == "/artifacts/list.json":
            return httpx.Response(200, json=[1, 2, 3])
        return httpx.Response(200, json=_status("job-fail", "failed"))

    dest = LayerDestination(layer="restricted_tbl", target_srid=3857)
    with HonuaClient("https://api.example.test", transport=httpx.MockTransport(handler)) as client:
        gp = client.geoprocessing()
        assert gp.result_committed_sink({"out": {"value": receipt_payload}}).committed is True
        assert gp.result_committed_sink(receipt_payload).committed is True
        assert gp.result_committed_sink(
            {"out": {"kind": "Table", "href": "https://api.example.test/artifacts/receipt.json"}}
        ).committed
        consumed_sync = gp.consume_result(
            {"out": {"kind": "FeatureLayer", "href": "https://api.example.test/artifacts/receipt.json"}}
        )
        assert isinstance(consumed_sync, CommittedSinkReceipt) and consumed_sync.features_written == 1
        with pytest.raises(HonuaError, match="FeatureCollection"):
            gp.consume_result(
                {"out": {"kind": "FeatureLayer", "href": "https://api.example.test/artifacts/list.json"}}
            )
        with pytest.raises(HonuaError, match="committed sink receipt"):
            gp.result_committed_sink(
                {"out": {"kind": "Table", "href": "https://api.example.test/artifacts/list.json"}}
            )
        with pytest.raises(ValueError, match="requires an inlineGeoJson"):
            gp.submit_persist_layer(LayerReference.from_catalog_layer(StorageLayerId(5)), dest)
        with pytest.raises(GeoprocessingJobError):
            gp.persist_layer(
                LayerReference.from_geojson({"type": "FeatureCollection", "features": []}),
                dest,
                ExecutionOptions(wait=WaitOptions(poll_interval=0.0, timeout=5.0)),
            )

    async with AsyncHonuaClient("https://api.example.test", transport=httpx.MockTransport(handler)) as aclient:
        agp = aclient.geoprocessing()
        assert (
            await agp.result_committed_sink(
                {"out": {"kind": "Table", "href": "https://api.example.test/artifacts/receipt.json"}}
            )
        ).committed
        consumed_async = await agp.consume_result(
            {"out": {"kind": "FeatureLayer", "href": "https://api.example.test/artifacts/receipt.json"}}
        )
        assert isinstance(consumed_async, CommittedSinkReceipt) and consumed_async.features_written == 1
        with pytest.raises(HonuaError, match="FeatureCollection"):
            await agp.consume_result(
                {"out": {"kind": "FeatureLayer", "href": "https://api.example.test/artifacts/list.json"}}
            )
        with pytest.raises(HonuaError, match="committed sink receipt"):
            await agp.result_committed_sink(
                {"out": {"kind": "Table", "href": "https://api.example.test/artifacts/list.json"}}
            )


def test_artifact_fetch_options_enforces_max_bytes() -> None:
    from honua_sdk._geoprocessing_lifecycle import ArtifactFetchOptions, fetch_result_href_sync

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"A" * 256)

    with HonuaClient("https://api.example.test", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(HonuaError, match="exceeded 64-byte limit"):
            fetch_result_href_sync(client, "/artifacts/big.bin", ArtifactFetchOptions(max_bytes=64))
        assert len(fetch_result_href_sync(client, "/artifacts/big.bin", ArtifactFetchOptions(max_bytes=256))) == 256
