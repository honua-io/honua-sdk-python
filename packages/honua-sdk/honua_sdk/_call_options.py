"""The options that every request takes from its client, and the rule that keeps credentials at their origin."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

import httpx

from ._foreign_redirects import (
    ADDRESS_CREDENTIALS_EXTENSION,
    REQUESTS_WITHOUT_A_BODY,
    is_credential_parameter,
    noted_credentials,
)
from ._http import ensure_secure_credential_transport
from ._redaction import authorizes_a_request, is_credential_header


def apply_call_options(kwargs: dict[str, Any], client: object, timeout: float | httpx.Timeout | None) -> None:
    """Complete request *kwargs* with the per-call timeout, or else the overrides *client* got from ``with_options``.

    A supplied HTTP client follows no redirect with a credential or a body, because the SDK
    cannot check where that redirect leads.

    Raises:
        ValueError: The request holds a credential in any form, goes over plain HTTP to a
            host that is not loopback, and the caller has not opted in.
    """
    if timeout is None:
        timeout = getattr(client, "_options_timeout", None)
    if timeout is not None:
        kwargs["timeout"] = timeout if isinstance(timeout, httpx.Timeout) else httpx.Timeout(timeout)
    max_retries = getattr(client, "_options_max_retries", None)
    if max_retries is not None:
        kwargs["extensions"] = {**(kwargs.get("extensions") or {}), "honua_max_retries": max_retries}
    http_client = getattr(client, "_client", None)
    # Every request repeats the parameters of the address that the client was connected to.
    _note_credentials(kwargs, getattr(client, "_default_params", {}).items())
    if isinstance(http_client, httpx.Client | httpx.AsyncClient):
        _keep_credentials_at_their_origin(kwargs, client, http_client)


def apply_download_options(kwargs: dict[str, Any], client: object) -> None:
    """Complete the *kwargs* of a request for one file like :func:`apply_call_options`.

    No parameter of such a request holds a position in a list, so a ``token`` is a credential.
    """
    parameters = httpx.QueryParams(kwargs.get("params") or {})
    _note_credentials(kwargs, [*httpx.URL(kwargs["url"]).params.multi_items(), *parameters.multi_items()])
    apply_call_options(kwargs, client, None)


def _note_credentials(kwargs: dict[str, Any], parameters: Iterable[tuple[str, str]]) -> None:
    extensions = kwargs.get("extensions") or {}
    noted = noted_credentials(parameters) | extensions.get(ADDRESS_CREDENTIALS_EXTENSION, frozenset())
    if noted:
        kwargs["extensions"] = {**extensions, ADDRESS_CREDENTIALS_EXTENSION: noted}


def _keep_credentials_at_their_origin(
    kwargs: dict[str, Any], client: Any, http_client: httpx.Client | httpx.AsyncClient
) -> None:
    url = httpx.URL(kwargs["url"])
    has_credentials = _has_credentials(kwargs, http_client)
    ensure_secure_credential_transport(
        url if url.is_absolute_url else client._base_url,
        has_credentials=has_credentials,
        allow_insecure_http=getattr(client, "_init_allow_insecure_http", False),
    )
    is_supplied = getattr(client, "_uses_supplied_client", not getattr(client, "_owns_client", True))
    has_body = str(kwargs.get("method", "GET")).upper() not in REQUESTS_WITHOUT_A_BODY
    if is_supplied and (has_credentials or has_body):
        kwargs["follow_redirects"] = False


def has_own_credentials(http_client: httpx.Client | httpx.AsyncClient) -> bool:
    """Whether *http_client* adds a credential to its requests by itself."""
    return (
        http_client.auth is not None
        or bool(http_client.base_url.userinfo)
        or any(is_credential_header(name) for name in http_client.headers)
        or any(authorizes_a_request(name) for name in http_client.params)
        # A cookie without a domain goes to every host. Any other goes to its own domain only.
        or any(not cookie.domain for cookie in http_client.cookies.jar)
    )


def _has_credentials(kwargs: Mapping[str, Any], http_client: httpx.Client | httpx.AsyncClient) -> bool:
    url = httpx.URL(kwargs["url"])
    parameter_names = [*url.params, *_field_names(kwargs.get("params")), *_field_names(kwargs.get("data"))]
    return (
        has_own_credentials(http_client)
        or ADDRESS_CREDENTIALS_EXTENSION in (kwargs.get("extensions") or {})
        or any(is_credential_header(name) for name in kwargs.get("headers") or ())
        or any(is_credential_parameter(name, url.path) for name in parameter_names)
    )


def _field_names(fields: Any) -> list[str]:
    if isinstance(fields, Mapping):
        return [str(name) for name in fields]
    return list(httpx.QueryParams(fields)) if fields else []


def copy_call_options(source: Any, target: Any) -> None:
    """Give *target*, which sends through the HTTP client of *source*, the same options for its requests."""
    target._uses_supplied_client = source._uses_supplied_client
    target._options_timeout = source._options_timeout
    target._options_max_retries = source._options_max_retries


__all__ = ["apply_call_options", "apply_download_options", "copy_call_options", "has_own_credentials"]
