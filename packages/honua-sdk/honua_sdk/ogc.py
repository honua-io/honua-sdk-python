"""OGC API Features wrappers for Honua Server."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from copy import deepcopy
from typing import Any

import httpx

from ._async_page_walker import walk_json_pages_async, walk_rows_async
from ._axis_order import _puts_north_first
from ._bbox import format_bbox
from ._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from ._feature_reference import axis_uri, feature_reference, geojson_reference
from ._geojson_crs import UNKNOWN_CRS_MEMBER, with_page_crs_on_features
from ._http import encode_path_segment
from ._json_pages import JsonPageRequest, JsonPageSource, PageLayout, dict_rows, query_page_window
from ._page_walk import PageWindow
from ._page_walker import walk_json_pages, walk_rows
from ._responses import parse_json_response_body, with_rows
from ._result_crs import _GEOJSON_DEFAULT_CRS, _crs_from_spatial_reference, _is_crs84, crs_uri
from .protocols._h3 import (
    _AsyncOgcCollectionH3Mixin,
    _AsyncOgcH3Mixin,
    _SyncOgcCollectionH3Mixin,
    _SyncOgcH3Mixin,
)

FeatureId = str | int
JsonObject = dict[str, Any]
CsvValue = str | Sequence[str | int | float]
BboxValue = str | Sequence[int | float]


def _metadata_params(
    *,
    response_format: str = "json",
    extra_params: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {"f": response_format}
    if extra_params:
        params.update(extra_params)
    return params


def _comma_text(value: CsvValue) -> str:
    if isinstance(value, str):
        return value
    return ",".join(str(item) for item in value)


def _items_params(
    *,
    response_format: str = "json",
    extra_params: Mapping[str, Any] | None = None,
    limit: int | None = None,
    offset: int | None = None,
    bbox: BboxValue | None = None,
    datetime: str | None = None,
    filter: str | None = None,
    ids: CsvValue | None = None,
    properties: CsvValue | None = None,
    sortby: str | None = None,
    crs: str | None = None,
) -> dict[str, Any]:
    params = _metadata_params(response_format=response_format, extra_params=extra_params)
    if limit is not None:
        params["limit"] = limit
    if offset is not None:
        params["offset"] = offset
    if bbox is not None:
        params["bbox"] = format_bbox(bbox)
    if datetime is not None:
        params["datetime"] = datetime
    if filter is not None:
        params["filter"] = filter
    if ids is not None:
        params["ids"] = _comma_text(ids)
    if properties is not None:
        params["properties"] = _comma_text(properties)
    if sortby is not None:
        params["sortby"] = sortby
    if crs is not None:
        params["crs"] = crs
    return params


def _item_params(
    *,
    response_format: str = "json",
    extra_params: Mapping[str, Any] | None = None,
    crs: str | None = None,
) -> dict[str, Any]:
    params = _metadata_params(response_format=response_format, extra_params=extra_params)
    if crs is not None:
        params["crs"] = crs
    return params


#: A URI, or an authority and a code.
_CRS_IDENTIFIER = re.compile(r"[^\s<>\"\[\]:]+:[^\s<>\"\[\]]+")


def _stated_crs(feature: Mapping[str, Any]) -> str | None:
    """Return the CRS that the geometry of *feature*, or else *feature*, names. ``None`` means longitude, latitude."""
    named = feature.get("coordRefSys")
    if named is not None and not isinstance(named, str):
        raise ValueError(f"Name the coordinate system with crs. The coordRefSys is not an identifier: {named!r}.")
    reference = feature_reference(feature)
    if uri := axis_uri(reference):
        return uri
    if not feature.get("geometry") or reference is None:
        return None
    crs = _crs_from_spatial_reference(reference)
    if crs == _GEOJSON_DEFAULT_CRS:
        return None
    if crs is None or _puts_north_first(crs):
        raise ValueError(
            f"The geometry is in {crs or 'an unknown system'} by the statement of the feature, which does not say in"
            " which axis order. Name the coordinate system of the geometry with crs."
        )
    return crs


def _content_crs(
    feature: Mapping[str, Any], crs: str | None, extra_headers: Mapping[str, str] | None
) -> dict[str, str]:
    """Return the header that names the CRS of the coordinates in *feature*, when the caller stated it.

    ``crs`` comes before a ``Content-Crs`` of the caller's own, which comes before what the feature states.
    A geometry in a system that is unknown, or that only fixes x, y order for a north-first system, is refused.
    """
    own_header = {name.lower(): value for name, value in (extra_headers or {}).items()}.get("content-crs")
    stated = crs if crs is not None else own_header
    if stated is None:
        stated = _stated_crs(feature)
    if stated is None:
        return {}
    identifier = crs_uri(stated).strip() if isinstance(stated, str) else ""
    if not identifier.isascii() or not _CRS_IDENTIFIER.fullmatch(identifier):
        raise ValueError(f"Name the coordinate system of the geometry with crs. This is not an identifier: {stated!r}.")
    return {"Content-Crs": f"<{identifier}>"}


def _collection_path(collection_id: FeatureId) -> str:
    return f"/ogc/features/collections/{encode_path_segment(str(collection_id))}"


def _item_path(collection_id: FeatureId, feature_id: FeatureId) -> str:
    return f"{_collection_path(collection_id)}/items/{encode_path_segment(str(feature_id))}"


def _features_from_collection(response: Mapping[str, Any]) -> list[JsonObject]:
    return dict_rows(response, "features")


def _asks_for_another_crs(request: httpx.Request) -> bool:
    """Whether *request* asks for other coordinates than the longitude, latitude of GeoJSON."""
    asked_for = request.url.params.get("crs")
    return bool(asked_for) and not _is_crs84(asked_for)


def _json_with_crs(response: httpx.Response) -> JsonObject:
    """Return a JSON body that states the CRS of its coordinates, from the ``Content-Crs`` header.

    When the request named a CRS and the response names none, the body states that it is unknown.
    """
    body = parse_json_response_body(response)
    content_crs = response.headers.get("Content-Crs", "").strip().strip("<>")
    if content_crs:
        body.setdefault("coordRefSys", content_crs)
    elif _asks_for_another_crs(response.request) and geojson_reference(body) is None:
        body.update(deepcopy(UNKNOWN_CRS_MEMBER))
    return body


def _page_with_crs(response: httpx.Response) -> JsonObject:
    """Return a JSON page of features, each of which keeps the CRS of its coordinates, as :meth:`item` returns them."""
    return with_page_crs_on_features(with_rows(_json_with_crs(response), "features"))


_ITEM_PAGES = PageLayout(
    _features_from_collection,
    lambda feature: feature.get("id"),
    ends_without_link=True,
    parse_page=_page_with_crs,
)


def _item_pages(collection_id: FeatureId, params: Mapping[str, Any], window: PageWindow) -> JsonPageSource:
    first = JsonPageRequest("GET", f"{_collection_path(collection_id)}/items", params)
    return JsonPageSource(_ITEM_PAGES, first, window)


class HonuaOgcFeatures(_SyncOgcH3Mixin):
    """Synchronous OGC API Features entry point."""

    def __init__(self, client: SupportsSyncRequest) -> None:
        self.client = client

    def collection(self, collection_id: FeatureId) -> "HonuaOgcFeatureCollection":
        """Return a collection-bound OGC Features wrapper."""
        return HonuaOgcFeatureCollection(self.client, collection_id)

    def landing(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        """Get the OGC API Features landing page."""
        return self.client._request_json(
            "GET",
            "/ogc/features",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    def conformance(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        """Get OGC API conformance classes."""
        return self.client._request_json(
            "GET",
            "/ogc/features/conformance",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    def collections(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        """List OGC API Features collections."""
        payload = self.client._request_json(
            "GET",
            "/ogc/features/collections",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )
        return with_rows(payload, "collections")

    def get_collection(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        """Get metadata for one OGC API Features collection."""
        return self.client._request_json(
            "GET",
            _collection_path(collection_id),
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    def queryables(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        """Get queryable property metadata for one collection."""
        return self.client._request_json(
            "GET",
            f"{_collection_path(collection_id)}/queryables",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    def items(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        """List GeoJSON items for one collection."""
        response = self.client._request(
            "GET",
            f"{_collection_path(collection_id)}/items",
            params=_items_params(
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                ids=ids,
                properties=properties,
                sortby=sortby,
                crs=crs,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _page_with_crs(response)

    def items_all(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        """Page through collection items and return all fetched features."""
        return list(
            self.iter_items(
                collection_id,
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                page_size=page_size,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                ids=ids,
                properties=properties,
                sortby=sortby,
                crs=crs,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        )

    def items_pages(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        yield from self.collection(collection_id).items_pages(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def iter_items(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        yield from self.collection(collection_id).iter_items(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
    ) -> JsonObject:
        """Get one GeoJSON feature by id. ``coordRefSys`` holds the CRS that the response states."""
        response = self.client._request(
            "GET",
            _item_path(collection_id, feature_id),
            params=_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
        )
        return _json_with_crs(response)

    def create_item(
        self,
        collection_id: FeatureId,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Create one GeoJSON feature in a collection.

        ``crs`` names the coordinate system of the geometry, whose coordinates are in the axis
        order that this system defines. Without it, the ``coordRefSys`` of the feature counts,
        which :meth:`item` sets. A geometry without either is longitude, latitude.
        """
        response = self.client._request(
            "POST",
            f"{_collection_path(collection_id)}/items",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
            json_body=feature,
            headers={"Content-Type": "application/geo+json", **_content_crs(feature, crs, extra_headers)},
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        return _json_with_crs(response)

    def replace_item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Replace one GeoJSON feature in a collection.

        ``crs`` names the coordinate system of the geometry, whose coordinates are in the axis
        order that this system defines. Without it, the ``coordRefSys`` of the feature counts,
        which :meth:`item` sets. A geometry without either is longitude, latitude.
        """
        response = self.client._request(
            "PUT",
            _item_path(collection_id, feature_id),
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
            json_body=feature,
            headers={"Content-Type": "application/geo+json", **_content_crs(feature, crs, extra_headers)},
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        return _json_with_crs(response)

    def patch_item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        patch: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        """Patch one GeoJSON feature in a collection.

        ``crs`` names the coordinate system of the geometry, whose coordinates are in the axis
        order that this system defines. Without it, the ``coordRefSys`` of the feature counts,
        which :meth:`item` sets. A geometry without either is longitude, latitude.
        """
        response = self.client._request(
            "PATCH",
            _item_path(collection_id, feature_id),
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
            json_body=patch,
            headers={"Content-Type": "application/merge-patch+json", **_content_crs(patch, crs, extra_headers)},
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        return _json_with_crs(response)

    def delete_item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete one GeoJSON feature from a collection."""
        self.client._request_json(
            "DELETE",
            _item_path(collection_id, feature_id),
            params=_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )


class HonuaOgcFeatureCollection(_SyncOgcCollectionH3Mixin):
    """Collection-bound synchronous OGC API Features wrapper."""

    def __init__(self, client: SupportsSyncRequest, collection_id: FeatureId) -> None:
        self.client = client
        self.collection_id = collection_id

    def metadata(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return HonuaOgcFeatures(self.client).get_collection(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    def queryables(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return HonuaOgcFeatures(self.client).queryables(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    def items(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return HonuaOgcFeatures(self.client).items(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def items_all(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return list(
            self.iter_items(
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                page_size=page_size,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                ids=ids,
                properties=properties,
                sortby=sortby,
                crs=crs,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        )

    def items_pages(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        params = _items_params(
            response_format=response_format,
            extra_params=extra_params,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
        )
        yield from walk_json_pages(
            self.client,
            _item_pages(self.collection_id, params, query_page_window(params, (page_size, limit, offset))),
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def iter_items(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[JsonObject]:
        pages = self.items_pages(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        yield from walk_rows(pages, _features_from_collection, limit)

    def item(
        self,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
    ) -> JsonObject:
        return HonuaOgcFeatures(self.client).item(
            self.collection_id,
            feature_id,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
        )

    def create_item(
        self,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return HonuaOgcFeatures(self.client).create_item(
            self.collection_id,
            feature,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    def replace_item(
        self,
        feature_id: FeatureId,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return HonuaOgcFeatures(self.client).replace_item(
            self.collection_id,
            feature_id,
            feature,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    def patch_item(
        self,
        feature_id: FeatureId,
        patch: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return HonuaOgcFeatures(self.client).patch_item(
            self.collection_id,
            feature_id,
            patch,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    def delete_item(
        self,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        HonuaOgcFeatures(self.client).delete_item(
            self.collection_id,
            feature_id,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )


class AsyncHonuaOgcFeatures(_AsyncOgcH3Mixin):
    """Asynchronous OGC API Features entry point."""

    def __init__(self, client: SupportsAsyncRequest) -> None:
        self.client = client

    def collection(self, collection_id: FeatureId) -> "AsyncHonuaOgcFeatureCollection":
        """Return a collection-bound async OGC Features wrapper."""
        return AsyncHonuaOgcFeatureCollection(self.client, collection_id)

    async def landing(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return await self.client._request_json(
            "GET",
            "/ogc/features",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    async def conformance(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return await self.client._request_json(
            "GET",
            "/ogc/features/conformance",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    async def collections(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        payload = await self.client._request_json(
            "GET",
            "/ogc/features/collections",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )
        return with_rows(payload, "collections")

    async def get_collection(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return await self.client._request_json(
            "GET",
            _collection_path(collection_id),
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    async def queryables(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return await self.client._request_json(
            "GET",
            f"{_collection_path(collection_id)}/queryables",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
        )

    async def items(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        response = await self.client._request(
            "GET",
            f"{_collection_path(collection_id)}/items",
            params=_items_params(
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                ids=ids,
                properties=properties,
                sortby=sortby,
                crs=crs,
            ),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _page_with_crs(response)

    async def items_all(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            item
            async for item in self.iter_items(
                collection_id,
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                page_size=page_size,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                ids=ids,
                properties=properties,
                sortby=sortby,
                crs=crs,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

    async def items_pages(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        async for page in self.collection(collection_id).items_pages(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            yield page

    async def iter_items(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        async for item in self.collection(collection_id).iter_items(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            yield item

    async def item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
    ) -> JsonObject:
        """Get one GeoJSON feature by id. ``coordRefSys`` holds the CRS that the response states."""
        response = await self.client._request(
            "GET",
            _item_path(collection_id, feature_id),
            params=_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
        )
        return _json_with_crs(response)

    async def create_item(
        self,
        collection_id: FeatureId,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        response = await self.client._request(
            "POST",
            f"{_collection_path(collection_id)}/items",
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
            json_body=feature,
            headers={"Content-Type": "application/geo+json", **_content_crs(feature, crs, extra_headers)},
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        return _json_with_crs(response)

    async def replace_item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        response = await self.client._request(
            "PUT",
            _item_path(collection_id, feature_id),
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
            json_body=feature,
            headers={"Content-Type": "application/geo+json", **_content_crs(feature, crs, extra_headers)},
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        return _json_with_crs(response)

    async def patch_item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        patch: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        response = await self.client._request(
            "PATCH",
            _item_path(collection_id, feature_id),
            params=_metadata_params(response_format=response_format, extra_params=extra_params),
            json_body=patch,
            headers={"Content-Type": "application/merge-patch+json", **_content_crs(patch, crs, extra_headers)},
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        return _json_with_crs(response)

    async def delete_item(
        self,
        collection_id: FeatureId,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        await self.client._request_json(
            "DELETE",
            _item_path(collection_id, feature_id),
            params=_item_params(response_format=response_format, extra_params=extra_params, crs=crs),
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )


class AsyncHonuaOgcFeatureCollection(_AsyncOgcCollectionH3Mixin):
    """Collection-bound asynchronous OGC API Features wrapper."""

    def __init__(self, client: SupportsAsyncRequest, collection_id: FeatureId) -> None:
        self.client = client
        self.collection_id = collection_id

    async def metadata(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return await AsyncHonuaOgcFeatures(self.client).get_collection(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    async def queryables(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
    ) -> JsonObject:
        return await AsyncHonuaOgcFeatures(self.client).queryables(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    async def items(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return await AsyncHonuaOgcFeatures(self.client).items(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def items_all(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[JsonObject]:
        return [
            item
            async for item in self.iter_items(
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                page_size=page_size,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                ids=ids,
                properties=properties,
                sortby=sortby,
                crs=crs,
                timeout=timeout,
                extra_headers=extra_headers,
            )
        ]

    async def items_pages(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        params = _items_params(
            response_format=response_format,
            extra_params=extra_params,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
        )
        async for page in walk_json_pages_async(
            self.client,
            _item_pages(self.collection_id, params, query_page_window(params, (page_size, limit, offset))),
            timeout=timeout,
            extra_headers=extra_headers,
        ):
            yield page

    async def iter_items(
        self,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[JsonObject]:
        pages = self.items_pages(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            ids=ids,
            properties=properties,
            sortby=sortby,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        async for item in walk_rows_async(pages, _features_from_collection, limit):
            yield item

    async def item(
        self,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
    ) -> JsonObject:
        return await AsyncHonuaOgcFeatures(self.client).item(
            self.collection_id,
            feature_id,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
        )

    async def create_item(
        self,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return await AsyncHonuaOgcFeatures(self.client).create_item(
            self.collection_id,
            feature,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def replace_item(
        self,
        feature_id: FeatureId,
        feature: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return await AsyncHonuaOgcFeatures(self.client).replace_item(
            self.collection_id,
            feature_id,
            feature,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def patch_item(
        self,
        feature_id: FeatureId,
        patch: Mapping[str, Any],
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> JsonObject:
        return await AsyncHonuaOgcFeatures(self.client).patch_item(
            self.collection_id,
            feature_id,
            patch,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )

    async def delete_item(
        self,
        feature_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Mapping[str, Any] | None = None,
        crs: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        await AsyncHonuaOgcFeatures(self.client).delete_item(
            self.collection_id,
            feature_id,
            response_format=response_format,
            extra_params=extra_params,
            crs=crs,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )


__all__ = [
    "AsyncHonuaOgcFeatureCollection",
    "AsyncHonuaOgcFeatures",
    "BboxValue",
    "CsvValue",
    "FeatureId",
    "HonuaOgcFeatureCollection",
    "HonuaOgcFeatures",
    "JsonObject",
]
