"""STAC (SpatioTemporal Asset Catalog) protocol clients."""

# ruff: noqa: E501, PLR0913

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import Any

import httpx

from honua_sdk._async_page_walker import walk_json_pages_async, walk_rows_async
from honua_sdk._geojson_crs import with_page_crs_on_features
from honua_sdk._http import encode_path_segment
from honua_sdk._json_pages import JsonPageRequest, JsonPageSource, PageLayout, query_page_window
from honua_sdk._page_walker import walk_json_pages, walk_rows
from honua_sdk._query import stac_items_refusal
from honua_sdk._responses import parse_json_response_body, with_rows

from ._base import (
    FeatureId,
    JsonObject,
    Params,
    _AsyncProtocol,
    _features_from_page,
    _SyncProtocol,
)


def _item_key(item: Mapping[str, Any]) -> tuple[Any, Any] | None:
    item_id = item.get("id")
    return None if item_id is None else (item.get("collection"), item_id)


def _item_page(payload: JsonObject) -> JsonObject:
    return with_page_crs_on_features(with_rows(payload, "features"))


_ITEM_PAGES = PageLayout(
    _features_from_page, _item_key, parse_page=lambda response: _item_page(parse_json_response_body(response))
)


#: The query parameters that the server lists for ``/collections/{id}/items``. It refuses any other.
_ITEMS_PARAMETERS = frozenset({"f", "limit", "offset", "bbox", "datetime"})


def _items_request(root: str, collection_id: FeatureId, params: Params) -> JsonPageRequest:
    unlisted = sorted(name for name in params or () if name.lower() not in _ITEMS_PARAMETERS)
    if unlisted:
        raise stac_items_refusal(str(collection_id), ", ".join(unlisted))
    return JsonPageRequest("GET", f"{root}/collections/{encode_path_segment(str(collection_id))}/items", params)


def _search_request(root: str, params: Params, json_body: Mapping[str, Any] | None) -> JsonPageRequest:
    path = f"{root}/search"
    if json_body is None:
        return JsonPageRequest("GET", path, params)
    return JsonPageRequest("POST", path, None, json_body)


def _item_pages(first: JsonPageRequest, page_size: int | None, limit: int | None) -> JsonPageSource:
    query = first.params if first.json_body is None else first.json_body
    return JsonPageSource(_ITEM_PAGES, first, query_page_window(query, (page_size, limit, None)))


class StacClient(_SyncProtocol):
    """Synchronous STAC API wrapper.

    Use this client for SpatioTemporal Asset Catalog (STAC) surfaces
    rooted at ``/stac``: catalog/collection discovery, ``/items``
    pagination, single-item lookups, and the STAC ``/search`` endpoint
    (both GET and POST variants). Pagination wrappers (``item_pages``,
    ``iter_items``, ``search_pages``) follow the STAC ``links[rel=next]``
    cursor. Reach this via :meth:`HonuaClient.stac`.
    """

    root = "/stac"

    def catalog(self) -> JsonObject:
        return self._json("GET", self.root)

    def collections(self) -> JsonObject:
        return with_rows(self._json("GET", f"{self.root}/collections"), "collections")

    def collection(self, collection_id: FeatureId) -> JsonObject:
        return self._json("GET", f"{self.root}/collections/{encode_path_segment(str(collection_id))}")

    def items(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        request = _items_request(self.root, collection_id, extra_params)
        payload = self._json(
            request.method,
            request.url,
            params=request.params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _item_page(payload)

    def item_pages(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        source = _item_pages(_items_request(self.root, collection_id, extra_params), page_size, limit)
        yield from walk_json_pages(self.client, source, timeout=timeout, extra_headers=extra_headers)

    def items_all(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return list(
            self.iter_items(
                collection_id,
                extra_params=extra_params,
                page_size=page_size,
                limit=limit,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        )

    def iter_items(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        pages = self.item_pages(
            collection_id,
            extra_params=extra_params,
            page_size=page_size,
            limit=limit,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        yield from walk_rows(pages, _features_from_page, limit)

    def item(
        self,
        collection_id: FeatureId,
        item_id: FeatureId,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        path = f"{self.root}/collections/{encode_path_segment(str(collection_id))}/items/{encode_path_segment(str(item_id))}"
        return self._json("GET", path, timeout=timeout, extra_headers=extra_headers)

    def search(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        if json_body is not None:
            payload = self._json(
                "POST",
                f"{self.root}/search",
                json_body=json_body,
                timeout=timeout,
                extra_headers=extra_headers,
            )
            return _item_page(payload)
        payload = self._json(
            "GET",
            f"{self.root}/search",
            params=params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _item_page(payload)

    def search_pages(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        source = _item_pages(_search_request(self.root, params, json_body), page_size, limit)
        yield from walk_json_pages(self.client, source, timeout=timeout, extra_headers=extra_headers)

    def search_items(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return list(
            self.iter_search_items(
                params=params,
                json_body=json_body,
                page_size=page_size,
                limit=limit,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        )

    def iter_search_items(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        pages = self.search_pages(
            params=params,
            json_body=json_body,
            page_size=page_size,
            limit=limit,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        yield from walk_rows(pages, _features_from_page, limit)


class AsyncStacClient(_AsyncProtocol):
    """Async STAC API wrapper."""

    root = "/stac"

    async def catalog(self) -> JsonObject:
        return await self._json("GET", self.root)

    async def collections(self) -> JsonObject:
        return with_rows(await self._json("GET", f"{self.root}/collections"), "collections")

    async def collection(self, collection_id: FeatureId) -> JsonObject:
        return await self._json("GET", f"{self.root}/collections/{encode_path_segment(str(collection_id))}")

    async def items(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        request = _items_request(self.root, collection_id, extra_params)
        payload = await self._json(
            request.method,
            request.url,
            params=request.params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _item_page(payload)

    async def item_pages(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        source = _item_pages(_items_request(self.root, collection_id, extra_params), page_size, limit)
        async for page in walk_json_pages_async(self.client, source, timeout=timeout, extra_headers=extra_headers):
            yield page

    async def items_all(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            item
            async for item in self.iter_items(
                collection_id,
                extra_params=extra_params,
                page_size=page_size,
                limit=limit,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

    async def iter_items(
        self,
        collection_id: FeatureId,
        *,
        extra_params: Params = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        pages = self.item_pages(
            collection_id,
            extra_params=extra_params,
            page_size=page_size,
            limit=limit,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        async for item in walk_rows_async(pages, _features_from_page, limit):
            yield item

    async def item(
        self,
        collection_id: FeatureId,
        item_id: FeatureId,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        path = f"{self.root}/collections/{encode_path_segment(str(collection_id))}/items/{encode_path_segment(str(item_id))}"
        return await self._json("GET", path, timeout=timeout, extra_headers=extra_headers)

    async def search(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        if json_body is not None:
            payload = await self._json(
                "POST",
                f"{self.root}/search",
                json_body=json_body,
                timeout=timeout,
                extra_headers=extra_headers,
            )
            return _item_page(payload)
        payload = await self._json(
            "GET",
            f"{self.root}/search",
            params=params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _item_page(payload)

    async def search_pages(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        source = _item_pages(_search_request(self.root, params, json_body), page_size, limit)
        async for page in walk_json_pages_async(self.client, source, timeout=timeout, extra_headers=extra_headers):
            yield page

    async def search_items(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            item
            async for item in self.iter_search_items(
                params=params,
                json_body=json_body,
                page_size=page_size,
                limit=limit,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

    async def iter_search_items(
        self,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        pages = self.search_pages(
            params=params,
            json_body=json_body,
            page_size=page_size,
            limit=limit,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        async for item in walk_rows_async(pages, _features_from_page, limit):
            yield item


def to_pystac_item(item: Mapping[str, Any]) -> Any:
    """Convert a STAC item mapping to a ``pystac.Item`` (requires optional ``pystac`` package)."""
    import importlib

    try:
        pystac = importlib.import_module("pystac")
    except ModuleNotFoundError as exc:
        raise ImportError(
            "Converting STAC results to pystac.Item requires the optional 'pystac' package. "
            'Install it with: pip install pystac'
        ) from exc
    return pystac.Item.from_dict(dict(item))


def to_pystac_items(page_or_items: Mapping[str, Any] | list[Mapping[str, Any]]) -> list[Any]:
    """Convert a STAC FeatureCollection page or item list into ``pystac.Item`` instances."""
    raw_items = page_or_items.get("features", []) if isinstance(page_or_items, Mapping) else page_or_items
    if not isinstance(raw_items, list):
        raise TypeError("Expected a STAC FeatureCollection mapping or a list of item mappings.")
    return [to_pystac_item(item) for item in raw_items if isinstance(item, Mapping)]


__all__ = [
    "AsyncStacClient",
    "StacClient",
    "to_pystac_item",
    "to_pystac_items",
]
