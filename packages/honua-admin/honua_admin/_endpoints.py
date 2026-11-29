"""Pure response-parse and header helpers shared by the admin clients.

The admin sync (:class:`HonuaAdminClient`) and async
(:class:`AsyncHonuaAdminClient`) clients duplicate the
``ApiResponse``-unwrap logic and the ``Idempotency-Key`` header policy
character-for-character. Both modules pull those pieces from this
module so the only differences left are the unavoidable ``await``
keywords and the sync/async ``def`` declarations.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol, TypeVar

import httpx
from honua_sdk.http import build_idempotency_headers, merge_request_headers

IMPORT_UPLOAD_PATH = "/api/v1/admin/import/upload"
SERVICE_ACCESS_POLICY_PATH = "/api/v1/admin/services/{name}/access-policy"


DEFAULT_CATALOG_PAGE = 1
DEFAULT_CATALOG_PAGE_SIZE = 100
MAX_CATALOG_PAGE_SIZE = 100
MAX_CATALOG_NAME_QUERY_LENGTH = 200


def admin_catalog_params(
    *,
    page: int = DEFAULT_CATALOG_PAGE,
    page_size: int = DEFAULT_CATALOG_PAGE_SIZE,
    name_query: str | None = None,
    extra: tuple[tuple[str, str | None], ...] = (),
) -> dict[str, str]:
    """Query string for one page of an admin catalog list."""
    if page < 1:
        raise ValueError("page must be at least 1.")
    if page_size < 1 or page_size > MAX_CATALOG_PAGE_SIZE:
        raise ValueError("page_size must be from 1 to 100.")
    name = _blank_to_none(name_query)
    if name is not None and len(name) > MAX_CATALOG_NAME_QUERY_LENGTH:
        raise ValueError("name query is longer than 200 characters.")
    params = {"page": str(page), "pageSize": str(page_size)}
    if name is not None:
        params["q"] = name
    for key, value in extra:
        trimmed = _blank_to_none(value)
        if trimmed is not None:
            params[key] = trimmed
    return params


def is_last_catalog_page(item_count: int, page_size: int, total: int, collected: int) -> bool:
    """A short page, an empty page, or a full total ends the walk."""
    return item_count == 0 or collected >= total or item_count < page_size


_ItemT_co = TypeVar("_ItemT_co", covariant=True)


class _CatalogPage(Protocol[_ItemT_co]):
    @property
    def items(self) -> Sequence[_ItemT_co]: ...

    @property
    def page(self) -> int: ...

    @property
    def page_size(self) -> int: ...

    @property
    def total(self) -> int: ...


def _advance_catalog_page(collected: list[_ItemT_co], page: _CatalogPage[_ItemT_co]) -> int | None:
    """Append this page and return the next page number, or None when the walk is done."""
    collected.extend(page.items)
    if is_last_catalog_page(len(page.items), page.page_size, page.total, len(collected)):
        return None
    return page.page + 1


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed or None


def unwrap_envelope(response: httpx.Response) -> Any:
    """Strip the ``{"success": true, "data": ...}`` envelope, if present.

    * Empty bodies return ``None``.
    * Bodies that are not JSON return ``response.text`` as a fallback.
    * JSON objects with a ``data`` key return the inner value.
    * Anything else returns the parsed payload verbatim.
    """
    if not response.content:
        return None
    try:
        payload = response.json()
    except ValueError:
        return response.text
    if isinstance(payload, Mapping) and "data" in payload:
        return payload["data"]
    return payload


def assert_no_multipart_content_type(
    client_headers: httpx.Headers,
    merged_headers: Mapping[str, str] | None,
) -> None:
    """Reject explicit Content-Type headers on multipart uploads."""
    if "Content-Type" in client_headers or any(
        key.lower() == "content-type" for key in merged_headers or {}
    ):
        raise ValueError("Do not set Content-Type for multipart uploads; httpx generates the boundary.")


def apply_request_overrides(
    request_kwargs: dict[str, Any],
    timeout: float | httpx.Timeout | None,
    defaults: tuple[float | None, int | None],
) -> None:
    """Attach per-call and ``with_options`` timeout and retry-budget overrides."""
    default_timeout, default_max_retries = defaults
    if timeout is not None:
        request_kwargs["timeout"] = (
            timeout if isinstance(timeout, httpx.Timeout) else httpx.Timeout(timeout)
        )
    elif default_timeout is not None:
        request_kwargs["timeout"] = httpx.Timeout(default_timeout)
    if default_max_retries is not None:
        request_kwargs["extensions"] = {"honua_max_retries": default_max_retries}


def build_raw_request_kwargs(
    method: str,
    url: httpx.URL,
    options: Mapping[str, Any],
) -> tuple[dict[str, Any], Mapping[str, str] | None]:
    """Assemble ``httpx`` request kwargs and merged headers for a raw admin call."""
    merged_headers = merge_request_headers(
        options.get("headers"),
        None,
        options.get("idempotency_key"),
    )
    request_kwargs: dict[str, Any] = {
        "method": method,
        "url": url,
        "params": options.get("params"),
        "headers": merged_headers,
    }
    if options.get("json_body") is not None:
        request_kwargs["json"] = options["json_body"]
    elif options.get("content") is not None:
        request_kwargs["content"] = options["content"]
    if options.get("files") is not None:
        request_kwargs["files"] = options["files"]
    if options.get("data") is not None:
        request_kwargs["data"] = options["data"]
    return request_kwargs, merged_headers


__all__ = [
    "DEFAULT_CATALOG_PAGE",
    "DEFAULT_CATALOG_PAGE_SIZE",
    "MAX_CATALOG_NAME_QUERY_LENGTH",
    "MAX_CATALOG_PAGE_SIZE",
    "admin_catalog_params",
    "apply_request_overrides",
    "assert_no_multipart_content_type",
    "build_idempotency_headers",
    "build_raw_request_kwargs",
    "is_last_catalog_page",
    "unwrap_envelope",
]
