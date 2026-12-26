"""Shared failure receipt dataclasses and HTTP/gRPC metadata extractors."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, TypeAlias

from ._json_parse_errors import JSON_PARSE_ERRORS
from ._masked_printing import print_without_credentials
from ._redaction import is_credential_name, redact_text


class FailureKind(StrEnum):
    """Stable failure classes shared across Honua transports."""

    UNKNOWN = "unknown"
    AUTHENTICATION = "authentication"
    AUTHORIZATION = "authorization"
    NOT_FOUND = "not-found"
    VALIDATION = "validation"
    CONFLICT = "conflict"
    THROTTLED = "throttled"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True)
class FieldFailure:
    """One field- or item-addressable failure."""

    code: str | None = None
    severity: str | None = None
    path: str | None = None
    field_id: str | None = None
    item_index: int | None = None
    message: str | None = None


ProtocolValues: TypeAlias = Mapping[str, tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class ProtocolMetadata:
    """Safe protocol metadata, separated into initial headers and trailers."""

    initial: ProtocolValues
    trailing: ProtocolValues


@print_without_credentials
@dataclass(frozen=True, slots=True)
class TerminalFailureReceipt:
    """Machine-actionable terminal failure data retained without flattening."""

    transport_status: int | None
    protocol_code: str | None
    kind: FailureKind
    code: str
    retryable: bool
    retry_after_seconds: float | None
    correlation_id: str | None
    field_errors: tuple[FieldFailure, ...]
    protocol_metadata: ProtocolMetadata


_HTTP_KINDS = {
    400: FailureKind.VALIDATION,
    401: FailureKind.AUTHENTICATION,
    403: FailureKind.AUTHORIZATION,
    404: FailureKind.NOT_FOUND,
    409: FailureKind.CONFLICT,
    412: FailureKind.CONFLICT,
    422: FailureKind.VALIDATION,
    428: FailureKind.CONFLICT,
    429: FailureKind.THROTTLED,
    498: FailureKind.AUTHENTICATION,
    499: FailureKind.AUTHENTICATION,
}
_RETRYABLE_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504})
_SERVER_ERROR_MIN = 500


def _metadata(values: Mapping[str, Any] | None) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for key, value in (values or {}).items():
        normalized = str(key).lower()
        if is_credential_name(normalized):
            continue
        sequence = value if isinstance(value, (list, tuple)) else (value,)
        result[normalized] = tuple(
            redact_text(item.decode("utf-8", errors="replace") if isinstance(item, bytes) else str(item))
            for item in sequence
        )
    return result


def _first(metadata: ProtocolValues, *keys: str) -> str | None:
    for key in keys:
        values = metadata.get(key)
        if values:
            return values[0]
    return None


def _kind(value: object, fallback: FailureKind) -> FailureKind:
    if isinstance(value, str):
        try:
            return FailureKind(value)
        except ValueError:
            pass
    return fallback


def _http_kind(code: int, transport_status: int) -> FailureKind:
    kind = _HTTP_KINDS.get(code)
    if kind is not None:
        return kind
    if code in _RETRYABLE_HTTP_CODES or transport_status >= _SERVER_ERROR_MIN:
        return FailureKind.UNAVAILABLE
    return FailureKind.UNKNOWN


def _grpc_kind(code: int) -> FailureKind:
    return {
        16: FailureKind.AUTHENTICATION,
        7: FailureKind.AUTHORIZATION,
        5: FailureKind.NOT_FOUND,
        3: FailureKind.VALIDATION,
        6: FailureKind.CONFLICT,
        10: FailureKind.CONFLICT,
        8: FailureKind.THROTTLED,
        4: FailureKind.UNAVAILABLE,
        14: FailureKind.UNAVAILABLE,
    }.get(code, FailureKind.UNKNOWN)


def _default_code(kind: FailureKind) -> str:
    return {
        FailureKind.AUTHENTICATION: "authentication_required",
        FailureKind.AUTHORIZATION: "permission_denied",
        FailureKind.NOT_FOUND: "resource_not_found",
        FailureKind.VALIDATION: "validation_failed",
        FailureKind.CONFLICT: "resource_conflict",
        FailureKind.THROTTLED: "rate_limit_exceeded",
        FailureKind.UNAVAILABLE: "service_unavailable",
    }.get(kind, "unknown_failure")


def _masked_text(value: object) -> str | None:
    return redact_text(value) if isinstance(value, str) else None


def _field_errors(value: object) -> tuple[FieldFailure, ...]:
    failures: list[FieldFailure] = []
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, Mapping):
                continue
            failures.append(
                FieldFailure(
                    code=_masked_text(item.get("code")),
                    severity=_masked_text(item.get("severity")),
                    path=_masked_text(item.get("path")),
                    field_id=_masked_text(item.get("fieldId")),
                    item_index=item.get("itemIndex") if isinstance(item.get("itemIndex"), int) else None,
                    message=_masked_text(item.get("message")),
                )
            )
    elif isinstance(value, Mapping):
        for name, messages in value.items():
            field_id = redact_text(str(name))
            if isinstance(messages, list):
                failures.extend(
                    FieldFailure(path=field_id, field_id=field_id, message=redact_text(message))
                    for message in messages
                    if isinstance(message, str)
                )
    return tuple(failures)


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None


def _declared_http_retryable(body_value: object, header_value: str | None) -> bool | None:
    normalized = header_value.strip().lower() if header_value is not None else None
    if normalized == "false":
        return False
    if isinstance(body_value, bool):
        return body_value
    if normalized == "true":
        return True
    return None


def _http_failure_receipt(  # noqa: PLR0913 - explicit carriers prevent receipt data loss
    *,
    transport_status: int,
    body: Any | None,
    headers: Mapping[str, Any] | None,
    protocol_code: int | None = None,
    retry_after_seconds: float | None = None,
    correlation_id: str | None = None,
) -> TerminalFailureReceipt:
    root = body if isinstance(body, Mapping) else {}
    error = root.get("error")
    source = error if isinstance(error, Mapping) else root
    classification_code = protocol_code if protocol_code is not None else transport_status
    kind = _kind(source.get("kind"), _http_kind(classification_code, transport_status))
    declared_code = source.get("machineCode") or source.get("code")
    code = _masked_text(declared_code) or _default_code(kind)
    safe_headers = _metadata(headers)
    header_retryable = _first(safe_headers, "honua-retryable", "honua-error-retryable")
    declared_retryable = _declared_http_retryable(source.get("retryable"), header_retryable)
    retryable = (
        declared_retryable
        if declared_retryable is not None
        else classification_code in _RETRYABLE_HTTP_CODES or transport_status in _RETRYABLE_HTTP_CODES
    )
    correlation_id = (
        source.get("correlationId")
        or root.get("correlationId")
        or _first(safe_headers, "x-correlation-id", "honua-request-id", "x-request-id", "honua-correlation-id")
        or correlation_id
    )
    declared_retry_after = _number(source.get("retryAfterSeconds"))
    return TerminalFailureReceipt(
        transport_status=transport_status,
        protocol_code=str(protocol_code) if protocol_code is not None else None,
        kind=kind,
        code=code,
        retryable=retryable,
        retry_after_seconds=(declared_retry_after if declared_retry_after is not None else retry_after_seconds),
        correlation_id=_masked_text(correlation_id),
        field_errors=_field_errors(source.get("errors") or root.get("errors")),
        protocol_metadata=ProtocolMetadata(initial=safe_headers, trailing={}),
    )


def _grpc_code_number(code: Any) -> int:
    value = getattr(code, "value", code)
    if isinstance(value, tuple):
        value = value[0]
    return value if isinstance(value, int) else 2


def _grpc_failure_receipt(
    code: Any,
    initial_metadata: Mapping[str, Any] | None,
    trailing_metadata: Mapping[str, Any] | None,
) -> TerminalFailureReceipt:
    number = _grpc_code_number(code)
    initial = _metadata(initial_metadata)
    trailing = _metadata(trailing_metadata)
    declared_kind = _first(trailing, "honua-error-kind") or _first(initial, "honua-error-kind")
    kind = _kind(declared_kind, _grpc_kind(number))
    machine_code = _first(trailing, "honua-error-code") or _first(initial, "honua-error-code")
    declared_retryable = _first(trailing, "honua-retryable", "honua-error-retryable") or _first(
        initial, "honua-retryable", "honua-error-retryable"
    )
    retryable = declared_retryable == "true" if declared_retryable in ("true", "false") else number in (4, 8, 10, 14)
    retry_after = _number_from_string(_first(trailing, "retry-after") or _first(initial, "retry-after"))
    details = _first(trailing, "honua-error-details") or _first(initial, "honua-error-details")
    try:
        errors: object = json.loads(details) if details else None
    except JSON_PARSE_ERRORS:
        errors = None
    return TerminalFailureReceipt(
        transport_status=None,
        protocol_code=str(number),
        kind=kind,
        code=machine_code or _default_code(kind),
        retryable=retryable,
        retry_after_seconds=retry_after,
        correlation_id=_first(trailing, "x-correlation-id", "honua-request-id", "x-request-id", "honua-correlation-id")
        or _first(initial, "x-correlation-id", "honua-request-id", "x-request-id", "honua-correlation-id"),
        field_errors=_field_errors(errors),
        protocol_metadata=ProtocolMetadata(initial=initial, trailing=trailing),
    )


def _number_from_string(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        return _number(float(value))
    except ValueError:
        return None
