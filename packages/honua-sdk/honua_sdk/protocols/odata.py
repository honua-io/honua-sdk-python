"""OData v4 protocol clients."""

# ruff: noqa: PLR0913

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import Any

import httpx

from ._base import (
    CsvValue,
    JsonObject,
    ODataOrderBy,
    ODataQuery,
    Params,
    _AsyncProtocol,
    _iter_page_indices,
    _next_link,
    _normalize_page_limit,
    _normalize_total_limit,
    _odata_params,
    _SyncProtocol,
    _values_from_page,
)

__all__ = [
    "AsyncODataClient",
    "ODataClient",
]


def _odata_write_headers(
    *,
    if_match: str | None = None,
    if_none_match: str | None = None,
    prefer_minimal: bool = False,
) -> dict[str, str] | None:
    headers: dict[str, str] = {}
    if if_match is not None:
        if not if_match.strip():
            raise ValueError("if_match must be a non-empty ETag or '*'.")
        headers["If-Match"] = if_match.strip()
    if if_none_match is not None:
        if not if_none_match.strip():
            raise ValueError("if_none_match must be a non-empty ETag or '*'.")
        headers["If-None-Match"] = if_none_match.strip()
    if prefer_minimal:
        headers["Prefer"] = "return=minimal"
    return headers or None


def _odata_feature_entity_path(root: str, layer_id: int, object_id: int) -> str:
    if isinstance(layer_id, bool) or not isinstance(layer_id, int):
        raise ValueError("layer_id must be an integer.")
    if isinstance(object_id, bool) or not isinstance(object_id, int):
        raise ValueError("object_id must be an integer.")
    return f"{root}/Features(LayerId={layer_id},ObjectId={object_id})"


def _odata_create_path(root: str, layer_id: int | None) -> str:
    if layer_id is None:
        return f"{root}/Features"
    if isinstance(layer_id, bool) or not isinstance(layer_id, int):
        raise ValueError("layer_id must be an integer.")
    return f"{root}/Layers({layer_id})/Features"


# gen_sync: begin ODataClient from AsyncODataClient
# AUTO-GENERATED from AsyncODataClient by scripts/gen_sync.py — do not edit by hand.
class ODataClient(_SyncProtocol):
    """Synchronous OData v4 wrapper."""

    root = "/odata"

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
        return self._json(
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

    def layer_pages(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        max_pages: int | None = None,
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
            max_pages=max_pages,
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
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        emitted = 0
        for page in self.layer_pages(
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            for layer in _values_from_page(page):
                if limit is not None and emitted >= limit:
                    return
                yield layer
                emitted += 1

    def layers_all(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            layer
            for layer in self.iter_layers(
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                page_size=page_size,
                limit=limit,
                max_pages=max_pages,
                extra_params=extra_params,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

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
        path = f"{self.root}/Features" if layer_id is None else f"{self.root}/Layers({layer_id})/Features"
        return self._json(
            "GET",
            path,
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
            timeout=timeout,
            extra_headers=extra_headers,
        )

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
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        path = f"{self.root}/Features" if layer_id is None else f"{self.root}/Layers({layer_id})/Features"
        yield from self._odata_pages(
            path,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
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
        max_pages: int | None = None,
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
            max_pages=max_pages,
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
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        emitted = 0
        for page in self.features_pages(
            layer_id=layer_id,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            for feature in _values_from_page(page):
                if limit is not None and emitted >= limit:
                    return
                yield feature
                emitted += 1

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
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            feature
            for feature in self.iter_features(
                layer_id=layer_id,
                query=query,
                filter=filter,
                select=select,
                orderby=orderby,
                page_size=page_size,
                limit=limit,
                max_pages=max_pages,
                extra_params=extra_params,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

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
            _odata_feature_entity_path(self.root, layer_id, object_id),
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def create_entity(
        self,
        entity: Mapping[str, Any],
        *,
        layer_id: int | None = None,
        prefer_minimal: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Create a new feature entity via OData ``POST``.

        Posts to ``/odata/Layers({layer_id})/Features`` when ``layer_id`` is
        given, or ``/odata/Features`` otherwise (requiring ``LayerId`` in the
        entity payload). Returns ``{}`` when ``prefer_minimal=True`` and the
        server replies ``204 No Content``.
        """
        return self._json(
            "POST",
            _odata_create_path(self.root, layer_id),
            json_body=entity,
            headers=_odata_write_headers(prefer_minimal=prefer_minimal),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    def update_entity(
        self,
        layer_id: int,
        object_id: int,
        entity: Mapping[str, Any],
        *,
        if_match: str | None = None,
        if_none_match: str | None = None,
        prefer_minimal: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Replace an existing feature entity via OData ``PUT``."""
        return self._json(
            "PUT",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=entity,
            headers=_odata_write_headers(
                if_match=if_match,
                if_none_match=if_none_match,
                prefer_minimal=prefer_minimal,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    def patch_entity(
        self,
        layer_id: int,
        object_id: int,
        patch: Mapping[str, Any],
        *,
        if_match: str | None = None,
        if_none_match: str | None = None,
        prefer_minimal: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Partially update an existing feature entity via OData ``PATCH``."""
        return self._json(
            "PATCH",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=patch,
            headers=_odata_write_headers(
                if_match=if_match,
                if_none_match=if_none_match,
                prefer_minimal=prefer_minimal,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    def delete_entity(
        self,
        layer_id: int,
        object_id: int,
        *,
        if_match: str | None = None,
        if_none_match: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete an existing feature entity via OData ``DELETE``."""
        self._json(
            "DELETE",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            headers=_odata_write_headers(if_match=if_match, if_none_match=if_none_match),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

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
        max_pages: int | None,
        extra_params: Params,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        effective_page_size = _normalize_page_limit(page_size, limit)
        total_limit = _normalize_total_limit(limit)
        if total_limit == 0:
            return

        fetched = 0
        next_href: str | None = None
        previous_next_href: str | None = None
        # URL the current page was actually served from (post-redirect); a
        # relative ``@odata.nextLink`` resolves against it.
        response_url: str | None = None
        skip = int((extra_params or {}).get("$skip", 0))
        for _ in _iter_page_indices(max_pages):
            remaining = effective_page_size if total_limit is None else max(0, total_limit - fetched)
            if remaining < 1:
                break
            page_limit = min(effective_page_size, remaining)
            if next_href is not None:
                page, response_url = self._json_href_page(
                    next_href,
                    response_url=response_url,
                    timeout=timeout,
                    extra_headers=extra_headers,
                )
            else:
                page_params = _odata_params(
                    query=query,
                    filter=filter,
                    select=select,
                    orderby=orderby,
                    extra_params=extra_params,
                )
                page_params["$top"] = page_limit
                page_params["$skip"] = skip
                page, response_url = self._json_page(
                    "GET",
                    path,
                    params=page_params,
                    timeout=timeout,
                    extra_headers=extra_headers,
                )
            followed_continuation = next_href is not None
            yield page
            page_values = _values_from_page(page)
            fetched += len(page_values)
            next_href = _next_link(page)
            # Guard against a self-referential / non-advancing cursor: if the
            # server keeps returning the same non-null next link, stop instead
            # of fetching the same page forever (matches the FeatureServer
            # query_pages id-subset guard).
            if next_href is not None and next_href == previous_next_href:
                return
            previous_next_href = next_href
            if next_href is None:
                if followed_continuation:
                    break
                if len(page_values) < page_limit:
                    break
                skip += len(page_values)
# gen_sync: end ODataClient


class AsyncODataClient(_AsyncProtocol):
    """Async OData v4 wrapper."""

    root = "/odata"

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
        return await self._json(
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

    async def layer_pages(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        max_pages: int | None = None,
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
            max_pages=max_pages,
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
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        emitted = 0
        async for page in self.layer_pages(
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            for layer in _values_from_page(page):
                if limit is not None and emitted >= limit:
                    return
                yield layer
                emitted += 1

    async def layers_all(
        self,
        *,
        query: ODataQuery | None = None,
        filter: str | None = None,
        select: CsvValue | None = None,
        orderby: ODataOrderBy | None = None,
        page_size: int | None = None,
        limit: int | None = None,
        max_pages: int | None = None,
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
                max_pages=max_pages,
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
        path = f"{self.root}/Features" if layer_id is None else f"{self.root}/Layers({layer_id})/Features"
        return await self._json(
            "GET",
            path,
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
            timeout=timeout,
            extra_headers=extra_headers,
        )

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
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        path = f"{self.root}/Features" if layer_id is None else f"{self.root}/Layers({layer_id})/Features"
        async for page in self._odata_pages(
            path,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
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
        max_pages: int | None = None,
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
            max_pages=max_pages,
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
        max_pages: int | None = None,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        emitted = 0
        async for page in self.features_pages(
            layer_id=layer_id,
            query=query,
            filter=filter,
            select=select,
            orderby=orderby,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            for feature in _values_from_page(page):
                if limit is not None and emitted >= limit:
                    return
                yield feature
                emitted += 1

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
        max_pages: int | None = None,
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
                max_pages=max_pages,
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
            _odata_feature_entity_path(self.root, layer_id, object_id),
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def create_entity(
        self,
        entity: Mapping[str, Any],
        *,
        layer_id: int | None = None,
        prefer_minimal: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Create a new feature entity via OData ``POST``.

        Posts to ``/odata/Layers({layer_id})/Features`` when ``layer_id`` is
        given, or ``/odata/Features`` otherwise (requiring ``LayerId`` in the
        entity payload). Returns ``{}`` when ``prefer_minimal=True`` and the
        server replies ``204 No Content``.
        """
        return await self._json(
            "POST",
            _odata_create_path(self.root, layer_id),
            json_body=entity,
            headers=_odata_write_headers(prefer_minimal=prefer_minimal),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def update_entity(
        self,
        layer_id: int,
        object_id: int,
        entity: Mapping[str, Any],
        *,
        if_match: str | None = None,
        if_none_match: str | None = None,
        prefer_minimal: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Replace an existing feature entity via OData ``PUT``."""
        return await self._json(
            "PUT",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=entity,
            headers=_odata_write_headers(
                if_match=if_match,
                if_none_match=if_none_match,
                prefer_minimal=prefer_minimal,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def patch_entity(
        self,
        layer_id: int,
        object_id: int,
        patch: Mapping[str, Any],
        *,
        if_match: str | None = None,
        if_none_match: str | None = None,
        prefer_minimal: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Partially update an existing feature entity via OData ``PATCH``."""
        return await self._json(
            "PATCH",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            json_body=patch,
            headers=_odata_write_headers(
                if_match=if_match,
                if_none_match=if_none_match,
                prefer_minimal=prefer_minimal,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def delete_entity(
        self,
        layer_id: int,
        object_id: int,
        *,
        if_match: str | None = None,
        if_none_match: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete an existing feature entity via OData ``DELETE``."""
        await self._json(
            "DELETE",
            _odata_feature_entity_path(self.root, layer_id, object_id),
            headers=_odata_write_headers(if_match=if_match, if_none_match=if_none_match),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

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
        max_pages: int | None,
        extra_params: Params,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        effective_page_size = _normalize_page_limit(page_size, limit)
        total_limit = _normalize_total_limit(limit)
        if total_limit == 0:
            return

        fetched = 0
        next_href: str | None = None
        previous_next_href: str | None = None
        # URL the current page was actually served from (post-redirect); a
        # relative ``@odata.nextLink`` resolves against it.
        response_url: str | None = None
        skip = int((extra_params or {}).get("$skip", 0))
        for _ in _iter_page_indices(max_pages):
            remaining = effective_page_size if total_limit is None else max(0, total_limit - fetched)
            if remaining < 1:
                break
            page_limit = min(effective_page_size, remaining)
            if next_href is not None:
                page, response_url = await self._json_href_page(
                    next_href,
                    response_url=response_url,
                    timeout=timeout,
                    extra_headers=extra_headers,
                )
            else:
                page_params = _odata_params(
                    query=query,
                    filter=filter,
                    select=select,
                    orderby=orderby,
                    extra_params=extra_params,
                )
                page_params["$top"] = page_limit
                page_params["$skip"] = skip
                page, response_url = await self._json_page(
                    "GET",
                    path,
                    params=page_params,
                    timeout=timeout,
                    extra_headers=extra_headers,
                )
            followed_continuation = next_href is not None
            yield page
            page_values = _values_from_page(page)
            fetched += len(page_values)
            next_href = _next_link(page)
            # Guard against a self-referential / non-advancing cursor: if the
            # server keeps returning the same non-null next link, stop instead
            # of fetching the same page forever (matches the FeatureServer
            # query_pages id-subset guard).
            if next_href is not None and next_href == previous_next_href:
                return
            previous_next_href = next_href
            if next_href is None:
                if followed_continuation:
                    break
                if len(page_values) < page_limit:
                    break
                skip += len(page_values)
