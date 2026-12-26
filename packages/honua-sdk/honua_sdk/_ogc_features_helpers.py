"""Shared path, parameter, and Content-Crs helpers for OGC API Features clients."""

from __future__ import annotations

import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

import httpx

from ._axis_order import _puts_north_first
from ._feature_reference import axis_uri, feature_reference, geojson_reference
from ._geojson_crs import UNKNOWN_CRS_MEMBER, with_page_crs_on_features
from ._http import encode_path_segment
from ._json_pages import JsonPageRequest, JsonPageSource, PageLayout
from ._page_walk import PageWindow
from ._responses import parse_json_response_body, with_rows
from ._result_crs import _GEOJSON_DEFAULT_CRS, _crs_from_spatial_reference, _is_crs84, crs_uri
from .protocols._base import (
    BboxValue,
    CsvValue,
    FeatureId,
    JsonObject,
    _features_from_page,
    _ogc_collection_path,
    _ogc_records_params,
    _params,
)

OGC_FEATURES_ROOT = "/ogc/features"

#: A URI, or an authority and a code.
_CRS_IDENTIFIER = re.compile(r"[^\s<>\"\[\]:]+:[^\s<>\"\[\]]+")


def ogc_collection_path(collection_id: FeatureId) -> str:
    """Return the OGC API Features collection resource path."""
    return _ogc_collection_path(OGC_FEATURES_ROOT, collection_id)


def ogc_item_path(collection_id: FeatureId, feature_id: FeatureId) -> str:
    """Return the OGC API Features single-item resource path."""
    return f"{ogc_collection_path(collection_id)}/items/{encode_path_segment(str(feature_id))}"


def ogc_items_params(  # noqa: PLR0913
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
    """Build OGC API Features ``/items`` query parameters using the shared base helper."""
    params = _ogc_records_params(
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
    )
    if crs is not None:
        params["crs"] = crs
    return params


def ogc_item_params(
    *,
    response_format: str = "json",
    extra_params: Mapping[str, Any] | None = None,
    crs: str | None = None,
) -> dict[str, Any]:
    """Build OGC API Features single-item query parameters."""
    params = _params({"f": response_format}, extra_params)
    if crs is not None:
        params["crs"] = crs
    return params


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


def content_crs_header(
    feature: Mapping[str, Any], crs: str | None, extra_headers: Mapping[str, str] | None
) -> dict[str, str]:
    """Return the ``Content-Crs`` header for *feature*, when the caller or feature states one."""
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


def _asks_for_another_crs(request: httpx.Request) -> bool:
    """Whether *request* asks for other coordinates than the longitude, latitude of GeoJSON."""
    asked_for = request.url.params.get("crs")
    return bool(asked_for) and not _is_crs84(asked_for)


def json_with_crs(response: httpx.Response) -> JsonObject:
    """Return a JSON body that states the CRS of its coordinates, from the ``Content-Crs`` header."""
    body = parse_json_response_body(response)
    content_crs = response.headers.get("Content-Crs", "").strip().strip("<>")
    if content_crs:
        body.setdefault("coordRefSys", content_crs)
    elif _asks_for_another_crs(response.request) and geojson_reference(body) is None:
        body.update(deepcopy(UNKNOWN_CRS_MEMBER))
    return body


def page_with_crs(response: httpx.Response) -> JsonObject:
    """Return a JSON page of features, each of which keeps the CRS of its coordinates."""
    return with_page_crs_on_features(with_rows(json_with_crs(response), "features"))


_ITEM_PAGES = PageLayout(
    _features_from_page,
    lambda feature: feature.get("id"),
    ends_without_link=True,
    parse_page=page_with_crs,
)


def item_pages(collection_id: FeatureId, params: Mapping[str, Any], window: PageWindow) -> JsonPageSource:
    """Build a :class:`JsonPageSource` for an OGC API Features collection's items."""
    first = JsonPageRequest("GET", f"{ogc_collection_path(collection_id)}/items", params)
    return JsonPageSource(_ITEM_PAGES, first, window)
