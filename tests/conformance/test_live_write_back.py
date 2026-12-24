"""Rows that were read in another coordinate system and written back stay where they are in the projected layer."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from honua_sdk import HonuaClient, HonuaInvalidFeatureError
from honua_sdk.protocols.replica_sync import CreateReplicaOptions, LocalEditDraft, LocalReplicaStore
from live_layers import GEOSERVICES, GRPC, LARGE_LAYER, OGC, ask_server, client_options, open_layer
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

shapely = pytest.importorskip("shapely")
NATIVE_WKID = 26910
SERVICE, LAYER = LARGE_LAYER.service_id, LARGE_LAYER.index
CORNERS = [[500_100.0, 4_200_100.0], [500_100.0, 4_200_200.0], [500_250.0, 4_200_200.0], [500_250.0, 4_200_100.0]]
PARCEL = shapely.Polygon(CORNERS)
#: Coordinates in degrees or feet travel through text, so allow a millimetre.
NEAR = 0.001


@dataclass(frozen=True, slots=True)
class Row:
    """One row of the test in the projected layer. What the server holds is read without the SDK."""

    target: ConformanceTarget
    client: HonuaClient
    object_id: int
    name: str

    def layer(self, protocol: str = GEOSERVICES) -> Any:
        return open_layer(self.client, protocol)

    def read(self, protocol: str, crs: int | str | None) -> Any:
        return self.layer(protocol).query(ids=[self.object_id], crs=crs).features[0]

    def assert_only_status_changed(self, status: str) -> None:
        params = {"objectIds": self.object_id, "outFields": "name,status"}
        stored = ask_server(self.target, LARGE_LAYER, params)
        assert stored["spatialReference"]["wkid"] == NATIVE_WKID
        (feature,) = stored["features"]
        assert feature["attributes"] == {"objectid": self.object_id, "name": self.name, "status": status}
        assert shapely.Polygon(feature["geometry"]["rings"][0]).symmetric_difference(PARCEL).area < NEAR * PARCEL.length


@pytest.fixture
def row(conformance_target: ConformanceTarget) -> Iterator[Row]:
    name = f"sdk-write-back-{uuid.uuid4().hex}"
    geometry = {"rings": [[*CORNERS, CORNERS[0]]], "spatialReference": {"wkid": NATIVE_WKID}}
    with HonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client:
        layer = open_layer(client, GEOSERVICES)
        added = layer.apply_edits(adds=[{"attributes": {"name": name, "status": "new"}, "geometry": geometry}])
        assert added.all_succeeded, added
        object_id = int(added.add_results[0].object_id)
        try:
            yield Row(conformance_target, client, object_id, name)
        finally:
            assert layer.apply_edits(deletes=[object_id]).all_succeeded


@pytest.mark.parametrize("crs", [None, 4326, 3857, 2227])
def test_a_feature_read_in_any_system_is_written_back_in_place(row: Row, crs: int | None) -> None:
    feature = row.read(GEOSERVICES, crs)
    changed = replace(feature, properties={**feature.properties, "status": "checked"})

    assert row.layer().apply_edits(updates=[changed]).all_succeeded

    row.assert_only_status_changed("checked")


@pytest.mark.parametrize("crs", [4326, 3857])
def test_a_cursor_takes_a_new_shape_in_the_system_of_the_row(row: Row, crs: int) -> None:
    layer = row.layer()
    with layer.update_cursor(ids=[row.object_id], crs=crs) as cursor:
        for match in cursor:
            cursor.update_row(match, attributes={"status": "checked"}, geometry=match.geometry)

    row.assert_only_status_changed("checked")


def test_a_frame_read_in_another_system_is_written_back_in_place(row: Row) -> None:
    frame = row.layer().query(ids=[row.object_id], crs=4326).to_geodataframe()
    frame["status"] = "checked"

    assert row.layer().apply_edits(updates=frame).all_succeeded

    row.assert_only_status_changed("checked")


def test_grpc_writes_native_rows_and_refuses_the_others(row: Row) -> None:
    native, projected = row.read(GRPC, None), row.read(GRPC, 3857)
    layer = row.layer(GRPC)

    with pytest.raises(HonuaInvalidFeatureError, match="spatial reference"):
        layer.apply_edits(updates=[projected])
    changed = replace(native, properties={**native.properties, "status": "checked"})
    assert layer.apply_edits(updates=[changed]).all_succeeded

    row.assert_only_status_changed("checked")


@pytest.mark.parametrize(
    "crs", ["http://www.opengis.net/def/crs/EPSG/0/4326", "http://www.opengis.net/def/crs/EPSG/0/3857", None]
)
def test_an_ogc_item_is_replaced_in_place(row: Row, crs: str | None) -> None:
    collection = row.client.ogc_features().collection(LARGE_LAYER.number)
    items = [
        collection.item(row.object_id, crs=crs),
        collection.items(ids=[row.object_id], crs=crs)["features"][0],
        *collection.iter_items(ids=[row.object_id], crs=crs),
        *(feature.raw for feature in row.layer(OGC).query(cql_filter=f"name='{row.name}'", crs=crs).features),
    ]
    for number, item in enumerate(items):
        changed = {**item, "properties": {**item["properties"], "status": f"checked {number}"}}
        collection.replace_item(row.object_id, changed)
        row.assert_only_status_changed(f"checked {number}")


def test_an_offline_edit_of_a_replica_in_another_system_stays_in_place(row: Row, tmp_path: Path) -> None:
    options = CreateReplicaOptions(
        replica_name=row.name, layers=[LAYER], replica_sr=4326, layer_queries={str(LAYER): {"where": f"name='{row.name}'"}}
    )
    sync = row.client.replica_sync(SERVICE)
    with LocalReplicaStore(tmp_path / "field.sqlite") as store:
        replica_id = sync.create_replica(options, store).replica_id
        assert replica_id is not None
        try:
            (cached,) = store.list_features(replica_id, LAYER)
            redrawn = {"rings": cached.geometry["rings"]}
            payload = {"attributes": {"status": "checked"}, "geometry": redrawn}
            store.queue_edit(replica_id, LocalEditDraft(LAYER, "update", cached.object_id, payload))
            assert not sync.push_edits(replica_id, store=store).rejected_edits
        finally:
            sync.unregister_replica(replica_id)

    row.assert_only_status_changed("checked")
