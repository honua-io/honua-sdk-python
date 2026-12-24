"""OData reads whose URL is too long, sent in the body of a batch request."""

from __future__ import annotations

from urllib.parse import quote, urlencode

import httpx

from ._http import MAX_QUERY_URL_LENGTH, build_response_error, to_http_error
from ._json_pages import JsonObject, JsonPageRequest
from ._responses import parse_json_response_body
from ._retry_core import ReadBody, batched_answer, is_batched_read

_SERVICE_ROOT = "/odata/"
_BATCH_ENDPOINT = "$batch"
_READ_ID = "1"


def in_batch_if_long(request: JsonPageRequest, base_url: str) -> JsonPageRequest:
    """Return *request*, or the batch request that carries it when its URL is too long to send."""
    query = urlencode(request.params or {}, doseq=True, quote_via=quote)
    host = "" if httpx.URL(request.url).is_absolute_url else base_url.rstrip("/")
    if len(f"{host}{request.url}?{query}") <= MAX_QUERY_URL_LENGTH:
        return request
    before_root, _, resource = request.url.rpartition(_SERVICE_ROOT)
    read = {"id": _READ_ID, "method": request.method, "url": f"{resource}?{query}"}
    return JsonPageRequest("POST", f"{before_root}{_SERVICE_ROOT}{_BATCH_ENDPOINT}", None, ReadBody(requests=[read]))


def parse_read(response: httpx.Response) -> JsonObject:
    """Return the JSON object that a read answered with, sent as a GET or in a batch request.

    Raises:
        HonuaHttpError: The read was refused, also when the batch request around it succeeded.
    """
    payload = parse_json_response_body(response)
    if not is_batched_read(response.request):
        return payload
    read = batched_answer(response)
    if read is None:
        raise build_response_error(response, "The batch request holds one read, but its answer does not.")
    read.request = response.request
    if not read.is_success:
        raise to_http_error(read)
    return parse_json_response_body(read)


__all__ = ["in_batch_if_long", "parse_read"]
