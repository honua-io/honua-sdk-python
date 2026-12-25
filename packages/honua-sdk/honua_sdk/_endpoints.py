"""Pure request builders and response parsers for the data-plane clients.

The sync and async :class:`HonuaClient` / :class:`AsyncHonuaClient`
implementations historically duplicated every URL/payload/parse step
across mirrored ``def`` and ``async def`` methods. Those steps don't
involve any I/O, so they're factored out here as pure functions that
both clients call. The remaining sync/async wrappers boil down to::

    prep = build_xxx(...)
    response = self._request(prep.method, prep.path, ...)
    return parse_xxx(response.json())

Anything that **does** touch I/O — opening a connection, awaiting a
response, walking a paginated cursor — stays in the client modules,
where the sync/async split is unavoidable.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, TypedDict

import httpx

from ._arguments import whole_numbers
from ._bbox import format_bbox
from ._edit_features import EditFeatures, encode_adds, encode_updates, with_json_values
from ._feature_reference import UNKNOWN_REFERENCE
from ._http import (
    MAX_QUERY_URL_LENGTH,
    build_idempotency_headers,
    encode_path_segment,
)
from ._masked_printing import print_without_credentials
from ._query import asks_for_another_crs
from ._responses import decode_model, required_rows
from ._retry_core import ReadForm, RepeatableWrite
from .models import (
    ApplyEditsResult,
    DataPlaneCapabilities,
    FeatureSet,
    ServiceAddress,
    ServiceSummary,
)
from .protocols._base import _bool_text, _service_path


@print_without_credentials
@dataclass(frozen=True)
class PreparedRequest:
    """A bundle of (method, path, params, json, headers) ready for dispatch.

    Returned from every ``build_*`` helper. The sync and async clients
    each call ``self._request(prep.method, prep.path, params=...,
    json_body=..., headers=...)`` with these fields.
    """

    method: str
    path: str
    params: Mapping[str, Any] | None = None
    json: Mapping[str, Any] | None = None
    headers: Mapping[str, str] | None = None
    data: Mapping[str, Any] | None = None


# Readiness / capabilities / catalog


def build_readiness_request() -> PreparedRequest:
    return PreparedRequest(method="GET", path="/healthz/ready")


def build_capabilities_request() -> PreparedRequest:
    return PreparedRequest(method="GET", path="/api/v1/capabilities")


def parse_capabilities(payload: Mapping[str, Any]) -> DataPlaneCapabilities:
    return decode_model(DataPlaneCapabilities.from_dict, payload)


def build_list_services_request(*, response_format: str = "json", folder_name: str | None = None) -> PreparedRequest:
    if folder_name is not None and (not folder_name.strip() or folder_name in {".", ".."}):
        raise ValueError("A Folder name must be a non-empty path segment other than a dot segment.")
    path = "/rest/services" if folder_name is None else f"/rest/services/{encode_path_segment(folder_name)}"
    return PreparedRequest(
        method="GET",
        path=path,
        params={"f": response_format},
    )


def parse_service_summaries(payload: Mapping[str, Any]) -> list[ServiceSummary]:
    """Pull the ``services`` array off the raw catalog payload."""
    return [
        decode_model(ServiceSummary.from_dict, service)
        for service in required_rows(payload, "services")
        if isinstance(service, Mapping)
    ]


# FeatureServer query


#: Members of the answers to count-only, ids-only and extent-only queries.
_FEATURELESS_QUERY_ANSWERS = frozenset({"count", "objectIds", "extent"})


def build_query_features_request(  # noqa: PLR0913 - mirrors the public client signature
    service_id: str | ServiceAddress,
    layer_id: int,
    *,
    base_url: str | None = None,
    where: str = "1=1",
    out_fields: str | Sequence[str] = "*",
    return_geometry: bool = True,
    extra_params: Mapping[str, Any] | None = None,
) -> PreparedRequest:
    """Build a FeatureServer ``query`` request: a GET, or a form POST when the URL would be too long."""
    if isinstance(out_fields, Sequence) and not isinstance(out_fields, str):
        out_fields_value = ",".join(str(value) for value in out_fields)
    else:
        out_fields_value = str(out_fields)

    params: dict[str, Any] = {
        "f": "json",
        "where": where,
        "outFields": out_fields_value,
        "returnGeometry": _bool_text(return_geometry),
    }
    if extra_params:
        params.update(extra_params)

    return read_request(f"{_service_path(service_id, 'FeatureServer', base_url)}/{layer_id}/query", params, base_url)


def read_request(path: str, params: Mapping[str, Any], base_url: str | None) -> PreparedRequest:
    """Build a GeoServices read: a GET, or a form POST when the URL would be too long."""
    host = base_url if base_url and path.startswith("/") else ""
    query_url = f"{host}{path}?{httpx.QueryParams(params)}"
    if len(query_url) > MAX_QUERY_URL_LENGTH:
        return PreparedRequest(method="POST", path=path, data=ReadForm(params))
    return PreparedRequest(method="GET", path=path, params=params)


DEFAULT_MAX_COLUMNAR_BYTES = 256 * 1024 * 1024


class ColumnarQueryOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by ``query_arrow`` and ``query_parquet``."""

    out_fields: "str | Sequence[str]"
    return_geometry: bool
    out_sr: "int | str | None"
    extra_params: "Mapping[str, Any] | None"
    timeout: "float | httpx.Timeout | None"
    extra_headers: "Mapping[str, str] | None"
    max_response_bytes: "int | None"


class ParquetQueryOptions(ColumnarQueryOptions, total=False):
    """Optional keyword arguments accepted by ``query_parquet``."""

    as_table: bool


_COLUMNAR_OPTION_KEYS = frozenset(
    {
        "out_fields",
        "return_geometry",
        "out_sr",
        "extra_params",
        "timeout",
        "extra_headers",
        "max_response_bytes",
    }
)
_PARQUET_OPTION_KEYS = _COLUMNAR_OPTION_KEYS | {"as_table"}
_COLUMNAR_ACCEPT_HEADERS: dict[str, str] = {
    "arrow": "application/vnd.apache.arrow.stream",
    "parquet": "application/vnd.apache.parquet",
}


def resolve_columnar_max_bytes(options: Mapping[str, Any]) -> int:
    """Validate and return the byte limit for a columnar Arrow/Parquet response."""
    raw = options.get("max_response_bytes")
    if raw is None:
        return DEFAULT_MAX_COLUMNAR_BYTES
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError("max_response_bytes must be a positive integer.")
    return raw


def validate_columnar_options(
    options: Mapping[str, Any],
    *,
    response_format: str,
) -> None:
    """Reject unexpected keyword arguments passed to columnar query helpers."""
    is_parquet = response_format == "parquet"
    allowed = _PARQUET_OPTION_KEYS if is_parquet else _COLUMNAR_OPTION_KEYS
    unexpected = sorted(set(options) - allowed)
    if unexpected:
        method = "query_parquet" if is_parquet else "query_arrow"
        raise TypeError(f"{method}() got an unexpected keyword argument {unexpected[0]!r}")


def prepare_columnar_query_request(
    service_id: str | ServiceAddress,
    layer_id: int,
    *,
    options: Mapping[str, Any],
) -> PreparedRequest:
    """Validate options and build a FeatureServer ``f=arrow`` or ``f=parquet`` request."""
    response_format = str(options["response_format"])
    user_options = {
        k: v for k, v in options.items() if k not in {"where", "response_format", "base_url"}
    }
    validate_columnar_options(user_options, response_format=response_format)
    return build_columnar_query_request(service_id, layer_id, options=options)


def build_columnar_query_request(
    service_id: str | ServiceAddress,
    layer_id: int,
    *,
    options: Mapping[str, Any],
) -> PreparedRequest:
    """Build a FeatureServer ``query`` request for ``f=arrow`` or ``f=parquet``."""
    response_format = str(options["response_format"])
    merged_extra: dict[str, Any] = {}
    out_sr = options.get("out_sr")
    if out_sr is not None:
        merged_extra["outSR"] = str(out_sr)
    extra_params = options.get("extra_params")
    if extra_params:
        merged_extra.update(extra_params)
    merged_extra["f"] = response_format

    base = build_query_features_request(
        service_id,
        layer_id,
        base_url=options.get("base_url"),
        where=str(options.get("where", "1=1")),
        out_fields=options.get("out_fields", "*"),
        return_geometry=bool(options.get("return_geometry", True)),
        extra_params=merged_extra,
    )
    accept = _COLUMNAR_ACCEPT_HEADERS.get(response_format)
    headers = {"Accept": accept} if accept is not None else None
    return replace(base, headers=headers)


def check_feature_query_answer(payload: dict[str, Any]) -> dict[str, Any]:
    """Return *payload*, or raise when it answers a feature query with neither features nor a count, ids or extent."""
    if not _FEATURELESS_QUERY_ANSWERS.intersection(payload):
        required_rows(payload, "features")
    return payload


def parse_feature_set(payload: dict[str, Any], params: Mapping[str, Any] | None = None) -> FeatureSet:
    """Return the feature set in *payload*, the reply to a query with *params*."""
    feature_set = decode_model(FeatureSet.from_dict, check_feature_query_answer(payload))
    if feature_set.spatial_reference or not asks_for_another_crs(params or {}):
        return feature_set
    unlocated = (replace(feature, spatial_reference=UNKNOWN_REFERENCE) for feature in feature_set.features)
    return replace(feature_set, features=tuple(unlocated))


# FeatureServer applyEdits


def build_apply_edits_request(  # noqa: PLR0913 - mirrors the public client signature
    service_id: str | ServiceAddress,
    layer_id: int,
    *,
    base_url: str | None = None,
    adds: EditFeatures | None = None,
    updates: EditFeatures | None = None,
    deletes: Sequence[int] | str | None = None,
    rollback_on_failure: bool = True,
    headers: Mapping[str, str] | None = None,
) -> PreparedRequest:
    """Build a FeatureServer ``applyEdits`` POST request.

    Header construction (specifically the ``Idempotency-Key`` policy) is
    intentionally left to the calling client because it depends on
    runtime state (``self._retry_methods``); callers pass the already-
    built header dict in via ``headers``.
    """
    payload: dict[str, Any] = {
        "f": "json",
        "rollbackOnFailure": rollback_on_failure,
    }
    if adds is not None:
        payload["adds"] = with_json_values(encode_adds(adds))
    if updates is not None:
        payload["updates"] = with_json_values(encode_updates(updates))
    if deletes is not None:
        if isinstance(deletes, str):
            payload["deletes"] = deletes
        else:
            payload["deletes"] = list(whole_numbers("deletes", deletes))

    return PreparedRequest(
        method="POST",
        path=f"{_service_path(service_id, 'FeatureServer', base_url)}/{layer_id}/applyEdits",
        json=RepeatableWrite(payload) if headers and "Idempotency-Key" in headers else payload,
        headers=headers,
    )


def is_empty_edit(request: PreparedRequest) -> bool:
    """Whether an ``applyEdits`` request names no feature to add, update or delete."""
    payload = request.json or {}
    deletes = payload.get("deletes")
    named = deletes.replace(",", " ").strip() if isinstance(deletes, str) else deletes
    return not (payload.get("adds") or payload.get("updates") or named)


def empty_edit_receipts() -> dict[str, Any]:
    return {"addResults": [], "updateResults": [], "deleteResults": []}


def parse_apply_edits_result(payload: Mapping[str, Any]) -> ApplyEditsResult:
    return decode_model(ApplyEditsResult.from_dict, payload)


# MapServer export


def build_export_map_request(  # noqa: PLR0913 - mirrors the public client signature
    service_id: str | ServiceAddress,
    bbox: Sequence[float] | str,
    *,
    base_url: str | None = None,
    size: tuple[int, int] = (400, 400),
    image_format: str = "png",
    transparent: bool = True,
    dpi: int = 96,
    extra_params: Mapping[str, Any] | None = None,
) -> PreparedRequest:
    params: dict[str, Any] = {
        "f": "image",
        "bbox": format_bbox(bbox),
        "size": f"{size[0]},{size[1]}",
        "format": image_format,
        "transparent": _bool_text(transparent),
        "dpi": str(dpi),
    }
    if extra_params:
        params.update(extra_params)

    return PreparedRequest(
        method="GET",
        path=f"{_service_path(service_id, 'MapServer', base_url)}/export",
        params=params,
    )


__all__ = [
    "ColumnarQueryOptions",
    "ParquetQueryOptions",
    "PreparedRequest",
    "build_apply_edits_request",
    "build_capabilities_request",
    "build_columnar_query_request",
    "build_export_map_request",
    "build_idempotency_headers",
    "build_list_services_request",
    "build_query_features_request",
    "build_readiness_request",
    "parse_apply_edits_result",
    "parse_capabilities",
    "parse_feature_set",
    "parse_service_summaries",
    "prepare_columnar_query_request",
    "validate_columnar_options",
]
