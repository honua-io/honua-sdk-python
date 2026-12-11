"""Honua gRPC client and domain models."""
from __future__ import annotations

from honua_sdk.errors import HonuaGrpcError

from ._client import AsyncHonuaGrpcClient, HonuaGrpcAsyncClient, HonuaGrpcClient, build_grpc_metadata
from ._edits import ApplyEditsRequest, ApplyEditsResponse, EditError, EditResult
from ._models import (
    DistanceUnit,
    Extent,
    Feature,
    FeaturePage,
    FieldDefinition,
    FieldType,
    GeometryType,
    QueryFeaturesRequest,
    QueryFeaturesResponse,
    SpatialFilter,
    SpatialReference,
    SpatialRelationship,
    StatisticDefinition,
    StatisticType,
)
from ._web import AsyncGrpcWebChannel, GrpcWebChannel

__all__ = [
    "ApplyEditsRequest",
    "ApplyEditsResponse",
    "AsyncGrpcWebChannel",
    "AsyncHonuaGrpcClient",
    "DistanceUnit",
    "EditError",
    "EditResult",
    "Extent",
    "Feature",
    "FeaturePage",
    "FieldDefinition",
    "FieldType",
    "GeometryType",
    "GrpcWebChannel",
    "HonuaGrpcAsyncClient",
    "HonuaGrpcClient",
    "HonuaGrpcError",
    "QueryFeaturesRequest",
    "QueryFeaturesResponse",
    "SpatialFilter",
    "SpatialReference",
    "SpatialRelationship",
    "StatisticDefinition",
    "StatisticType",
    "build_grpc_metadata",
]
