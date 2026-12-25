"""Shared bounded HTTP response readers and request-kwargs builders."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import Any

import httpx

from . import _endpoints
from ._call_options import apply_call_options
from ._http import _ensure_same_origin_continuation, encode_request_path, join_base_path
from ._query_dispatch import merge_request_headers
from ._retry_core import READ_REQUEST_EXTENSION, REPEATABLE_WRITE_EXTENSION, ReadBody, ReadForm, RepeatableWrite
from .errors import HonuaError

DEFAULT_MAX_ERROR_BODY_BYTES = 65_536


def validate_positive_byte_budget(
    value: int,
    field_name: str = "max_bytes",
    error_cls: type[Exception] = ValueError,
) -> int:
    """Validate that a byte budget is a strict positive integer."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise error_cls(f"{field_name} must be a positive integer.")
    return value


class _PrefixSyncStream(httpx.SyncByteStream):
    def __init__(self, prefix: bytes, remaining: Iterator[bytes], orig_stream: httpx.SyncByteStream) -> None:
        self._prefix = prefix
        self._remaining = remaining
        self._orig_stream = orig_stream

    def __iter__(self) -> Iterator[bytes]:
        if self._prefix:
            yield self._prefix
        yield from self._remaining

    def close(self) -> None:
        self._orig_stream.close()


class _PrefixAsyncStream(httpx.AsyncByteStream):
    def __init__(self, prefix: bytes, remaining: AsyncIterator[bytes], orig_stream: httpx.AsyncByteStream) -> None:
        self._prefix = prefix
        self._remaining = remaining
        self._orig_stream = orig_stream

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self._prefix:
            yield self._prefix
        async for chunk in self._remaining:
            yield chunk

    async def aclose(self) -> None:
        await self._orig_stream.aclose()


def _is_head_response(response: httpx.Response) -> bool:
    req = getattr(response, "_request", None)
    return isinstance(req, httpx.Request) and req.method.upper() == "HEAD"


def _validate_content_length_bound(response: httpx.Response, max_bytes: int) -> None:
    if _is_head_response(response):
        return
    raw_len = response.headers.get("content-length")
    if raw_len is None:
        return
    try:
        declared = int(raw_len.strip())
    except ValueError:
        return
    if declared > max_bytes:
        raise HonuaError(f"Response exceeded {max_bytes}-byte limit (Content-Length={declared}).")


def _check_buffered_bound(response: httpx.Response, max_bytes: int) -> bytes | None:
    _validate_content_length_bound(response, max_bytes)
    if not hasattr(response, "_content"):
        return None
    raw = bytes(response._content)
    if len(raw) > max_bytes:
        raise HonuaError(f"Response exceeded {max_bytes}-byte limit.")
    return raw


def _read_bounded(response: httpx.Response, max_bytes: int) -> bytes:
    """Stream *response* up to *max_bytes*, raising :class:`HonuaError` on overflow."""
    buffered = _check_buffered_bound(response, max_bytes)
    if buffered is not None:
        return buffered
    buf = bytearray()
    for chunk in response.iter_bytes():
        if len(buf) + len(chunk) > max_bytes:
            raise HonuaError(f"Response exceeded {max_bytes}-byte limit.")
        buf.extend(chunk)
    result = bytes(buf)
    response._content = result
    return result


async def _read_bounded_async(response: httpx.Response, max_bytes: int) -> bytes:
    """Async twin of :func:`_read_bounded`."""
    buffered = _check_buffered_bound(response, max_bytes)
    if buffered is not None:
        return buffered
    buf = bytearray()
    async for chunk in response.aiter_bytes():
        if len(buf) + len(chunk) > max_bytes:
            raise HonuaError(f"Response exceeded {max_bytes}-byte limit.")
        buf.extend(chunk)
    result = bytes(buf)
    response._content = result
    return result


def _append_bounded_error(buf: bytearray, chunk: bytes, max_bytes: int) -> bool:
    remaining = max_bytes - len(buf)
    if remaining <= 0:
        return True
    buf.extend(chunk[:remaining])
    return len(buf) >= max_bytes


def _read_error_body(response: httpx.Response, max_bytes: int = DEFAULT_MAX_ERROR_BODY_BYTES) -> bytes:
    """Read at most *max_bytes* of an error response body and attach it to *response*."""
    if hasattr(response, "_content"):
        response._content = bytes(response.read()[:max_bytes])
        return response._content
    buf = bytearray()
    for chunk in response.iter_bytes():
        if _append_bounded_error(buf, chunk, max_bytes):
            break
    response._content = bytes(buf)
    return response._content


async def _read_error_body_async(response: httpx.Response, max_bytes: int = DEFAULT_MAX_ERROR_BODY_BYTES) -> bytes:
    """Async twin of :func:`_read_error_body`."""
    if hasattr(response, "_content"):
        response._content = bytes((await response.aread())[:max_bytes])
        return response._content
    buf = bytearray()
    async for chunk in response.aiter_bytes():
        if _append_bounded_error(buf, chunk, max_bytes):
            break
    response._content = bytes(buf)
    return response._content


async def _empty_async_iter() -> AsyncIterator[bytes]:
    if False:  # pragma: no cover
        yield b""


def _decode_small_wire_payload(response: httpx.Response, raw_bytes: bytes, max_bytes: int) -> bytes | None:
    encoding = response.headers.get("content-encoding", "").strip().lower()
    if not encoding or encoding == "identity":
        return raw_bytes
    probe = httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(raw_bytes))
    buf = bytearray()
    try:
        for chunk in probe.iter_bytes():
            buf.extend(chunk)
            if len(buf) > max_bytes:
                return None
    except httpx.DecodingError:
        return None
    return bytes(buf)


def _apply_decoded_envelope(response: httpx.Response, raw_bytes: bytes, max_bytes: int) -> bool:
    decoded = _decode_small_wire_payload(response, raw_bytes, max_bytes)
    if decoded is None:
        return False
    response._content = decoded
    response._num_bytes_downloaded = len(raw_bytes)
    response.is_stream_consumed = True
    response.is_closed = True
    return True


def _read_envelope_bounded(response: httpx.Response, max_bytes: int = DEFAULT_MAX_ERROR_BODY_BYTES) -> None:
    """Buffer *response* only if its stream fits within *max_bytes*; otherwise preserve stream."""
    if hasattr(response, "_content") or not isinstance(response.stream, httpx.SyncByteStream):
        return
    orig_stream = response.stream
    raw_iter = iter(orig_stream)
    buf = bytearray()
    for chunk in raw_iter:
        buf.extend(chunk)
        if len(buf) > max_bytes:
            response.stream = _PrefixSyncStream(bytes(buf), raw_iter, orig_stream)
            return
    raw_bytes = bytes(buf)
    if _apply_decoded_envelope(response, raw_bytes, max_bytes):
        orig_stream.close()
    else:
        response.stream = _PrefixSyncStream(raw_bytes, iter(()), orig_stream)


async def _read_envelope_bounded_async(
    response: httpx.Response,
    max_bytes: int = DEFAULT_MAX_ERROR_BODY_BYTES,
) -> None:
    """Async twin of :func:`_read_envelope_bounded`."""
    if hasattr(response, "_content") or not isinstance(response.stream, httpx.AsyncByteStream):
        return
    orig_stream = response.stream
    raw_iter = aiter(orig_stream)
    buf = bytearray()
    async for chunk in raw_iter:
        buf.extend(chunk)
        if len(buf) > max_bytes:
            response.stream = _PrefixAsyncStream(bytes(buf), raw_iter, orig_stream)
            return
    raw_bytes = bytes(buf)
    if _apply_decoded_envelope(response, raw_bytes, max_bytes):
        await orig_stream.aclose()
    else:
        response.stream = _PrefixAsyncStream(raw_bytes, _empty_async_iter(), orig_stream)


def resolve_client_request_url(base_url: httpx.URL, path: str) -> httpx.URL:
    """Resolve *path* against *base_url*, enforcing same-origin on absolute continuations."""
    parsed_path = httpx.URL(path)
    if parsed_path.is_absolute_url:
        _ensure_same_origin_continuation(parsed_path, base_url)
        return parsed_path
    return base_url.copy_with(raw_path=encode_request_path(join_base_path(base_url, path)))


def _attach_request_body(kwargs: dict[str, Any], opts: Mapping[str, Any]) -> None:
    files = opts.get("files")
    data = opts.get("data")
    if files is not None or data is not None:
        if files is not None:
            kwargs["files"] = files
        if data is not None:
            kwargs["data"] = data
    elif opts.get("content") is not None:
        kwargs["content"] = opts["content"]
    elif "json_body" in opts:
        kwargs["json"] = opts["json_body"]


def _names_one_odata_entity(url: httpx.URL) -> bool:
    """Whether *url* ends in a key, as ``Layers(7)`` does.

    The options of a connected address choose rows and columns of another collection, so only ``$format`` applies.
    """
    return url.path.endswith(")")


def _with_default_params(client: Any, url: httpx.URL, params: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return the ``url`` and ``params`` of a call, with the parameters that every request of *client* carries."""
    defaults: Mapping[str, str] = getattr(client, "_default_params", {})
    if _names_one_odata_entity(url):
        defaults = {name: value for name, value in defaults.items() if name == "$format" or not name.startswith("$")}
    named = {str(name).lower() for name in (*url.params, *(params or {}))}
    missing = {name: value for name, value in defaults.items() if name.lower() not in named}
    if missing and not params and url.query:
        return {"url": url.copy_merge_params(missing), "params": None}
    return {"url": url, "params": {**missing, **(params or {})} if missing else params}


def build_client_request_kwargs(
    client: Any,
    method_and_path: tuple[str, str],
    opts: Mapping[str, Any],
) -> dict[str, Any]:
    """Assemble shared httpx request kwargs (URL, timeout, headers, retry extensions, body)."""
    method, path = method_and_path
    kwargs: dict[str, Any] = {
        "method": method,
        **_with_default_params(client, resolve_client_request_url(client._base_url, path), opts.get("params")),
        "headers": opts.get("headers"),
    }
    _attach_request_body(kwargs, opts)
    if isinstance(opts.get("data"), ReadForm) or isinstance(opts.get("json_body"), ReadBody):
        kwargs["extensions"] = {READ_REQUEST_EXTENSION: True}
        # Following a redirect can turn the POST into a GET without its filter.
        kwargs["follow_redirects"] = False
    elif isinstance(opts.get("json_body"), RepeatableWrite):
        kwargs["extensions"] = {REPEATABLE_WRITE_EXTENSION: True}
    elif opts.get("follow_redirects") is not None:
        kwargs["follow_redirects"] = opts["follow_redirects"]
    apply_call_options(kwargs, client, opts.get("timeout"))
    return kwargs


def prepare_stream_request_kwargs(
    client: Any,
    method_and_path: tuple[str, str],
    options: Mapping[str, Any],
) -> dict[str, Any]:
    """Assemble ``httpx.Client.stream`` / ``AsyncClient.stream`` kwargs from ``StreamRequestOptions``."""
    merged_headers = merge_request_headers(options.get("headers"), options.get("extra_headers"), None)
    req_opts: dict[str, Any] = {
        "params": options.get("params"),
        "headers": merged_headers,
        "timeout": options.get("timeout"),
        "follow_redirects": options.get("follow_redirects"),
    }
    request_kwargs = build_client_request_kwargs(client, method_and_path, req_opts)
    extensions = options.get("extensions")
    if extensions:
        merged_ext = dict(request_kwargs.get("extensions") or {})
        merged_ext.update(extensions)
        request_kwargs["extensions"] = merged_ext
    return request_kwargs


def prepare_columnar_stream(
    client: Any,
    target: tuple[Any, int],
    options: Mapping[str, Any],
) -> tuple[dict[str, Any], int]:
    """Prepare bounded streaming request kwargs and max byte cap for columnar queries."""
    service_id, layer_id = target
    prep = _endpoints.prepare_columnar_query_request(service_id, layer_id, options=options)
    max_bytes = _endpoints.resolve_columnar_max_bytes(options)
    req_opts = {
        "params": prep.params,
        "data": prep.data,
        "headers": merge_request_headers(prep.headers, options.get("extra_headers"), None),
        "timeout": options.get("timeout"),
    }
    kwargs = build_client_request_kwargs(client, (prep.method, prep.path), req_opts)
    return kwargs, max_bytes
