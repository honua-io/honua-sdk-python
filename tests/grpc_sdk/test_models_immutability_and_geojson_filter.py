"""Tests for true immutability of gRPC response models and GeoJSON spatial filters."""
from __future__ import annotations

from collections.abc import Mapping
from itertools import pairwise
from typing import Any

import pytest

from honua_sdk.grpc import (
    ApplyEditsResponse,
    EditError,
    EditResult,
    Feature,
    FeaturePage,
    FieldDefinition,
    FieldType,
    QueryFeaturesRequest,
    QueryFeaturesResponse,
    SpatialFilter,
    SpatialReference,
    SpatialRelationship,
)
from honua_sdk.grpc import _proto_adapter as adapter


class _GeoInterfaceStub:
    def __init__(self, payload: Mapping[str, Any]) -> None:
        self._payload = payload

    @property
    def __geo_interface__(self) -> Mapping[str, Any]:
        return self._payload


class TestGrpcModelImmutability:
    """Frozen gRPC response dataclasses expose immutable collections and coerce lists/dicts."""

    def test_feature_attributes_are_immutable_and_isolated(self) -> None:
        source = {"name": "park", "count": 3}
        feature = Feature(id=1, attributes=source)
        source["name"] = "mutated"

        assert feature.attributes == {"name": "park", "count": 3}
        with pytest.raises(TypeError):
            feature.attributes["name"] = "override"  # type: ignore[index]

    def test_query_features_response_coerces_lists_to_tuples(self) -> None:
        fields = [FieldDefinition(name="name", field_type=FieldType.STRING)]
        features = [Feature(id=1, attributes={"name": "a"})]
        oids = [1, 2]

        response = QueryFeaturesResponse(
            fields=fields,  # type: ignore[arg-type]
            features=features,  # type: ignore[arg-type]
            object_ids=oids,  # type: ignore[arg-type]
        )
        fields.clear()
        features.clear()
        oids.append(99)

        assert isinstance(response.fields, tuple)
        assert isinstance(response.features, tuple)
        assert isinstance(response.object_ids, tuple)
        assert len(response.fields) == 1
        assert len(response.features) == 1
        assert response.object_ids == (1, 2)

    def test_feature_page_coerces_lists_to_tuples(self) -> None:
        fields = [FieldDefinition(name="id", field_type=FieldType.INTEGER)]
        features = [Feature(id=7)]

        page = FeaturePage(
            fields=fields,  # type: ignore[arg-type]
            features=features,  # type: ignore[arg-type]
            is_last_page=True,
        )
        fields.clear()
        features.clear()

        assert isinstance(page.fields, tuple)
        assert isinstance(page.features, tuple)
        assert len(page.fields) == 1
        assert len(page.features) == 1

    def test_edit_error_details_are_immutable_and_isolated(self) -> None:
        source = {"field": "name"}
        err = EditError(code=409, message="conflict", details=source)
        source["field"] = "mutated"

        assert err.details == {"field": "name"}
        with pytest.raises(TypeError):
            err.details["field"] = "override"  # type: ignore[index]

    def test_apply_edits_response_coerces_lists_to_tuples(self) -> None:
        adds = [EditResult(object_id=1, success=True)]
        updates = [EditResult(object_id=2, success=True)]
        deletes = [EditResult(object_id=3, success=False)]

        response = ApplyEditsResponse(
            add_results=adds,  # type: ignore[arg-type]
            update_results=updates,  # type: ignore[arg-type]
            delete_results=deletes,  # type: ignore[arg-type]
        )
        adds.clear()
        updates.clear()
        deletes.clear()

        assert isinstance(response.add_results, tuple)
        assert isinstance(response.update_results, tuple)
        assert isinstance(response.delete_results, tuple)
        assert len(response.add_results) == 1
        assert len(response.update_results) == 1
        assert len(response.delete_results) == 1


class TestSpatialFilterGeoJsonAndGeoInterface:
    """SpatialFilter.geometry accepts GeoJSON dicts and __geo_interface__ objects."""

    def test_geojson_point_2d_and_3d(self) -> None:
        req = QueryFeaturesRequest(
            service_id="svc",
            layer_id=0,
            spatial_filter=SpatialFilter(
                geometry={"type": "Point", "coordinates": [-122.4, 37.8, 12.5]},
                spatial_relationship=SpatialRelationship.INTERSECTS,
                spatial_reference=SpatialReference(wkid=4326),
            ),
        )
        proto = adapter.to_proto_request(req)

        assert proto.spatial_filter.geometry.WhichOneof("shape") == "point"
        assert proto.spatial_filter.geometry.point.x == pytest.approx(-122.4)
        assert proto.spatial_filter.geometry.point.y == pytest.approx(37.8)
        assert proto.spatial_filter.geometry.point.z == pytest.approx(12.5)
        assert proto.spatial_filter.spatial_reference.wkid == 4326

    def test_geojson_multipoint_and_linestring(self) -> None:
        mp_req = QueryFeaturesRequest(
            service_id="svc",
            spatial_filter=SpatialFilter(
                geometry={"type": "MultiPoint", "coordinates": [[1.0, 2.0], [3.0, 4.0]]},
                spatial_relationship=SpatialRelationship.INTERSECTS,
            ),
        )
        mp_proto = adapter.to_proto_request(mp_req)
        assert mp_proto.spatial_filter.geometry.WhichOneof("shape") == "multi_point"
        assert len(mp_proto.spatial_filter.geometry.multi_point.points) == 2

        ls_req = QueryFeaturesRequest(
            service_id="svc",
            spatial_filter=SpatialFilter(
                geometry={"type": "LineString", "coordinates": [[0.0, 0.0], [5.0, 5.0]]},
                spatial_relationship=SpatialRelationship.CROSSES,
            ),
        )
        ls_proto = adapter.to_proto_request(ls_req)
        assert ls_proto.spatial_filter.geometry.WhichOneof("shape") == "polyline"
        assert len(ls_proto.spatial_filter.geometry.polyline.paths[0].coords) == 2

    def test_geojson_polygon_converts_winding_to_geoservices(self) -> None:
        # RFC 7946 GeoJSON: CCW exterior ring, CW hole ring
        geojson_polygon = {
            "type": "Polygon",
            "coordinates": [
                [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]],
                [[2.0, 2.0], [2.0, 4.0], [4.0, 4.0], [4.0, 2.0], [2.0, 2.0]],
            ],
        }
        req = QueryFeaturesRequest(
            service_id="svc",
            spatial_filter=SpatialFilter(
                geometry=geojson_polygon,
                spatial_relationship=SpatialRelationship.WITHIN,
            ),
        )
        proto = adapter.to_proto_request(req)
        rings = proto.spatial_filter.geometry.polygon.rings
        assert len(rings) == 2

        exterior = [(c.x, c.y) for c in rings[0].coords]
        hole = [(c.x, c.y) for c in rings[1].coords]
        ext_area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise(exterior))
        hole_area = sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise(hole))
        assert ext_area < 0  # GeoServices exterior is clockwise
        assert hole_area > 0  # GeoServices hole is counter-clockwise

    def test_geo_interface_object_supported(self) -> None:
        stub = _GeoInterfaceStub(
            {
                "type": "Polygon",
                "coordinates": [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0], [0.0, 0.0]]],
            }
        )
        req = QueryFeaturesRequest(
            service_id="svc",
            spatial_filter=SpatialFilter(
                geometry=stub,
                spatial_relationship=SpatialRelationship.INTERSECTS,
            ),
        )
        proto = adapter.to_proto_request(req)

        assert proto.spatial_filter.geometry.WhichOneof("shape") == "polygon"
        assert len(proto.spatial_filter.geometry.polygon.rings) == 1

    def test_shapely_geometry_supported_when_installed(self) -> None:
        shapely_geometry = pytest.importorskip("shapely.geometry")
        poly = shapely_geometry.box(-122.5, 37.7, -122.3, 37.8)
        req = QueryFeaturesRequest(
            service_id="svc",
            spatial_filter=SpatialFilter(
                geometry=poly,
                spatial_relationship=SpatialRelationship.INTERSECTS,
                spatial_reference=SpatialReference(wkid=4326),
            ),
        )
        proto = adapter.to_proto_request(req)

        assert proto.spatial_filter.geometry.WhichOneof("shape") == "polygon"
        assert len(proto.spatial_filter.geometry.polygon.rings[0].coords) == 5

    def test_invalid_geometry_raises_type_or_value_error(self) -> None:
        bad_type_req = QueryFeaturesRequest(
            service_id="svc",
            spatial_filter=SpatialFilter(
                geometry=12345,  # type: ignore[arg-type]
                spatial_relationship=SpatialRelationship.INTERSECTS,
            ),
        )
        with pytest.raises(TypeError, match="__geo_interface__"):
            adapter.to_proto_request(bad_type_req)

        bad_geojson_req = QueryFeaturesRequest(
            service_id="svc",
            spatial_filter=SpatialFilter(
                geometry={"type": "GeometryCollection", "coordinates": []},
                spatial_relationship=SpatialRelationship.INTERSECTS,
            ),
        )
        with pytest.raises(ValueError, match="Unsupported GeoJSON geometry type"):
            adapter.to_proto_request(bad_geojson_req)
