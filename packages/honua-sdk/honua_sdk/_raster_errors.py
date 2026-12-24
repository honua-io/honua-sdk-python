"""Parsers for Honua raster admission (413/429), COG 501, and WCS OWS error payloads."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from html import unescape
from typing import Any
from urllib.parse import unquote

from ._masked_printing import print_without_credentials
from .errors import (
    CogUnsupportedDetails,
    HonuaCogUnsupportedError,
    HonuaHttpError,
    HonuaRasterBudgetError,
    HonuaRasterConcurrencyError,
    HonuaWcsExceptionError,
    RasterBudgetDetails,
    RasterPromotionHint,
    TerminalFailureReceipt,
    WcsExceptionDetails,
)

_RASTER_PROBLEM_TYPES = frozenset(
    {
        "https://honua.io/problems/raster-budget-exceeded",
        "https://honua.io/problems/raster-concurrency-exceeded",
    }
)
_RASTER_PROBLEM_CODES = frozenset({"RASTER_BUDGET_EXCEEDED", "RASTER_CONCURRENCY_EXCEEDED"})
_RASTER_SURFACES = frozenset({"imageserver", "wms", "ogc-coverages", "wcs", "cog", "zarr", "elevation", "raster"})
_COG_UNSUPPORTED_PROBLEM_TYPE = "https://honua.io/problems/cog-unsupported-capability"
_HTTP_PAYLOAD_TOO_LARGE = 413
_HTTP_TOO_MANY_REQUESTS = 429
_HTTP_NOT_IMPLEMENTED = 501

_OWS_EXCEPTION_RE = re.compile(r"<(?:[\w.-]+:)?Exception\b([^>]*)>", re.IGNORECASE)
_OWS_TEXT_RE = re.compile(
    r"<(?:[\w.-]+:)?ExceptionText\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?ExceptionText>",
    re.IGNORECASE,
)
_SERVICE_EXCEPTION_RE = re.compile(
    r"<(?:[\w.-]+:)?ServiceException\b([^>]*)>([\s\S]*?)</(?:[\w.-]+:)?ServiceException>",
    re.IGNORECASE,
)
_SERVICE_EXCEPTION_EMPTY_RE = re.compile(r"<(?:[\w.-]+:)?ServiceException\b([^>]*)/?>", re.IGNORECASE)
_XML_ATTR_RE = re.compile(r"""(\b[A-Za-z_][\w.-]*)\s*=\s*["']([^"']*)["']""")
_XML_TAG_RE = re.compile(r"<[^>]+>")
_BREACH_DETAIL_RE = re.compile(r"dimension=([^;\s]+);\s*requested=(\d+);\s*limit=(\d+)")
_PROMOTION_URL_RE = re.compile(r"/ogc/processes/(?:processes/)?([^/?#]+)/execution")


@print_without_credentials
@dataclass(frozen=True, slots=True)
class HttpErrorContext:
    """Shared HTTP error context passed into raster/protocol error builders."""

    status_code: int
    message: str
    body: Any | None
    request_id: str | None
    headers: Mapping[str, str]
    retry_after: float | None
    receipt: TerminalFailureReceipt
    error_code: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedOwsException:
    """Structured fields extracted from an OGC OWS ExceptionReport XML document."""

    code: str
    locator: str | None
    message: str


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _optional_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _parse_promotion_mapping(raw: object) -> RasterPromotionHint | None:
    if not isinstance(raw, Mapping):
        return None
    process_id = _optional_str(raw.get("processId")) or _optional_str(raw.get("process_id"))
    submit_url = _optional_str(raw.get("submitUrl")) or _optional_str(raw.get("submit_url"))
    guidance = _optional_str(raw.get("guidance"))
    if process_id is None and submit_url is None and guidance is None:
        return None
    return RasterPromotionHint(process_id=process_id, submit_url=submit_url, guidance=guidance)


def parse_xml_attributes(attr_text: str) -> dict[str, str]:
    """Parse XML tag attributes into a lowercased, entity-decoded dict."""
    return {name.lower(): unescape(val) for name, val in _XML_ATTR_RE.findall(attr_text)}


def strip_xml_tags(value: str) -> str:
    """Remove XML tags and decode entities from an element's text content."""
    return unescape(_XML_TAG_RE.sub("", value).strip())


def _parse_service_exception(xml_text: str) -> ParsedOwsException | None:
    match = _SERVICE_EXCEPTION_RE.search(xml_text)
    if match is not None:
        attrs = parse_xml_attributes(match.group(1))
        code = attrs.get("code") or attrs.get("exceptioncode") or "NoApplicableCode"
        locator = _optional_str(attrs.get("locator"))
        message = strip_xml_tags(match.group(2)) or f"The request failed with {code}."
        return ParsedOwsException(code=code, locator=locator, message=message)
    empty_match = _SERVICE_EXCEPTION_EMPTY_RE.search(xml_text)
    if empty_match is None:
        return None
    attrs = parse_xml_attributes(empty_match.group(1))
    code = attrs.get("code") or attrs.get("exceptioncode") or "NoApplicableCode"
    locator = _optional_str(attrs.get("locator"))
    return ParsedOwsException(code=code, locator=locator, message=f"The request failed with {code}.")


def parse_ows_exception(xml_text: str) -> ParsedOwsException | None:
    """Extract OWS ``Exception`` or WCS 1.x ``ServiceException`` fields from an XML payload."""
    match = _OWS_EXCEPTION_RE.search(xml_text)
    if match is None:
        return _parse_service_exception(xml_text)
    attrs = parse_xml_attributes(match.group(1))
    code = attrs.get("exceptioncode") or "NoApplicableCode"
    locator = _optional_str(attrs.get("locator"))
    text_match = _OWS_TEXT_RE.search(xml_text)
    if text_match is not None:
        message = strip_xml_tags(text_match.group(1)) or f"The request failed with {code}."
    else:
        message = f"The request failed with {code}."
    return ParsedOwsException(code=code, locator=locator, message=message)


def _is_raster_problem(body: Mapping[str, Any]) -> bool:
    if body.get("type") in _RASTER_PROBLEM_TYPES or body.get("code") in _RASTER_PROBLEM_CODES:
        return True
    if body.get("surface") in _RASTER_SURFACES:
        return True
    return "dimension" in body or "promotion" in body


def _parse_geoservices_details(
    details: object,
) -> tuple[str | None, int | None, int | None, RasterPromotionHint | None]:
    if not isinstance(details, list):
        return (None, None, None, None)
    dimension: str | None = None
    requested: int | None = None
    limit: int | None = None
    submit_url: str | None = None
    guidance: str | None = None
    for entry in details:
        if not isinstance(entry, str):
            continue
        breach = _BREACH_DETAIL_RE.search(entry)
        if breach is not None:
            dimension = breach.group(1)
            requested = int(breach.group(2))
            limit = int(breach.group(3))
            continue
        if entry.startswith("promotion="):
            submit_url = entry.removeprefix("promotion=").strip() or None
            continue
        if submit_url is not None and guidance is None and entry.strip():
            guidance = entry.strip()
    promotion: RasterPromotionHint | None = None
    if submit_url is not None or guidance is not None:
        proc_match = _PROMOTION_URL_RE.search(submit_url or "")
        process_id = unquote(proc_match.group(1)) if proc_match is not None else None
        promotion = RasterPromotionHint(process_id=process_id, submit_url=submit_url, guidance=guidance)
    return (dimension, requested, limit, promotion)


def _make_raster_budget_error(
    status_code: int,
    message: str,
    details: RasterBudgetDetails,
) -> HonuaRasterBudgetError:
    if status_code == _HTTP_TOO_MANY_REQUESTS:
        return HonuaRasterConcurrencyError(status_code, message, budget=details)
    return HonuaRasterBudgetError(status_code, message, budget=details)


def _budget_from_problem(ctx: HttpErrorContext, body: Mapping[str, Any]) -> HonuaRasterBudgetError:
    retry_after = ctx.retry_after
    body_retry = _optional_int(body.get("retryAfterSeconds"))
    if retry_after is None and body_retry is not None:
        retry_after = float(body_retry)
    details = RasterBudgetDetails(
        dimension=_optional_str(body.get("dimension")),
        requested=_optional_int(body.get("requested")),
        limit=_optional_int(body.get("limit")),
        promotion=_parse_promotion_mapping(body.get("promotion")),
        surface=_optional_str(body.get("surface")),
        operation=_optional_str(body.get("operation")),
        code=_optional_str(body.get("code")),
        body=ctx.body,
        request_id=ctx.request_id,
        headers=ctx.headers,
        error_code=ctx.error_code,
        retry_after=retry_after,
        receipt=ctx.receipt,
    )
    return _make_raster_budget_error(ctx.status_code, ctx.message, details)


def _budget_from_geoservices(ctx: HttpErrorContext, error_map: Mapping[str, Any]) -> HonuaRasterBudgetError | None:
    dimension, requested, limit, promotion = _parse_geoservices_details(error_map.get("details"))
    if dimension is None and promotion is None:
        return None
    details = RasterBudgetDetails(
        dimension=dimension,
        requested=requested,
        limit=limit,
        promotion=promotion,
        surface="imageserver",
        code="RASTER_CONCURRENCY_EXCEEDED" if ctx.status_code == _HTTP_TOO_MANY_REQUESTS else "RASTER_BUDGET_EXCEEDED",
        body=ctx.body,
        request_id=ctx.request_id,
        headers=ctx.headers,
        error_code=ctx.error_code,
        retry_after=ctx.retry_after,
        receipt=ctx.receipt,
    )
    return _make_raster_budget_error(ctx.status_code, ctx.message, details)


def _budget_from_ows(ctx: HttpErrorContext, parsed: ParsedOwsException) -> HonuaRasterBudgetError:
    details = RasterBudgetDetails(
        dimension=parsed.locator,
        surface="wcs",
        code="RASTER_CONCURRENCY_EXCEEDED" if ctx.status_code == _HTTP_TOO_MANY_REQUESTS else "RASTER_BUDGET_EXCEEDED",
        exception_code=parsed.code,
        body=ctx.body,
        request_id=ctx.request_id,
        headers=ctx.headers,
        error_code=ctx.error_code,
        retry_after=ctx.retry_after,
        receipt=ctx.receipt,
    )
    return _make_raster_budget_error(ctx.status_code, parsed.message, details)


def _cog_unsupported_from_problem(ctx: HttpErrorContext, body: Mapping[str, Any]) -> HonuaCogUnsupportedError | None:
    code = _optional_str(body.get("code"))
    is_cog_problem = body.get("type") == _COG_UNSUPPORTED_PROBLEM_TYPE or (code is not None and code.startswith("COG_"))
    if not is_cog_problem:
        return None
    details = CogUnsupportedDetails(
        code=code,
        disposition=_optional_str(body.get("disposition")),
        promotion=_parse_promotion_mapping(body.get("promotion")),
        body=ctx.body,
        request_id=ctx.request_id,
        headers=ctx.headers,
        receipt=ctx.receipt,
    )
    return HonuaCogUnsupportedError(ctx.status_code, ctx.message, details=details)


def _build_mapping_raster_error(ctx: HttpErrorContext, body: Mapping[str, Any]) -> HonuaHttpError | None:
    if ctx.status_code == _HTTP_NOT_IMPLEMENTED:
        return _cog_unsupported_from_problem(ctx, body)
    error_map = body.get("error")
    if isinstance(error_map, Mapping) and ctx.status_code in (_HTTP_PAYLOAD_TOO_LARGE, _HTTP_TOO_MANY_REQUESTS):
        return _budget_from_geoservices(ctx, error_map)
    if ctx.status_code in (_HTTP_PAYLOAD_TOO_LARGE, _HTTP_TOO_MANY_REQUESTS) and _is_raster_problem(body):
        return _budget_from_problem(ctx, body)
    return None


def _build_text_raster_error(ctx: HttpErrorContext, body: str) -> HonuaHttpError | None:
    parsed_ows = parse_ows_exception(body)
    if parsed_ows is None:
        return None
    if ctx.status_code in (_HTTP_PAYLOAD_TOO_LARGE, _HTTP_TOO_MANY_REQUESTS):
        return _budget_from_ows(ctx, parsed_ows)
    return HonuaWcsExceptionError(
        ctx.status_code,
        parsed_ows.message,
        details=WcsExceptionDetails(
            exception_code=parsed_ows.code,
            locator=parsed_ows.locator,
            body=ctx.body,
            request_id=ctx.request_id,
            headers=ctx.headers,
            receipt=ctx.receipt,
        ),
    )


def build_specialized_raster_error(ctx: HttpErrorContext) -> HonuaHttpError | None:
    """Return a specialized raster/COG/WCS error when the response carries one, else ``None``."""
    body = ctx.body
    if isinstance(body, Mapping):
        return _build_mapping_raster_error(ctx, body)
    if isinstance(body, str):
        return _build_text_raster_error(ctx, body)
    return None
