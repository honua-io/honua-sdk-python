"""OData v4 protocol clients."""

# ruff: noqa: PLR0913

from __future__ import annotations

from collections.abc import AsyncIterator, Hashable, Iterator, Mapping
from dataclasses import replace
from functools import partial
from typing import Any

import httpx

from honua_sdk._async_page_walker import walk_json_pages_async, walk_rows_async
from honua_sdk._json_pages import JsonPageRequest, JsonPageSource, PageLayout, json_page_window
from honua_sdk._odata_batch import in_batch_if_long, parse_read
from honua_sdk._page_walker import walk_json_pages, walk_rows
from honua_sdk._responses import with_rows

from ._base import (
    CsvValue,
    JsonObject,
    ODataOrderBy,
    ODataQuery,
    Params,
    _AsyncProtocol,
    _odata_params,
    _SyncProtocol,
    _values_from_page,
)
from ._odata_crud import (
    ODataCreateOptions,
    ODataReturnPreference,
    ODataWriteOptions,
    _AsyncODataCrudMixin,
    _SyncODataCrudMixin,
)

__all__ = [
    "AsyncODataClient",
    "ODataClient",
    "ODataCreateOptions",
    "ODataReturnPreference",
    "ODataWriteOptions",
]


def _entity_key(entity: Mapping[str, Any]) -> Hashable | None:
    """Return the identity of a row, or ``None`` when the server gives it none.

    That is so for an object id without its layer, as object ids are unique
    per layer, and for a null ``@odata.id``, which marks a transient entity.
    """
    object_id = entity.get("ObjectId")
    if object_id is not None and entity.get("LayerId") is not None:
        return (entity["LayerId"], object_id)
    if object_id is not None:
        return None
    link = entity.get("@odata.id")
    return link if link is not None else entity.get("Id")


_ENTITY_PAGES = PageLayout(
    _values_from_page,
    _entity_key,
    total_key="@odata.count",
    total_params={"$count": "true"},
    count_param="$top",
    offset_param="$skip",
    count_spans_links=True,
    parse_page=parse_read,
)


def _entity_pages(service_root: str) -> PageLayout:
    return replace(_ENTITY_PAGES, send_as=partial(in_batch_if_long, service_root))


def _row_limit(limit: int | None, query: ODataQuery | None, extra_params: Params) -> int | None:
    """Return the smaller of ``limit`` and the caller's ``$top``: each states how many rows to read in all."""
    top = _odata_params(query=query, extra_params=extra_params).get("$top")
    limits = [int(count) for count in (limit, top) if count is not None]
    return min(limits, default=None)


def _validate_entity_set(entity_set: str) -> str:
    cleaned = entity_set.strip()
    if not cleaned or cleaned in {".", ".."} or any(ch in cleaned for ch in "/\\?#"):
        raise ValueError(f"OData entity_set {entity_set!r} must be a single path segment.")
    return cleaned


def _entity_set_path(root: str, *, layer_id: int | None, entity_set: str | None) -> str:
    if layer_id is not None:
        return f"{root}/Layers({layer_id})/Features"
    if entity_set is None:
        return f"{root}/Features"
    return f"{root}/{_validate_entity_set(entity_set)}"


# gen_sync: begin ODataClient from AsyncODataClient
# AUTO-GENERATED from AsyncODataClient by scripts/gen_sync.py — do not edit by hand.
class ODataClient(_SyncODataCrudMixin, _SyncProtocol):
    """Synchronous OData v4 wrapper."""

    root = "/odata"
    _entity_set: str | None = None

    def entity_set(self, name: str) -> ODataClient:
        """Return a client view reading from the named OData entity set."""
        validated = _validate_entity_set(name)
        scoped = type(self)(self.client)
        scoped.root = self.root
        scoped._entity_set = validated
        return scoped

    def service_document(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return self._json(
            "GET", self.root, timeout=timeout, extra_headers=extra_headers
        )

    def metadata(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> str:
        return self._text(
            "GET", f"{self.root}/$metadata", timeout=timeout, extra_headers=extra_headers
        )

    def layers(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        top: int | None = None,
        skip: int | None = None,
        count: bool | None = None,
        extra_params: Params = None,
    ) -> JsonObject:
        payload = self._json(
            "GET",
            f"{self.root}/Layers",
            params=_odata_params(
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                top=top,
                skip=skip,
                count=count,
                extra_params=extra_params,
            ),
        )
        return with_rows(payload, "value")

    def layer_pages(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        yield from self._odata_pages(
            f"{self.root}/Layers",
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def iter_layers(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        pages = self.layer_pages(
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        yield from walk_rows(pages, _values_from_page, _row_limit(limit, query, extra_params))

    def layers_all(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return list(
            self.iter_layers(
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                page_size=page_size,
                limit=limit,
                extra_params=extra_params,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        )

    def layer(self, layer_id: int, *, extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.root}/Layers({layer_id})", params=extra_params)

    def features(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        top: int | None = None,
        skip: int | None = None,
        count: bool | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        path = _entity_set_path(self.root, layer_id=layer_id, entity_set=self._entity_set)
        payload = self._read(
            path,
            _odata_params(
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                top=top,
                skip=skip,
                count=count,
                extra_params=extra_params,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return with_rows(payload, "value")

    def features_pages(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        path = _entity_set_path(self.root, layer_id=layer_id, entity_set=self._entity_set)
        yield from self._odata_pages(
            path,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def feature_pages(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        yield from self.features_pages(
            layer_id=layer_id,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def iter_features(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        pages = self.features_pages(
            layer_id=layer_id,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        yield from walk_rows(pages, _values_from_page, _row_limit(limit, query, extra_params))

    def features_all(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return list(
            self.iter_features(
                layer_id=layer_id,
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                page_size=page_size,
                limit=limit,
                extra_params=extra_params,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        )

    def feature(
        self,
        layer_id: int,
        object_id: int,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return self._json(
            "GET",
            f"{self.root}/Features(LayerId={layer_id},ObjectId={object_id})",
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def _read(self, path: str, params: Params, **per_call: Any) -> JsonObject:
        request = in_batch_if_long(self.root, JsonPageRequest("GET", path, params), str(self.client._base_url))
        response = self.client._request(
            request.method, request.url, params=request.params, json_body=request.json_body, **per_call
        )
        return parse_read(response)

    def _odata_pages(
        self,
        path: str,
        *,
        query: ODataQuery | None,
        filter: str | None,
        select: CsvValue | None,
        orderby: ODataOrderBy | None,
        page_size: int | None,
        limit: int | None,
        extra_params: Params,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        params = _odata_params(
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            extra_params=extra_params,
        )
        source = JsonPageSource(
            _entity_pages(self.root),
            JsonPageRequest("GET", path, params),
            json_page_window(page_size, _row_limit(limit, query, extra_params), params.get("$skip")),
        )
        yield from walk_json_pages(self.client, source, timeout=timeout, extra_headers=extra_headers)
# gen_sync: end ODataClient


class AsyncODataClient(_AsyncODataCrudMixin, _AsyncProtocol):
    """Async OData v4 wrapper."""

    root = "/odata"
    _entity_set: str | None = None

    def entity_set(self, name: str) -> AsyncODataClient:
        """Return a client view reading from the named OData entity set."""
        validated = _validate_entity_set(name)
        scoped = type(self)(self.client)
        scoped.root = self.root
        scoped._entity_set = validated
        return scoped

    async def service_document(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return await self._json(
            "GET", self.root, timeout=timeout, extra_headers=extra_headers
        )

    async def metadata(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> str:
        return await self._text(
            "GET", f"{self.root}/$metadata", timeout=timeout, extra_headers=extra_headers
        )

    async def layers(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        top: int | None = None,
        skip: int | None = None,
        count: bool | None = None,
        extra_params: Params = None,
    ) -> JsonObject:
        payload = await self._json(
            "GET",
            f"{self.root}/Layers",
            params=_odata_params(
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                top=top,
                skip=skip,
                count=count,
                extra_params=extra_params,
            ),
        )
        return with_rows(payload, "value")

    async def layer_pages(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        async for page in self._odata_pages(
            f"{self.root}/Layers",
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            yield page

    async def iter_layers(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        pages = self.layer_pages(
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        async for layer in walk_rows_async(pages, _values_from_page, _row_limit(limit, query, extra_params)):
            yield layer

    async def layers_all(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            layer
            async for layer in self.iter_layers(
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                page_size=page_size,
                limit=limit,
                extra_params=extra_params,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

    async def layer(self, layer_id: int, *, extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.root}/Layers({layer_id})", params=extra_params)

    async def features(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        top: int | None = None,
        skip: int | None = None,
        count: bool | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        path = _entity_set_path(self.root, layer_id=layer_id, entity_set=self._entity_set)
        payload = await self._read(
            path,
            _odata_params(
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                top=top,
                skip=skip,
                count=count,
                extra_params=extra_params,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return with_rows(payload, "value")

    async def features_pages(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        path = _entity_set_path(self.root, layer_id=layer_id, entity_set=self._entity_set)
        async for page in self._odata_pages(
            path,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            yield page

    async def feature_pages(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        async for page in self.features_pages(
            layer_id=layer_id,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            yield page

    async def iter_features(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        pages = self.features_pages(
            layer_id=layer_id,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        async for feature in walk_rows_async(pages, _values_from_page, _row_limit(limit, query, extra_params)):
            yield feature

    async def features_all(
        self,
        *,
        layer_id: int | None = None,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            feature
            async for feature in self.iter_features(
                layer_id=layer_id,
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                page_size=page_size,
                limit=limit,
                extra_params=extra_params,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

    async def feature(
        self,
        layer_id: int,
        object_id: int,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return await self._json(
            "GET",
            f"{self.root}/Features(LayerId={layer_id},ObjectId={object_id})",
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def _read(self, path: str, params: Params, **per_call: Any) -> JsonObject:
        request = in_batch_if_long(self.root, JsonPageRequest("GET", path, params), str(self.client._base_url))
        response = await self.client._request(
            request.method, request.url, params=request.params, json_body=request.json_body, **per_call
        )
        return parse_read(response)

    async def _odata_pages(
        self,
        path: str,
        *,
        query: ODataQuery | None,
        filter: str | None,
        select: CsvValue | None,
        orderby: ODataOrderBy | None,
        page_size: int | None,
        limit: int | None,
        extra_params: Params,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        params = _odata_params(
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            extra_params=extra_params,
        )
        source = JsonPageSource(
            _entity_pages(self.root),
            JsonPageRequest("GET", path, params),
            json_page_window(page_size, _row_limit(limit, query, extra_params), params.get("$skip")),
        )
        async for page in walk_json_pages_async(self.client, source, timeout=timeout, extra_headers=extra_headers):
            yield page
