"""What a redirect may take from the configured origin to another one."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import unquote_plus

import httpx

from ._redaction import authorizes_a_request
from .errors import HonuaError

REQUESTS_WITHOUT_A_BODY = frozenset({"GET", "HEAD", "OPTIONS"})
_HEADERS_FOR_ANY_ORIGIN = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "cache-control",
        "connection",
        "host",
        "if-match",
        "if-modified-since",
        "if-none-match",
        "if-range",
        "if-unmodified-since",
        "range",
        "traceparent",
        "tracestate",
        "user-agent",
    }
)
_LISTS_PAGED_BY_TOKEN = frozenset({"collections", "items", "search"})
_FEATURE_WRITES = re.compile(r"/odata/|/(?:ogc/features|stac)/collections/|/(?:Feature|Map)Server/", re.IGNORECASE)
_MIN_CREDENTIAL_LENGTH_INSIDE_TEXT = 8
#: Holds the credentials in the address of a request.
ADDRESS_CREDENTIALS_EXTENSION = "honua_address_credentials"
#: Holds the method of a request that may have a body. A redirect can turn it into a GET.
_FIRST_METHOD_EXTENSION = "honua_first_method"


def is_credential_parameter(name: str, path: str) -> bool:
    """Whether the query or form parameter *name* authorizes a request to *path*.

    A parameter called just ``token`` holds a position in a list of a STAC or OGC API service,
    unless :func:`noted_credentials` has noted its value. Anywhere else it is a credential.
    """
    return authorizes_a_request(name) and not is_position_in_list(name, path)


def is_position_in_list(name: str, path: str) -> bool:
    """Whether *name* is the ``token`` with which *path*, a list of a STAC or OGC API service, goes on."""
    is_list = path.rstrip("/").rpartition("/")[2] in _LISTS_PAGED_BY_TOKEN and "/rest/" not in path
    return name == "token" and is_list


def takes_feature_data(path: str) -> bool:
    """Whether a body sent to *path* holds features, whose names and values are the caller's data."""
    return _FEATURE_WRITES.search(path) is not None


def noted_credentials(parameters: Iterable[tuple[str, str]]) -> frozenset[str]:
    """Return the credentials among *parameters*, none of which holds a position in a list."""
    return frozenset(_fully_decoded(value) for name, value in parameters if value and authorizes_a_request(name))


def note_what_must_stay(request: httpx.Request) -> None:
    """Note on *request*, which goes to the configured origin, what no redirect may take elsewhere."""
    if request.method not in REQUESTS_WITHOUT_A_BODY:
        request.extensions = {**request.extensions, _FIRST_METHOD_EXTENSION: request.method}
    in_address = {
        _fully_decoded(value)
        for name, value in request.url.params.multi_items()
        if value and is_credential_parameter(name, request.url.path)
    }
    if in_address:
        known = request.extensions.get(ADDRESS_CREDENTIALS_EXTENSION, frozenset())
        request.extensions = {**request.extensions, ADDRESS_CREDENTIALS_EXTENSION: known | in_address}


def withhold_credentials(request: httpx.Request) -> None:
    """Prepare *request* for another origin than the configured one."""
    method = request.extensions.get(_FIRST_METHOD_EXTENSION, request.method)
    if method not in REQUESTS_WITHOUT_A_BODY:
        raise HonuaError(
            f"Refusing to follow the redirect of a {method} request to {request.url.scheme}://{request.url.host}, "
            "because its body may hold a credential or change something. "
            "Configure the client for the address that answers it."
        )
    refuse_repeated_credential(request.url, request.extensions.get(ADDRESS_CREDENTIALS_EXTENSION, frozenset()))
    for name in [name for name in request.headers if name.lower() not in _HEADERS_FOR_ANY_ORIGIN]:
        del request.headers[name]


def refuse_repeated_credential(url: httpx.URL, credentials: frozenset[str]) -> None:
    """Refuse to go to *url* when it repeats one of the *credentials* of another origin."""
    address = _fully_decoded(str(url))
    values = {_fully_decoded(value) for value in url.params.values()}
    if any(
        secret in values or (len(secret) >= _MIN_CREDENTIAL_LENGTH_INSIDE_TEXT and secret in address)
        for secret in credentials
    ):
        raise HonuaError(
            f"Refusing a redirect to {url.scheme}://{url.host}, because its address repeats a "
            "credential of the first request. Send the credential in a header, or configure the client for that host."
        )


def _fully_decoded(text: str) -> str:
    """Decode *text* as often as an address inside a parameter of another address needs it.

    A plus sign becomes a space, because it can stand for one.
    """
    return unquote_plus(unquote_plus(text)).replace("+", " ")
