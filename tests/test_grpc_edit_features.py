"""gRPC edits carry no spatial reference, so features must already be in the layer's own."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

pytest.importorskip("grpc")

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaInvalidFeatureError
from honua_sdk.grpc import ApplyEditsRequest, ApplyEditsResponse, EditResult, QueryFeaturesResponse, SpatialReference
from honua_sdk.models import FeatureSet, QueryFeature

pytestmark = pytest.mark.anyio

_GEOJSON = {"type": "Feature", "id": 3, "properties": {"name": "a"}, "geometry": {"type": "Point", "coordinates": [1.0, 2.0]}}


class _Grpc:
    def __init__(self, wkid: int) -> None:
        self.wkid = wkid
        self.edits: list[ApplyEditsRequest] = []
        self.schema_reads = 0

    def _schema(self) -> QueryFeaturesResponse:
        self.schema_reads += 1
        return QueryFeaturesResponse(spatial_reference=SpatialReference(wkid=self.wkid))

    def _apply(self, request: ApplyEditsRequest) -> ApplyEditsResponse:
        self.edits.append(request)
        return ApplyEditsResponse(add_results=(EditResult(object_id=1, success=True),))


class _SyncGrpc(_Grpc):
    def __enter__(self) -> _SyncGrpc:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def query_features(self, request: Any) -> QueryFeaturesResponse:
        return self._schema()

    def apply_edits(self, request: ApplyEditsRequest) -> ApplyEditsResponse:
        return self._apply(request)


class _AsyncGrpc(_Grpc):
    async def __aenter__(self) -> _AsyncGrpc:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def query_features(self, request: Any) -> QueryFeaturesResponse:
        return self._schema()

    async def apply_edits(self, request: ApplyEditsRequest) -> ApplyEditsResponse:
        return self._apply(request)


def _http() -> httpx.MockTransport:
    return httpx.MockTransport(lambda request: httpx.Response(500))


async def test_geojson_is_written_only_to_a_layer_in_the_same_reference(monkeypatch: pytest.MonkeyPatch) -> None:
    for wkid in (4326, 3857):
        sync_grpc, async_grpc = _SyncGrpc(wkid), _AsyncGrpc(wkid)
        monkeypatch.setattr(HonuaClient, "grpc", lambda self, _grpc=sync_grpc, **kw: _grpc)
        monkeypatch.setattr(AsyncHonuaClient, "grpc", lambda self, _grpc=async_grpc, **kw: _grpc)
        with HonuaClient("https://example.test", transport=_http()) as client:
            source = client.layer("parcels", 0, protocol="grpc")
            async with AsyncHonuaClient("https://example.test", transport=_http()) as async_client:
                async_source = async_client.layer("parcels", 0, protocol="grpc")
                if wkid == 4326:
                    source.apply_edits(updates=[_GEOJSON])
                    await async_source.apply_edits(updates=[_GEOJSON])
                else:
                    with pytest.raises(HonuaInvalidFeatureError, match="4326"):
                        source.apply_edits(updates=[_GEOJSON])
                    with pytest.raises(HonuaInvalidFeatureError, match="4326"):
                        await async_source.apply_edits(updates=[_GEOJSON])
        for grpc in (sync_grpc, async_grpc):
            sent = [(item.id, item.attributes, item.geometry) for edit in grpc.edits for item in edit.updates]
            assert sent == ([(3, {"name": "a"}, {"x": 1.0, "y": 2.0})] if wkid == 4326 else [])


def test_an_update_is_named_by_the_object_id_field_of_its_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    grpc = _SyncGrpc(4326)
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: grpc)
    read = FeatureSet.from_dict({"objectIdFieldName": "station_id", "features": [{"attributes": {"station_id": 5}}]})
    with HonuaClient("https://example.test", transport=_http()) as client:
        client.layer("parcels", 0, protocol="grpc").apply_edits(updates=read.features)
    assert [item.id for item in grpc.edits[0].updates] == [5]


def test_a_reference_that_cannot_be_compared_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    grpc = _SyncGrpc(4326)
    monkeypatch.setattr(grpc, "query_features", lambda request: QueryFeaturesResponse())
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: grpc)
    geometry = {"x": 1, "y": 2, "spatialReference": {"wkt": "PROJCS[...]"}}
    with HonuaClient("https://example.test", transport=_http()) as client:
        with pytest.raises(HonuaInvalidFeatureError):
            client.layer("parcels", 0, protocol="grpc").apply_edits(adds=[{"attributes": {}, "geometry": geometry}])
        with pytest.raises(HonuaInvalidFeatureError, match="object ID"):
            client.layer("parcels", 0, protocol="grpc").apply_edits(updates=[{"attributes": {"OBJECTID": "a"}}])
    assert grpc.edits == []


def test_layer_coordinates_need_no_schema_read(monkeypatch: pytest.MonkeyPatch) -> None:
    grpc = _SyncGrpc(3857)
    monkeypatch.setattr(HonuaClient, "grpc", lambda self, **kw: grpc)
    read = QueryFeature(id=8, properties={"name": "b"}, geometry={"type": "Point", "coordinates": [9.0, 9.0]}, protocol="grpc")
    with HonuaClient("https://example.test", transport=_http()) as client:
        client.layer("parcels", 0, protocol="grpc").apply_edits(adds=[read, {"attributes": {"OBJECTID": 4}}])
        with pytest.raises(HonuaInvalidFeatureError):
            client.layer("parcels", 0, protocol="grpc").apply_edits(adds=["a", "b"])
    assert grpc.schema_reads == 0
    assert [(item.id, item.geometry) for item in grpc.edits[0].adds] == [(8, {"x": 9.0, "y": 9.0}), (4, None)]

async def test_the_schema_read_of_an_edit_has_the_time_limit_of_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    limits: list[object] = []

    def opened(grpc: _Grpc) -> object:
        return lambda self, **options: limits.append(options.get("timeout")) or grpc

    monkeypatch.setattr(HonuaClient, "grpc", opened(_SyncGrpc(4326)))
    monkeypatch.setattr(AsyncHonuaClient, "grpc", opened(_AsyncGrpc(4326)))
    with HonuaClient("https://example.test", transport=_http()) as client:
        client.layer("parcels", 0, protocol="grpc").apply_edits(updates=[_GEOJSON], timeout=2.0)
    async with AsyncHonuaClient("https://example.test", transport=_http()) as async_client:
        await async_client.layer("parcels", 0, protocol="grpc").apply_edits(updates=[_GEOJSON], timeout=2.0)

    assert limits == [2.0] * 4
