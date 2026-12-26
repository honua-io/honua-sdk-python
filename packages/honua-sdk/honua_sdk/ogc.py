"""OGC API Features wrappers for Honua Server."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import Any

import httpx

from ._async_page_walker import walk_json_pages_async, walk_rows_async
from ._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from ._json_pages import query_page_window
from ._ogc_features_helpers import (
    OGC_FEATURES_ROOT,
    content_crs_header,
    item_pages,
    json_with_crs,
    ogc_collection_path,
    ogc_item_params,
    ogc_item_path,
    ogc_items_params,
    page_with_crs,
)
from ._page_walker import walk_json_pages, walk_rows
from ._responses import with_rows
from .protocols._base import (
    BboxValue,
    CsvValue,
    FeatureId,
    JsonObject,
    _AsyncProtocol,
    _features_from_page,
    _params,
    _SyncProtocol,
)
from .protocols._h3 import (
    _AsyncOgcCollectionH3Mixin,
    _AsyncOgcH3Mixin,
    _SyncOgcCollectionH3Mixin,
    _SyncOgcH3Mixin,
)


# gen_sync: begin HonuaOgcFeatures from AsyncHonuaOgcFeatures
# AUTO-GENERATED from AsyncHonuaOgcFeatures by scripts/gen_sync.py — do not edit by hand.
class HonuaOgcFeatures(_SyncOgcH3Mixin, _SyncProtocol):
    """Synchronous OGC API Features entry point."""

    def collection(self, collection_id: FeatureId) -> "HonuaOgcFeatureCollection":
        """Return a collection-bound sync OGC Features wrapper."""
        return HonuaOgcFeatureCollection(self.client, collection_id)

    def landing(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get the OGC API Features landing page."""
        return self._json("GET", OGC_FEATURES_ROOT, params=_params({"f": response_format}, extra_params))

    def conformance(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get OGC API conformance classes."""
        return self._json(
            "GET", f"{OGC_FEATURES_ROOT}/conformance", params=_params({"f": response_format}, extra_params)
        )

    def collections(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """List OGC API Features collections."""
        payload = self._json(
            "GET", f"{OGC_FEATURES_ROOT}/collections", params=_params({"f": response_format}, extra_params)
        )
        return with_rows(payload, "collections")

    def get_collection(
        self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get metadata for one OGC API Features collection."""
        return self.collection(collection_id).metadata(response_format=response_format, extra_params=extra_params)

    def queryables(
        self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get queryable property metadata for one collection."""
        return self.collection(collection_id).queryables(
            response_format=response_format, extra_params=extra_params
        )

    def items(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        """List GeoJSON items for one collection."""
        return self.collection(collection_id).items(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            bbox=bbox, datetime=datetime, filter=filter, ids=ids, properties=properties,
            sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )

    def items_all(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        page_size: int | None = None, bbox: BboxValue | None = None, datetime: str | None = None,
        filter: str | None = None, ids: CsvValue | None = None, properties: CsvValue | None = None,
        sortby: str | None = None, crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        """Page through collection items and return all fetched features."""
        return self.collection(collection_id).items_all(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )

    def items_pages(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        page_size: int | None = None, bbox: BboxValue | None = None, datetime: str | None = None,
        filter: str | None = None, ids: CsvValue | None = None, properties: CsvValue | None = None,
        sortby: str | None = None, crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        yield from self.collection(collection_id).items_pages(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )

    def iter_items(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        page_size: int | None = None, bbox: BboxValue | None = None, datetime: str | None = None,
        filter: str | None = None, ids: CsvValue | None = None, properties: CsvValue | None = None,
        sortby: str | None = None, crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        yield from self.collection(collection_id).iter_items(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )

    def item(
        self, collection_id: FeatureId, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
    ) -> JsonObject:
        """Get one GeoJSON feature by id. ``coordRefSys`` holds the CRS that the response states."""
        return self.collection(collection_id).item(
            feature_id, response_format=response_format, extra_params=extra_params, crs=crs
        )

    def create_item(
        self, collection_id: FeatureId, feature: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Create one GeoJSON feature in a collection."""
        return self.collection(collection_id).create_item(
            feature, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )

    def replace_item(
        self, collection_id: FeatureId, feature_id: FeatureId, feature: Mapping[str, Any], *,
        response_format: str = "json", extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Replace one GeoJSON feature in a collection."""
        return self.collection(collection_id).replace_item(
            feature_id, feature, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )

    def patch_item(
        self, collection_id: FeatureId, feature_id: FeatureId, patch: Mapping[str, Any], *,
        response_format: str = "json", extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Patch one GeoJSON feature in a collection."""
        return self.collection(collection_id).patch_item(
            feature_id, patch, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )

    def delete_item(
        self, collection_id: FeatureId, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete one GeoJSON feature from a collection."""
        self.collection(collection_id).delete_item(
            feature_id, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
# gen_sync: end HonuaOgcFeatures


# gen_sync: begin HonuaOgcFeatureCollection from AsyncHonuaOgcFeatureCollection
# AUTO-GENERATED from AsyncHonuaOgcFeatureCollection by scripts/gen_sync.py — do not edit by hand.
class HonuaOgcFeatureCollection(_SyncOgcCollectionH3Mixin, _SyncProtocol):
    """Collection-bound synchronous OGC API Features wrapper."""

    def __init__(self, client: SupportsSyncRequest, collection_id: FeatureId) -> None:
        super().__init__(client)
        self.collection_id = collection_id

    def metadata(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        return self._json(
            "GET", ogc_collection_path(self.collection_id), params=_params({"f": response_format}, extra_params)
        )

    def queryables(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        return self._json(
            "GET",
            f"{ogc_collection_path(self.collection_id)}/queryables",
            params=_params({"f": response_format}, extra_params),
        )

    def items(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, bbox: BboxValue | None = None,
        datetime: str | None = None, filter: str | None = None, ids: CsvValue | None = None,
        properties: CsvValue | None = None, sortby: str | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        response = self.client._request(
            "GET",
            f"{ogc_collection_path(self.collection_id)}/items",
            params=ogc_items_params(
                response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
                bbox=bbox, datetime=datetime, filter=filter, ids=ids, properties=properties, sortby=sortby, crs=crs,
            ),
            timeout=timeout, extra_headers=extra_headers,
        )
        return page_with_crs(response)

    def items_all(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, page_size: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return list(
            self.iter_items(
                response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
                page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
                properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
            )
        )

    def items_pages(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, page_size: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        params = ogc_items_params(
            response_format=response_format, extra_params=extra_params, bbox=bbox, datetime=datetime,
            filter=filter, ids=ids, properties=properties, sortby=sortby, crs=crs,
        )
        yield from walk_json_pages(
            self.client,
            item_pages(self.collection_id, params, query_page_window(params, (page_size, limit, offset))),
            timeout=timeout, extra_headers=extra_headers,
        )

    def iter_items(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, page_size: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        pages = self.items_pages(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )
        yield from walk_rows(pages, _features_from_page, limit)

    def item(
        self, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
    ) -> JsonObject:
        """Get one GeoJSON feature by id. ``coordRefSys`` holds the CRS that the response states."""
        response = self.client._request(
            "GET",
            ogc_item_path(self.collection_id, feature_id),
            params=ogc_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
        )
        return json_with_crs(response)

    def create_item(
        self, feature: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Create one GeoJSON feature in this collection."""
        response = self.client._request(
            "POST", f"{ogc_collection_path(self.collection_id)}/items",
            params=_params({"f": response_format}, extra_params), json_body=feature,
            headers={"Content-Type": "application/geo+json", **content_crs_header(feature, crs, extra_headers)},
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
        return json_with_crs(response)

    def replace_item(
        self, feature_id: FeatureId, feature: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Replace one GeoJSON feature in this collection."""
        response = self.client._request(
            "PUT", ogc_item_path(self.collection_id, feature_id),
            params=_params({"f": response_format}, extra_params), json_body=feature,
            headers={"Content-Type": "application/geo+json", **content_crs_header(feature, crs, extra_headers)},
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
        return json_with_crs(response)

    def patch_item(
        self, feature_id: FeatureId, patch: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Patch one GeoJSON feature in this collection."""
        response = self.client._request(
            "PATCH", ogc_item_path(self.collection_id, feature_id),
            params=_params({"f": response_format}, extra_params), json_body=patch,
            headers={"Content-Type": "application/merge-patch+json", **content_crs_header(patch, crs, extra_headers)},
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
        return json_with_crs(response)

    def delete_item(
        self, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete one GeoJSON feature from this collection."""
        self._json(
            "DELETE", ogc_item_path(self.collection_id, feature_id),
            params=ogc_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
# gen_sync: end HonuaOgcFeatureCollection


class AsyncHonuaOgcFeatures(_AsyncOgcH3Mixin, _AsyncProtocol):
    """Asynchronous OGC API Features entry point."""

    def collection(self, collection_id: FeatureId) -> "AsyncHonuaOgcFeatureCollection":
        """Return a collection-bound async OGC Features wrapper."""
        return AsyncHonuaOgcFeatureCollection(self.client, collection_id)

    async def landing(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get the OGC API Features landing page."""
        return await self._json("GET", OGC_FEATURES_ROOT, params=_params({"f": response_format}, extra_params))

    async def conformance(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get OGC API conformance classes."""
        return await self._json(
            "GET", f"{OGC_FEATURES_ROOT}/conformance", params=_params({"f": response_format}, extra_params)
        )

    async def collections(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """List OGC API Features collections."""
        payload = await self._json(
            "GET", f"{OGC_FEATURES_ROOT}/collections", params=_params({"f": response_format}, extra_params)
        )
        return with_rows(payload, "collections")

    async def get_collection(
        self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get metadata for one OGC API Features collection."""
        return await self.collection(collection_id).metadata(response_format=response_format, extra_params=extra_params)

    async def queryables(
        self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        """Get queryable property metadata for one collection."""
        return await self.collection(collection_id).queryables(
            response_format=response_format, extra_params=extra_params
        )

    async def items(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        """List GeoJSON items for one collection."""
        return await self.collection(collection_id).items(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            bbox=bbox, datetime=datetime, filter=filter, ids=ids, properties=properties,
            sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )

    async def items_all(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        page_size: int | None = None, bbox: BboxValue | None = None, datetime: str | None = None,
        filter: str | None = None, ids: CsvValue | None = None, properties: CsvValue | None = None,
        sortby: str | None = None, crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        """Page through collection items and return all fetched features."""
        return await self.collection(collection_id).items_all(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )

    async def items_pages(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        page_size: int | None = None, bbox: BboxValue | None = None, datetime: str | None = None,
        filter: str | None = None, ids: CsvValue | None = None, properties: CsvValue | None = None,
        sortby: str | None = None, crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        async for page in self.collection(collection_id).items_pages(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        ):
            yield page

    async def iter_items(
        self, collection_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, limit: int | None = None, offset: int | None = None,
        page_size: int | None = None, bbox: BboxValue | None = None, datetime: str | None = None,
        filter: str | None = None, ids: CsvValue | None = None, properties: CsvValue | None = None,
        sortby: str | None = None, crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        async for item in self.collection(collection_id).iter_items(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        ):
            yield item

    async def item(
        self, collection_id: FeatureId, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
    ) -> JsonObject:
        """Get one GeoJSON feature by id. ``coordRefSys`` holds the CRS that the response states."""
        return await self.collection(collection_id).item(
            feature_id, response_format=response_format, extra_params=extra_params, crs=crs
        )

    async def create_item(
        self, collection_id: FeatureId, feature: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Create one GeoJSON feature in a collection."""
        return await self.collection(collection_id).create_item(
            feature, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )

    async def replace_item(
        self, collection_id: FeatureId, feature_id: FeatureId, feature: Mapping[str, Any], *,
        response_format: str = "json", extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Replace one GeoJSON feature in a collection."""
        return await self.collection(collection_id).replace_item(
            feature_id, feature, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )

    async def patch_item(
        self, collection_id: FeatureId, feature_id: FeatureId, patch: Mapping[str, Any], *,
        response_format: str = "json", extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Patch one GeoJSON feature in a collection."""
        return await self.collection(collection_id).patch_item(
            feature_id, patch, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )

    async def delete_item(
        self, collection_id: FeatureId, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete one GeoJSON feature from a collection."""
        await self.collection(collection_id).delete_item(
            feature_id, response_format=response_format, extra_params=extra_params, crs=crs,
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )


class AsyncHonuaOgcFeatureCollection(_AsyncOgcCollectionH3Mixin, _AsyncProtocol):
    """Collection-bound asynchronous OGC API Features wrapper."""

    def __init__(self, client: SupportsAsyncRequest, collection_id: FeatureId) -> None:
        super().__init__(client)
        self.collection_id = collection_id

    async def metadata(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        return await self._json(
            "GET", ogc_collection_path(self.collection_id), params=_params({"f": response_format}, extra_params)
        )

    async def queryables(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None
    ) -> JsonObject:
        return await self._json(
            "GET",
            f"{ogc_collection_path(self.collection_id)}/queryables",
            params=_params({"f": response_format}, extra_params),
        )

    async def items(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, bbox: BboxValue | None = None,
        datetime: str | None = None, filter: str | None = None, ids: CsvValue | None = None,
        properties: CsvValue | None = None, sortby: str | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        response = await self.client._request(
            "GET",
            f"{ogc_collection_path(self.collection_id)}/items",
            params=ogc_items_params(
                response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
                bbox=bbox, datetime=datetime, filter=filter, ids=ids, properties=properties, sortby=sortby, crs=crs,
            ),
            timeout=timeout, extra_headers=extra_headers,
        )
        return page_with_crs(response)

    async def items_all(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, page_size: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            item
            async for item in self.iter_items(
                response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
                page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
                properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
            )
        ]

    async def items_pages(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, page_size: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        params = ogc_items_params(
            response_format=response_format, extra_params=extra_params, bbox=bbox, datetime=datetime,
            filter=filter, ids=ids, properties=properties, sortby=sortby, crs=crs,
        )
        async for page in walk_json_pages_async(
            self.client,
            item_pages(self.collection_id, params, query_page_window(params, (page_size, limit, offset))),
            timeout=timeout, extra_headers=extra_headers,
        ):
            yield page

    async def iter_items(
        self, *, response_format: str = "json", extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None, offset: int | None = None, page_size: int | None = None,
        bbox: BboxValue | None = None, datetime: str | None = None, filter: str | None = None,
        ids: CsvValue | None = None, properties: CsvValue | None = None, sortby: str | None = None,
        crs: str | None = None, timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        pages = self.items_pages(
            response_format=response_format, extra_params=extra_params, limit=limit, offset=offset,
            page_size=page_size, bbox=bbox, datetime=datetime, filter=filter, ids=ids,
            properties=properties, sortby=sortby, crs=crs, timeout=timeout, extra_headers=extra_headers,
        )
        async for item in walk_rows_async(pages, _features_from_page, limit):
            yield item

    async def item(
        self, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
    ) -> JsonObject:
        """Get one GeoJSON feature by id. ``coordRefSys`` holds the CRS that the response states."""
        response = await self.client._request(
            "GET",
            ogc_item_path(self.collection_id, feature_id),
            params=ogc_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
        )
        return json_with_crs(response)

    async def create_item(
        self, feature: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Create one GeoJSON feature in this collection."""
        response = await self.client._request(
            "POST", f"{ogc_collection_path(self.collection_id)}/items",
            params=_params({"f": response_format}, extra_params), json_body=feature,
            headers={"Content-Type": "application/geo+json", **content_crs_header(feature, crs, extra_headers)},
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
        return json_with_crs(response)

    async def replace_item(
        self, feature_id: FeatureId, feature: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Replace one GeoJSON feature in this collection."""
        response = await self.client._request(
            "PUT", ogc_item_path(self.collection_id, feature_id),
            params=_params({"f": response_format}, extra_params), json_body=feature,
            headers={"Content-Type": "application/geo+json", **content_crs_header(feature, crs, extra_headers)},
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
        return json_with_crs(response)

    async def patch_item(
        self, feature_id: FeatureId, patch: Mapping[str, Any], *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Patch one GeoJSON feature in this collection."""
        response = await self.client._request(
            "PATCH", ogc_item_path(self.collection_id, feature_id),
            params=_params({"f": response_format}, extra_params), json_body=patch,
            headers={"Content-Type": "application/merge-patch+json", **content_crs_header(patch, crs, extra_headers)},
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )
        return json_with_crs(response)

    async def delete_item(
        self, feature_id: FeatureId, *, response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None, crs: str | None = None,
        timeout: float | httpx.Timeout | None = None, extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete one GeoJSON feature from this collection."""
        await self._json(
            "DELETE", ogc_item_path(self.collection_id, feature_id),
            params=ogc_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
            timeout=timeout, extra_headers=extra_headers, idempotency_key=idempotency_key,
        )


__all__ = [
    "AsyncHonuaOgcFeatureCollection", "AsyncHonuaOgcFeatures", "BboxValue",
    "CsvValue", "FeatureId", "HonuaOgcFeatureCollection", "HonuaOgcFeatures", "JsonObject",
]
