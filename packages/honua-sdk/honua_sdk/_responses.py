"""One decoder for each kind of response body, so that a bad answer never looks like an empty result.

* :func:`decode_json` for JSON answers, and :func:`parse_json_response_body` for the
  same answers in the SDK's ``dict`` form.
* :func:`parse_json_or_text_response_body` for the readiness probe, which answers with either.
* :func:`check_content` for images, tiles, attachments, exports, XML and other content.
* :func:`required_rows`, :func:`with_rows`, :func:`decode_model` and
  :func:`decode_model_list` for the parts of a decoded answer.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

import httpx

from ._http import (
    build_response_error,
    declares_failure,
    describe_failure,
    raise_for_error_envelope,
)
from ._raster_errors import parse_ows_exception
from .errors import HonuaResponseError

_ModelT = TypeVar("_ModelT")

_HTML_MEDIA_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_HTML_START = re.compile(rb"\s*(?:<\?xml[^>]*>\s*)?<(?:!doctype\s+html|html)\b", re.IGNORECASE)
_XML_REPORT = re.compile(rb"<(?:[\w.-]+:)?(?:Service)?ExceptionReport\b")
_ZERO_QUALITY = re.compile(r"\s*q\s*=\s*0(?:\.0*)?\s*")
_SNIFFED_BYTES = 1024
_FORMAT_PARAMETERS = frozenset({"f", "format", "infoformat", "info_format", "outputformat"})
_WEB_PAGE_MESSAGE = "The server returned a web page instead of the requested content."
_NO_CONTENT_STATUSES = frozenset({204, 205})
_JSON_PARSE_ERRORS = (ValueError, RecursionError)
_MODEL_PARSE_ERRORS = (TypeError, KeyError, ValueError, AttributeError)


def parse_json_response_body(response: httpx.Response) -> dict[str, Any]:
    """Return the JSON object in *response*, or raise when the answer is an error or not JSON.

    A JSON array or scalar comes back as ``{"data": <value>}``. An empty body
    comes back as ``{}``, except for a ``GET``, which must answer with JSON.
    """
    if not response.content:
        if response.status_code not in _NO_CONTENT_STATUSES and _request_method(response) == "GET":
            raise build_response_error(response, "The server returned an empty response where JSON was expected.")
        return {}
    payload = decode_json(response)
    return dict(payload) if isinstance(payload, Mapping) else {"data": payload}


def decode_json(response: httpx.Response) -> Any:
    """Return the JSON value in *response*, or raise when the answer is an error or not JSON."""
    if _is_html(response, response.content):
        raise build_response_error(response, _WEB_PAGE_MESSAGE)
    try:
        payload = response.json()
    except _JSON_PARSE_ERRORS as error:
        raise build_response_error(response, "The server returned a response that is not JSON.") from error
    if isinstance(payload, Mapping):
        raise_for_error_envelope(response, payload)
        if _media_type(response) == "application/problem+json":
            raise build_response_error(response, describe_failure(payload) or "The server reported a problem.", payload)
    return payload


def parse_json_or_text_response_body(response: httpx.Response) -> dict[str, Any]:
    """Return the JSON object in *response*, or ``{"raw": <text>}`` for a plain-text answer."""
    if not response.content or _is_html(response, response.content) or _media_type(response) != "text/plain":
        return parse_json_response_body(response)
    return {"raw": response.text}


def check_content(response: httpx.Response, content: bytes | None = None) -> None:
    """Raise when *response* carries an error report or a web page instead of the requested content.

    Give *content* for a streamed response: the whole body, or its first part.
    A download with a ``Content-Disposition`` header is a stored file: its
    content is the caller's own, whatever it looks like.
    """
    body = response.content if content is None else content
    if "content-disposition" in response.headers:
        return
    if _is_html(response, body):
        if not _asked_for_html(response):
            raise build_response_error(response, _WEB_PAGE_MESSAGE, _text(body))
        return
    if "json" in _media_type(response) or body.lstrip()[:1] == b"{":
        try:
            payload = json.loads(body)
        except _JSON_PARSE_ERRORS:
            return
        if isinstance(payload, Mapping):
            raise_for_error_envelope(response, payload)
    elif body.lstrip()[:1] == b"<" and _XML_REPORT.search(body[:_SNIFFED_BYTES]):
        report = parse_ows_exception(_text(body))
        if report is not None:
            raise build_response_error(response, f"{report.code}: {report.message}", _text(body))


def required_rows(payload: Any, key: str) -> list[Any]:
    """Return the list under *key* of a decoded list or query answer."""
    members = payload if isinstance(payload, Mapping) else {}
    rows = members.get(key)
    if isinstance(rows, list):
        return rows
    message = describe_failure(members) if declares_failure(members) else None
    message = message or f"The response has no `{key}` list."
    raise HonuaResponseError(200, message, body=payload)


def with_rows(payload: dict[str, Any], key: str) -> dict[str, Any]:
    """Return *payload*, or raise when it has no list under *key*."""
    required_rows(payload, key)
    return payload


def decode_model(parse: Callable[[Any], _ModelT], payload: Any) -> _ModelT:
    """Return ``parse(payload)``, or raise :class:`HonuaResponseError` when the payload does not fit the model."""
    try:
        return parse(payload)
    except _MODEL_PARSE_ERRORS as error:
        model = getattr(getattr(parse, "__self__", None), "__name__", None) or "the expected model"
        raise HonuaResponseError(200, f"The response does not match {model}: {error}", body=payload) from error


def decode_model_list(parse: Callable[[Any], _ModelT], rows: Any) -> list[_ModelT]:
    """Return ``parse(row)`` for each row, or raise :class:`HonuaResponseError` when *rows* is not a list."""
    if not isinstance(rows, list):
        raise HonuaResponseError(200, "The response is not a list.", body=rows)
    return [decode_model(parse, row) for row in rows]


def _is_html(response: httpx.Response, body: bytes) -> bool:
    return _media_type(response) in _HTML_MEDIA_TYPES or _HTML_START.match(body[:_SNIFFED_BYTES]) is not None


def _text(body: bytes) -> str:
    return body.decode("utf-8", errors="replace")


def _media_type(response: httpx.Response) -> str:
    content_type: str = response.headers.get("content-type", "")
    return content_type.partition(";")[0].strip().lower()


def _asked_for_html(response: httpx.Response) -> bool:
    request = _request(response)
    if request is None:
        return False
    accepted = request.headers.get("accept", "").lower().split(",")
    if any(_accepts_html(media_range) for media_range in accepted):
        return True
    if request.url.path.lower().endswith((".html", ".htm")):
        return True
    parameters = request.url.params.multi_items()
    return any(name.lower() in _FORMAT_PARAMETERS and "html" in value.lower() for name, value in parameters)


def _accepts_html(media_range: str) -> bool:
    media_type, *parameters = media_range.split(";")
    return media_type.strip() in _HTML_MEDIA_TYPES and not any(map(_ZERO_QUALITY.fullmatch, parameters))


def _request_method(response: httpx.Response) -> str | None:
    request = _request(response)
    return None if request is None else request.method.upper()


def _request(response: httpx.Response) -> httpx.Request | None:
    # ``Response.request`` raises when the response was built without one.
    return getattr(response, "_request", None)


__all__ = [
    "check_content",
    "decode_json",
    "decode_model",
    "decode_model_list",
    "parse_json_or_text_response_body",
    "parse_json_response_body",
    "required_rows",
    "with_rows",
]
