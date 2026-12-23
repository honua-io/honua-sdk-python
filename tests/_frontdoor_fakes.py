"""A gRPC client double for the source facade."""

from __future__ import annotations

from typing import Any

from honua_sdk.grpc import (
    ApplyEditsResponse,
    EditError,
    EditResult,
    Extent as GrpcExtent,
    Feature as GrpcFeature,
    FeaturePage,
    FieldDefinition,
    FieldType,
    QueryFeaturesResponse,
    SpatialReference,
)


class _FakeSyncGrpcClient:
    def __init__(self) -> None:
        self.requests: list[Any] = []
        self.edits: list[Any] = []

    def __enter__(self) -> "_FakeSyncGrpcClient":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def query_features(self, req: Any) -> QueryFeaturesResponse:
        self.requests.append(req)
        return QueryFeaturesResponse(
            object_id_field_name="OBJECTID",
            fields=[FieldDefinition(name="zone", field_type=FieldType.STRING, length=32, nullable=True)],
            features=[GrpcFeature(id=10, attributes={"zone": "R1"}, geometry={"x": -156.5, "y": 20.8})],
            exceeded_transfer_limit=True,
            count=1,
            extent=GrpcExtent(xmin=-157.0, ymin=20.0, xmax=-156.0, ymax=21.0, spatial_reference=SpatialReference(wkid=4326)),
        )

    def query_features_stream(self, req: Any) -> Any:
        self.requests.append(req)
        yield FeaturePage(features=[GrpcFeature(id=1, attributes={"zone": "A"}), GrpcFeature(id=2, attributes={"zone": "B"})])
        yield FeaturePage(features=[GrpcFeature(id=3, attributes={"zone": "C"})], is_last_page=True)

    def apply_edits(self, req: Any) -> ApplyEditsResponse:
        self.edits.append(req)
        return ApplyEditsResponse(
            add_results=[EditResult(object_id=101, success=True)],
            update_results=[EditResult(object_id=102, success=False, error=EditError(code=400, message="bad"))],
            delete_results=[EditResult(object_id=103, success=True)],
        )
