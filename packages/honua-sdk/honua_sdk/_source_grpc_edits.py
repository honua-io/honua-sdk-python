"""Edits through a gRPC source, repeated under their key when the reply is lost."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._arguments import whole_numbers
from ._edit_features import encode_with_ids
from ._grpc_calls import GrpcAttempts, GrpcCallOptions, call_async, call_sync, retry_budget
from ._source_grpc import _grpc_layer_id, grpc_schema_async, grpc_schema_sync, open_grpc_client
from .errors import HonuaInvalidFeatureError
from .models import ApplyEditsResult, EditOperationResult, SourceDescriptor

_WEB_MERCATOR = 3857
_WEB_MERCATOR_ALIASES = frozenset({3857, 102100, 102113, 900913})


def _stated_spatial_references(edits: _EncodedEdits) -> set[int | None]:
    """Return the WKIDs that the geometries of *edits* state. ``None`` is a reference without one."""
    references = [
        feature["geometry"]["spatialReference"]
        for features in (edits.adds, edits.updates)
        for feature, _ in features
        if "spatialReference" in (feature.get("geometry") or {})
    ]
    return {_canonical_wkid(reference.get("latestWkid") or reference.get("wkid")) for reference in references}


def _canonical_wkid(wkid: int | None) -> int | None:
    return _WEB_MERCATOR if wkid in _WEB_MERCATOR_ALIASES else wkid


@dataclass(frozen=True, slots=True)
class _EncodedEdits:
    """The features of one gRPC edit request, each next to its object ID."""

    adds: list[tuple[dict[str, Any], int | None]]
    updates: list[tuple[dict[str, Any], int | None]]

    @classmethod
    def from_kwargs(cls, edit_kwargs: Mapping[str, Any]) -> _EncodedEdits:
        adds, updates = edit_kwargs.get("adds"), edit_kwargs.get("updates")
        return cls(
            adds=encode_with_ids(adds) if adds is not None else [],
            updates=encode_with_ids(updates) if updates is not None else [],
        )

    def in_layer_coordinates(self, layer_srid: int | None) -> _EncodedEdits:
        """Drop the spatial references, which must all name the layer's own, as the RPC carries none."""
        stated = _stated_spatial_references(self)
        if None in stated or stated != {_canonical_wkid(layer_srid)}:
            raise HonuaInvalidFeatureError(
                f"gRPC edits must be in the layer's spatial reference {layer_srid}, not {stated}."
                " Reproject the features, or edit the layer over the geoservices-feature-service protocol."
            )
        return _EncodedEdits(
            [_without_spatial_reference(*item) for item in self.adds],
            [_without_spatial_reference(*item) for item in self.updates],
        )


def _without_spatial_reference(feature: dict[str, Any], object_id: int | None) -> tuple[dict[str, Any], int | None]:
    geometry = feature.get("geometry")
    if geometry is None:
        return feature, object_id
    return {**feature, "geometry": {k: v for k, v in geometry.items() if k != "spatialReference"}}, object_id


def _grpc_feature(feature: Mapping[str, Any], object_id: int | None) -> Any:
    from .grpc import Feature as GrpcFeature  # noqa: PLC0415

    return GrpcFeature(id=object_id or 0, attributes=feature["attributes"], geometry=feature.get("geometry"))


def _coerce_deletes(deletes: Sequence[int] | str | None) -> list[int]:
    if deletes is None:
        return []
    ids = [part for part in deletes.split(",") if part.strip()] if isinstance(deletes, str) else deletes
    return list(whole_numbers("deletes", ids))


def _build_grpc_edits_request(
    descriptor: SourceDescriptor, edits: _EncodedEdits, edit_kwargs: Mapping[str, Any]
) -> Any:
    from .grpc import ApplyEditsRequest  # noqa: PLC0415

    return ApplyEditsRequest(
        service_id=descriptor.locator.service_id or descriptor.id,
        layer_id=_grpc_layer_id(descriptor),
        adds=[_grpc_feature(*item) for item in edits.adds],
        updates=[_grpc_feature(*item) for item in edits.updates],
        deletes=_coerce_deletes(edit_kwargs.get("deletes")),
        rollback_on_failure=bool(edit_kwargs.get("rollback_on_failure", True)),
        idempotency_key=str(edit_kwargs.get("idempotency_key") or "").strip(),
    )


def _map_edit_results(items: Sequence[Any]) -> tuple[EditOperationResult, ...]:
    mapped: list[EditOperationResult] = []
    for entry in items:
        error_dict = {"code": entry.error.code, "message": entry.error.message} if entry.error is not None else None
        mapped.append(EditOperationResult(success=bool(entry.success), object_id=entry.object_id, error=error_dict))
    return tuple(mapped)


def _apply_edits_result_from_grpc(response: Any) -> ApplyEditsResult:
    error: dict[str, Any] | None = None
    raw: dict[str, Any] = {}
    if response.error is not None:
        error = {"code": response.error.code, "message": response.error.message}
        raw["error"] = dict(error)
    return ApplyEditsResult(
        add_results=_map_edit_results(response.add_results),
        update_results=_map_edit_results(response.update_results),
        delete_results=_map_edit_results(response.delete_results),
        raw=raw,
        error=error,
    )


def _attempts(client: Any, request: Any) -> GrpcAttempts:
    """Repeat an edit only with an idempotency key, under which the server applies it once.

    Without a key a second request could apply the edit twice, so its outcome stays unknown.
    """
    return GrpcAttempts(retry_budget(client) if request.idempotency_key else 0)


def _call_options(edit_kwargs: Mapping[str, Any]) -> GrpcCallOptions:
    return GrpcCallOptions(edit_kwargs.get("timeout"), edit_kwargs.get("extra_headers"))


def grpc_apply_edits_sync(
    client: Any,
    descriptor: SourceDescriptor,
    edit_kwargs: Mapping[str, Any],
) -> ApplyEditsResult:
    """Apply edits synchronously over gRPC and return a normalized :class:`ApplyEditsResult`."""
    options = _call_options(edit_kwargs)
    edits = _EncodedEdits.from_kwargs(edit_kwargs)
    if _stated_spatial_references(edits):
        schema = grpc_schema_sync(client, descriptor, options)
        edits = edits.in_layer_coordinates(schema.srid)
    request = _build_grpc_edits_request(descriptor, edits, edit_kwargs)
    if not (request.adds or request.updates or request.deletes):
        return ApplyEditsResult()
    with open_grpc_client(client, descriptor, options) as grpc_client:
        response = call_sync(grpc_client.apply_edits, request, _attempts(client, request))
    return _apply_edits_result_from_grpc(response)


async def grpc_apply_edits_async(
    client: Any,
    descriptor: SourceDescriptor,
    edit_kwargs: Mapping[str, Any],
) -> ApplyEditsResult:
    """Apply edits asynchronously over gRPC and return a normalized :class:`ApplyEditsResult`."""
    options = _call_options(edit_kwargs)
    edits = _EncodedEdits.from_kwargs(edit_kwargs)
    if _stated_spatial_references(edits):
        schema = await grpc_schema_async(client, descriptor, options)
        edits = edits.in_layer_coordinates(schema.srid)
    request = _build_grpc_edits_request(descriptor, edits, edit_kwargs)
    if not (request.adds or request.updates or request.deletes):
        return ApplyEditsResult()
    async with open_grpc_client(client, descriptor, options) as grpc_client:
        response = await call_async(grpc_client.apply_edits, request, _attempts(client, request))
    return _apply_edits_result_from_grpc(response)
