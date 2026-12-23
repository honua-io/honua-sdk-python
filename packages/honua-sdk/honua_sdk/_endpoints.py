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

from ._bbox import format_bbox
from ._http import (
    build_idempotency_headers,
    encode_path_segment,
    raise_for_geoservices_error,
)
from ._retry_core import READ_REQUEST_EXTENSION
from .models import (
    ApplyEditsResult,
    DataPlaneCapabilities,
    FeatureSet,
    ServiceAddress,
    ServiceSummary,
)
from .protocols._base import _bool_text, _service_path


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
    extensions: Mapping[str, Any] | None = None


# Readiness / capabilities / catalog


def build_readiness_request() -> PreparedRequest:
    return PreparedRequest(method="GET", path="/healthz/ready")


def build_capabilities_request() -> PreparedRequest:
    return PreparedRequest(method="GET", path="/api/v1/capabilities")


def parse_capabilities(payload: Mapping[str, Any]) -> DataPlaneCapabilities:
    return DataPlaneCapabilities.from_dict(payload)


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
    services = payload.get("services")
    if not isinstance(services, list):
        return []
    return [
        ServiceSummary.from_dict(service)
        for service in services
        if isinstance(service, Mapping)
    ]


# FeatureServer query


#: Longest query URL sent as a GET. Servers and proxies refuse longer ones, from about 2,000 characters up.
MAX_QUERY_URL_LENGTH = 2_000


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

    path = f"{_service_path(service_id, 'FeatureServer', base_url)}/{layer_id}/query"
    host = base_url if base_url and path.startswith("/") else ""
    query_url = f"{host}{path}?{httpx.QueryParams(params)}"
    if len(query_url) > MAX_QUERY_URL_LENGTH:
        return PreparedRequest(method="POST", path=path, data=params, extensions={READ_REQUEST_EXTENSION: True})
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


def check_binary_response_for_error(response: "Any") -> None:
    """Raise :class:`HonuaHttpError` if a binary endpoint returned a GeoServices JSON error."""
    content: bytes = response.content
    if not content:
        return
    content_type = str(response.headers.get("content-type", "")).lower()
    if "json" not in content_type and not content.lstrip().startswith(b"{"):
        return
    try:
        payload = response.json()
    except ValueError:
        return
    if isinstance(payload, Mapping):
        raise_for_geoservices_error(response, payload)


def parse_feature_set(payload: Mapping[str, Any]) -> FeatureSet:
    return FeatureSet.from_dict(payload)


# FeatureServer applyEdits


def build_apply_edits_request(  # noqa: PLR0913 - mirrors the public client signature
    service_id: str | ServiceAddress,
    layer_id: int,
    *,
    base_url: str | None = None,
    adds: Sequence[Mapping[str, Any]] | None = None,
    updates: Sequence[Mapping[str, Any]] | None = None,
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
        payload["adds"] = list(adds)
    if updates is not None:
        payload["updates"] = list(updates)
    if deletes is not None:
        if isinstance(deletes, str):
            payload["deletes"] = deletes
        else:
            payload["deletes"] = list(deletes)

    return PreparedRequest(
        method="POST",
        path=f"{_service_path(service_id, 'FeatureServer', base_url)}/{layer_id}/applyEdits",
        json=payload,
        headers=headers,
    )


def parse_apply_edits_result(payload: Mapping[str, Any]) -> ApplyEditsResult:
    return ApplyEditsResult.from_dict(payload)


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


# Paged query_features_all (pure paging logic; I/O remains on the client)


def validate_paging(page_size: int, max_pages: int) -> None:
    """Argument validation shared by sync/async ``query_features_all``."""
    if page_size <= 0:
        raise ValueError("page_size must be greater than zero.")
    if max_pages <= 0:
        raise ValueError("max_pages must be greater than zero.")


def initial_offset(extra_params: Mapping[str, Any] | None) -> int:
    """Honour any ``resultOffset`` value already in ``extra_params``."""
    return int((extra_params or {}).get("resultOffset", 0))


def page_extra_params(
    base_extra_params: Mapping[str, Any],
    *,
    offset: int,
    record_count: int,
) -> dict[str, Any]:
    """Merge the per-page offset/limit on top of ``base_extra_params``."""
    return {
        **dict(base_extra_params),
        "resultOffset": offset,
        "resultRecordCount": record_count,
    }


def page_record_count(page_size: int, remaining: int | None) -> int:
    """Return the per-page record count clamped by any remaining budget."""
    if remaining is None:
        return page_size
    return min(page_size, remaining)


def parse_json_response_body(response: "Any") -> dict[str, Any]:
    """Parse an :class:`httpx.Response` into the SDK's ``dict`` convention.

    Returns ``{}`` for an empty body, ``{"raw": <text>}`` for a body that
    isn't JSON, the parsed mapping when JSON is an object, and
    ``{"data": <value>}`` for any other JSON type. Used identically by
    the sync and async ``_request_json`` helpers.
    """
    if not response.content:
        return {}
    try:
        payload = response.json()
    except ValueError:
        return {"raw": response.text}
    if isinstance(payload, Mapping):
        raise_for_geoservices_error(response, payload)
        return dict(payload)
    return {"data": payload}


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
    "check_binary_response_for_error",
    "initial_offset",
    "page_extra_params",
    "page_record_count",
    "parse_apply_edits_result",
    "parse_capabilities",
    "parse_feature_set",
    "parse_json_response_body",
    "parse_service_summaries",
    "prepare_columnar_query_request",
    "validate_columnar_options",
    "validate_paging",
]
