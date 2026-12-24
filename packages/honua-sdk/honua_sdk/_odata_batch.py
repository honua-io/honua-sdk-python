"""OData reads whose URL is too long, sent in the body of a batch request."""

from __future__ import annotations

from urllib.parse import quote, urlencode

import httpx

from ._http import MAX_QUERY_URL_LENGTH, build_response_error, to_http_error
from ._json_pages import JsonObject, JsonPageRequest
from ._responses import parse_json_response_body
from ._retry_core import ReadBody, batched_answer, is_batched_read

_BATCH_ENDPOINT = "$batch"
_READ_ID = "1"


def in_batch_if_long(service_root: str, request: JsonPageRequest, base_url: str) -> JsonPageRequest:
    """Return *request*, or the batch request that carries it when its URL is too long to send.

    ``service_root`` is the path of the OData service under ``base_url``.
    """
    query = urlencode(httpx.QueryParams(dict(request.params or {})).multi_items(), quote_via=quote)
    server_url = base_url.rstrip("/")
    is_absolute = httpx.URL(request.url).is_absolute_url
    url = request.url if is_absolute else f"{server_url}{request.url}"
    root_url = f"{server_url}{service_root.rstrip('/')}/"
    if len(f"{url}?{query}") <= MAX_QUERY_URL_LENGTH or not url.startswith(root_url):
        return request
    batch_url = f"{root_url if is_absolute else root_url.removeprefix(server_url)}{_BATCH_ENDPOINT}"
    read = {"id": _READ_ID, "method": request.method, "url": f"{url.removeprefix(root_url)}?{query}"}
    return JsonPageRequest("POST", batch_url, None, ReadBody(requests=[read]))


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
