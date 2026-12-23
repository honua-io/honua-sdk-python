"""Response parsers and bounded streaming download helpers for OGC Coverages and WCS 2.0."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from html import unescape
from typing import Any

import httpx

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import (
    HTTP_LIBRARY_ERRORS,
    _ensure_same_origin_continuation,
    build_response_error,
    encode_request_path,
    join_base_path,
    to_http_error,
    to_transport_error,
)
from honua_sdk._raster_errors import parse_ows_exception, parse_xml_attributes, strip_xml_tags
from honua_sdk._responses import check_content
from honua_sdk.errors import HonuaError, HonuaWcsExceptionError, WcsExceptionDetails

from ._base import FeatureId
from ._coverage_models import (
    CoverageAxis,
    CoverageDomainSet,
    CoverageRangeField,
    CoverageRangeType,
    CoverageResult,
    CoverageScalar,
    WcsCapabilities,
    WcsCoverageDescription,
)

_WCS_DESC_RE = re.compile(
    r"<(?:[\w.-]+:)?CoverageDescription\b[\s\S]*?</(?:[\w.-]+:)?CoverageDescription>",
    re.IGNORECASE,
)
_WCS_FIELD_RE = re.compile(
    r"""<(?:[\w.-]+:)?field\b[^>]*\bname=["']([^"']+)["'][^>]*>([\s\S]*?)</(?:[\w.-]+:)?field>""",
    re.IGNORECASE,
)
_WCS_CAP_VERSION_RE = re.compile(r"""<(?:[\w.-]+:)?Capabilities\b[^>]*\bversion=["']([^"']+)["']""", re.IGNORECASE)
_WCS_ENVELOPE_RE = re.compile(r"<(?:[\w.-]+:)?Envelope\b([^>]*)>", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class CoverageFetchSpec:
    """Validated query, media type, and byte cap for a bounded coverage download."""

    params: Mapping[str, Any]
    accept: str
    max_response_bytes: int


def _as_scalar(value: object) -> CoverageScalar | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        return value
    return None


def _is_scalar(value: object) -> bool:
    return _as_scalar(value) is not None


def _normalize_axis(name: str, val: Any) -> CoverageAxis:
    if not isinstance(val, Mapping):
        return CoverageAxis(name=name, raw=val)
    raw_vals = val.get("values")
    vals = tuple(v for v in raw_vals if _is_scalar(v)) if isinstance(raw_vals, list) else ()
    raw_res = val.get("resolution")
    res = float(raw_res) if isinstance(raw_res, (int, float)) and not isinstance(raw_res, bool) else None
    return CoverageAxis(
        name=name,
        lower=val["lower"] if _is_scalar(val.get("lower")) else None,
        upper=val["upper"] if _is_scalar(val.get("upper")) else None,
        values=vals,
        resolution=res,
        raw=dict(val),
    )


def normalize_coverage_domain_set(collection: Mapping[str, Any]) -> CoverageDomainSet:
    """Normalize an OGC Coverages collection document into a :class:`CoverageDomainSet`."""
    raw_domain = collection.get("domain")
    domain = dict(raw_domain) if isinstance(raw_domain, Mapping) else {}
    raw_grid = collection.get("grid")
    grid = dict(raw_grid) if isinstance(raw_grid, Mapping) else None
    axes: list[CoverageAxis] = []
    raw_axes = domain.get("axes")
    if isinstance(raw_axes, Mapping):
        axes.extend(_normalize_axis(str(name), val) for name, val in raw_axes.items())
    elif grid and isinstance(grid.get("axisLabels"), list):
        axes.extend(CoverageAxis(name=lbl) for lbl in grid["axisLabels"] if isinstance(lbl, str))
    bbox: tuple[float, ...] | None = None
    extent = collection.get("extent")
    spatial = extent.get("spatial") if isinstance(extent, Mapping) else None
    bbox_list = spatial.get("bbox") if isinstance(spatial, Mapping) else None
    if (
        isinstance(bbox_list, list)
        and bbox_list
        and isinstance(bbox_list[0], list)
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in bbox_list[0])
    ):
        bbox = tuple(float(v) for v in bbox_list[0])
    crs = collection.get("storageCrs") if isinstance(collection.get("storageCrs"), str) else None
    return CoverageDomainSet(
        collection_id=str(collection.get("id", "")),
        crs=crs,
        bbox=bbox,
        axes=tuple(axes),
        grid=grid,
        raw=domain,
    )


def normalize_coverage_range_type(collection_id: FeatureId, schema: Mapping[str, Any]) -> CoverageRangeType:
    """Normalize an OGC Coverages ``/schema`` JSON document into a :class:`CoverageRangeType`."""
    props = schema.get("properties")
    fields: list[CoverageRangeField] = []
    if isinstance(props, Mapping):
        for name, raw_val in props.items():
            val = dict(raw_val) if isinstance(raw_val, Mapping) else {}
            nodata_raw = val.get("noData", val.get("nodata", val.get("x-ogc-nodata", val.get("nilValues"))))
            scalar_nodata = _as_scalar(nodata_raw)
            if isinstance(nodata_raw, list):
                no_data: tuple[CoverageScalar, ...] = tuple(
                    s for v in nodata_raw if (s := _as_scalar(v)) is not None
                )
            elif scalar_nodata is not None:
                no_data = (scalar_nodata,)
            else:
                no_data = ()
            dtype = val.get("type") if isinstance(val.get("type"), str) else val.get("dataType")
            fields.append(
                CoverageRangeField(
                    name=str(name),
                    title=val["title"] if isinstance(val.get("title"), str) else None,
                    description=val["description"] if isinstance(val.get("description"), str) else None,
                    data_type=dtype if isinstance(dtype, str) else None,
                    no_data=no_data,
                    raw=val,
                )
            )
    return CoverageRangeType(collection_id=str(collection_id), fields=tuple(fields), raw=dict(schema))


def _xml_element_values(xml_text: str, local_name: str) -> list[str]:
    pattern = re.compile(
        rf"<(?:[\w.-]+:)?{local_name}\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?{local_name}>",
        re.IGNORECASE,
    )
    return [strip_xml_tags(m.group(1)) for m in pattern.finditer(xml_text)]


def _parse_scalar_token(token: str) -> CoverageScalar:
    try:
        num = float(token)
    except ValueError:
        return token
    if not math.isfinite(num):
        return token
    return int(num) if num.is_integer() and "." not in token and "e" not in token.lower() else num


def _unique_tuple(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v for v in values if v))


def parse_wcs_capabilities(xml_text: str) -> WcsCapabilities:
    """Parse a WCS 2.0.1 ``GetCapabilities`` XML response."""
    ver_match = _WCS_CAP_VERSION_RE.search(xml_text)
    version = ver_match.group(1) if ver_match is not None else "2.0.1"
    titles = _xml_element_values(xml_text, "Title")
    op_matches = re.finditer(r"<(?:[\w.-]+:)?Operation\b([^>]*)>", xml_text, re.IGNORECASE)
    operations = _unique_tuple([parse_xml_attributes(m.group(1)).get("name", "") for m in op_matches])
    coverage_ids = _unique_tuple(_xml_element_values(xml_text, "CoverageId"))
    formats = _unique_tuple(_xml_element_values(xml_text, "formatSupported"))
    crs_values = _unique_tuple(_xml_element_values(xml_text, "crsSupported"))
    return WcsCapabilities(
        version=version,
        title=titles[0] if titles else None,
        operations=operations,
        coverage_ids=coverage_ids,
        formats=formats,
        crs=crs_values,
        raw_xml=xml_text,
    )


def _parse_description_block(block: str) -> WcsCoverageDescription:
    ids = _xml_element_values(block, "CoverageId")
    if not ids or not ids[0]:
        raise HonuaError("WCS DescribeCoverage omitted CoverageId.")
    env_match = _WCS_ENVELOPE_RE.search(block)
    env_attrs = parse_xml_attributes(env_match.group(1)) if env_match is not None else {}
    axis_labels = tuple(env_attrs.get("axislabels", "").split())
    lows = _xml_element_values(block, "lowerCorner")
    highs = _xml_element_values(block, "upperCorner")
    lower_corner = tuple(_parse_scalar_token(tok) for tok in lows[0].split()) if lows else ()
    upper_corner = tuple(_parse_scalar_token(tok) for tok in highs[0].split()) if highs else ()
    fields: list[CoverageRangeField] = []
    for field_match in _WCS_FIELD_RE.finditer(block):
        inner = field_match.group(2)
        labels = _xml_element_values(inner, "label")
        nil_vals = tuple(_parse_scalar_token(v) for v in _xml_element_values(inner, "nilValue") if v)
        fields.append(
            CoverageRangeField(
                name=unescape(field_match.group(1)),
                title=labels[0] if labels else None,
                no_data=nil_vals,
                raw={"xml": inner},
            )
        )
    all_nil = tuple(_parse_scalar_token(v) for v in _unique_tuple(_xml_element_values(block, "nilValue")))
    return WcsCoverageDescription(
        coverage_id=ids[0],
        crs=env_attrs.get("srsname"),
        axis_labels=axis_labels,
        lower_corner=lower_corner,
        upper_corner=upper_corner,
        fields=tuple(fields),
        no_data=all_nil,
        raw_xml=block,
    )


def parse_wcs_coverage_descriptions(xml_text: str) -> tuple[WcsCoverageDescription, ...]:
    """Parse one or more WCS 2.0.1 ``CoverageDescription`` elements from XML."""
    return tuple(_parse_description_block(block) for block in _WCS_DESC_RE.findall(xml_text))


def check_wcs_xml_response(response: httpx.Response) -> str:
    """Validate an XML WCS response, raising :class:`HonuaWcsExceptionError` on an OWS ExceptionReport."""
    xml_text = response.text
    parsed = parse_ows_exception(xml_text)
    if parsed is not None:
        raise HonuaWcsExceptionError(
            response.status_code,
            parsed.message,
            details=WcsExceptionDetails(
                exception_code=parsed.code,
                locator=parsed.locator,
                body=xml_text,
                headers=dict(response.headers),
            ),
        )
    return xml_text


def _validate_declared_coverage_size(response: httpx.Response, max_response_bytes: int) -> None:
    raw_len = response.headers.get("content-length")
    if raw_len is None:
        return
    try:
        declared = int(raw_len.strip())
    except ValueError:
        raise HonuaError(f"Coverage response has invalid Content-Length header: {raw_len!r}.") from None
    if declared < 0:
        raise HonuaError(f"Coverage response has negative Content-Length header: {raw_len!r}.")
    if declared > max_response_bytes:
        raise HonuaError(
            f"Coverage response ({declared} bytes) exceeds max_response_bytes ({max_response_bytes})."
        )


def _finalize_coverage_bytes(
    response: httpx.Response,
    content: bytes,
    spec: CoverageFetchSpec,
) -> CoverageResult:
    if len(content) > spec.max_response_bytes:
        raise HonuaError(
            f"Coverage response ({len(content)} bytes) exceeds max_response_bytes ({spec.max_response_bytes})."
        )
    raw_ct = response.headers.get("content-type", spec.accept)
    content_type = raw_ct.split(";", 1)[0].strip().lower() or spec.accept
    if "xml" in content_type and content_type != "application/xhtml+xml":
        xml_text = content.decode("utf-8", errors="replace")
        parsed = parse_ows_exception(xml_text)
        if parsed is not None:
            raise HonuaWcsExceptionError(
                response.status_code,
                parsed.message,
                details=WcsExceptionDetails(
                    exception_code=parsed.code,
                    locator=parsed.locator,
                    body=xml_text,
                    headers=dict(response.headers),
                ),
            )
        message = "Coverage endpoint returned XML instead of a binary coverage payload."
        raise build_response_error(response, message, xml_text)
    check_content(response, content)
    return CoverageResult(
        content=content,
        content_type=content_type,
        content_disposition=response.headers.get("content-disposition"),
        request_url=str(response.url),
        status_code=response.status_code,
        headers=dict(response.headers),
    )


def build_coverage_result(
    response: httpx.Response,
    expected_accept: str,
    max_response_bytes: int,
) -> CoverageResult:
    """Validate an already-read binary coverage response and return a :class:`CoverageResult`."""
    spec = CoverageFetchSpec(params={}, accept=expected_accept, max_response_bytes=max_response_bytes)
    return _finalize_coverage_bytes(response, response.content, spec)


def _build_stream_kwargs(client: Any, path: str, spec: CoverageFetchSpec) -> dict[str, Any]:
    parsed = httpx.URL(path)
    if parsed.is_absolute_url:
        _ensure_same_origin_continuation(parsed, client._base_url)
        url = parsed
    else:
        url = client._base_url.copy_with(raw_path=encode_request_path(join_base_path(client._base_url, path)))
    kwargs: dict[str, Any] = {"url": url, "params": spec.params, "headers": {"Accept": spec.accept}}
    options_timeout = getattr(client, "_options_timeout", None)
    if options_timeout is not None:
        kwargs["timeout"] = httpx.Timeout(options_timeout)
    options_retries = getattr(client, "_options_max_retries", None)
    if options_retries is not None:
        kwargs["extensions"] = {"honua_max_retries": options_retries}
    return kwargs


def _append_bounded_chunk(chunks: bytearray, chunk: bytes, max_bytes: int) -> None:
    chunks.extend(chunk)
    if len(chunks) > max_bytes:
        raise HonuaError(f"Coverage response exceeded max_response_bytes ({max_bytes}).")


def fetch_coverage_sync(client: SupportsSyncRequest, path: str, spec: CoverageFetchSpec) -> CoverageResult:
    """Stream a coverage download synchronously while enforcing ``max_response_bytes`` incrementally."""
    http_client = getattr(client, "_client", None)
    if not isinstance(http_client, httpx.Client):
        resp = client._request("GET", path, params=spec.params, extra_headers={"Accept": spec.accept})
        return _finalize_coverage_bytes(resp, resp.content, spec)
    try:
        with http_client.stream("GET", **_build_stream_kwargs(client, path, spec)) as response:
            if not response.is_success:
                response.read()
                raise to_http_error(response)
            _validate_declared_coverage_size(response, spec.max_response_bytes)
            chunks = bytearray()
            for chunk in response.iter_bytes():
                _append_bounded_chunk(chunks, chunk, spec.max_response_bytes)
            return _finalize_coverage_bytes(response, bytes(chunks), spec)
    except HTTP_LIBRARY_ERRORS as exc:
        raise to_transport_error(exc) from exc


async def fetch_coverage_async(client: SupportsAsyncRequest, path: str, spec: CoverageFetchSpec) -> CoverageResult:
    """Stream a coverage download asynchronously while enforcing ``max_response_bytes`` incrementally."""
    http_client = getattr(client, "_client", None)
    if not isinstance(http_client, httpx.AsyncClient):
        resp = await client._request("GET", path, params=spec.params, extra_headers={"Accept": spec.accept})
        return _finalize_coverage_bytes(resp, resp.content, spec)
    try:
        async with http_client.stream("GET", **_build_stream_kwargs(client, path, spec)) as response:
            if not response.is_success:
                await response.aread()
                raise to_http_error(response)
            _validate_declared_coverage_size(response, spec.max_response_bytes)
            chunks = bytearray()
            async for chunk in response.aiter_bytes():
                _append_bounded_chunk(chunks, chunk, spec.max_response_bytes)
            return _finalize_coverage_bytes(response, bytes(chunks), spec)
    except HTTP_LIBRARY_ERRORS as exc:
        raise to_transport_error(exc) from exc
