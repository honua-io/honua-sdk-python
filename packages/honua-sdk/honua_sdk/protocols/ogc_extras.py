"""OGC API Maps/Tiles/Coverages/Processes protocol clients."""

# ruff: noqa: E501, PLR0913

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import Any

from honua_sdk._async_page_walker import walk_json_pages_async, walk_rows_async
from honua_sdk._bbox import format_bbox
from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import encode_path_segment
from honua_sdk._json_pages import JsonPageRequest, JsonPageSource, PageLayout, query_page_window
from honua_sdk._page_walk import PageWindow
from honua_sdk._page_walker import walk_json_pages, walk_rows
from honua_sdk._responses import check_content, with_rows

from ._base import (
    BboxValue,
    CsvValue,
    FeatureId,
    JsonObject,
    Params,
    _AsyncProtocol,
    _csv,
    _ogc_collection_path,
    _ogc_records_params,
    _params,
    _records_from_page,
    _SyncProtocol,
)
from ._coverage_models import CoverageDomainSet, CoverageRangeType, CoverageRequest, CoverageResult
from ._coverage_parsers import (
    CoverageFetchSpec,
    fetch_coverage_async,
    fetch_coverage_sync,
    normalize_coverage_domain_set,
    normalize_coverage_range_type,
)
from ._coverage_query import build_ogc_coverage_query


def _coverage_window_params(
    *,
    response_format: str,
    bbox: BboxValue | None,
    bbox_crs: str | None,
    crs: str | None,
    scale_size: str | None,
    scale_factor: float | None,
    resolution: str | None,
    properties: CsvValue | None,
    datetime: str | None,
    extra_params: Params,
) -> dict[str, Any]:
    """Build the query params for a windowed/subset OGC Coverages read.

    Maps the SDK's snake_case keyword arguments onto the kebab-case query
    parameters the Honua coverage handler reads (``bbox``, ``bbox-crs``,
    ``crs``, ``scale-size``, ``scale-factor``, ``resolution``,
    ``properties``, ``datetime``). Only set parameters are emitted, so an
    unwindowed call still requests the whole coverage. Note: the server
    rejects the OGC ``subset`` parameter and ``scale-axes`` — use ``bbox``
    for spatial subsetting and ``scale-size``/``scale-factor`` for scaling.
    """
    params: dict[str, Any] = {"f": response_format}
    if bbox is not None:
        params["bbox"] = format_bbox(bbox)
    if bbox_crs is not None:
        params["bbox-crs"] = bbox_crs
    if crs is not None:
        params["crs"] = crs
    if scale_size is not None:
        params["scale-size"] = scale_size
    if scale_factor is not None:
        params["scale-factor"] = scale_factor
    if resolution is not None:
        params["resolution"] = resolution
    if properties is not None:
        params["properties"] = _csv(properties)
    if datetime is not None:
        params["datetime"] = datetime
    return _params(params, extra_params)


def _with_records(payload: JsonObject) -> JsonObject:
    """Return *payload*, or raise when it lists no records."""
    _records_from_page(payload)
    return payload


class OgcMapsClient(_SyncProtocol):
    """OGC API Maps wrapper."""

    root = "/ogc/maps"

    def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    def openapi(self) -> JsonObject:
        return self._json("GET", f"{self.root}/openapi.json")

    def map(self, *, collections: CsvValue, bbox: BboxValue, response_format: str = "png", extra_params: Params = None) -> bytes:
        return self._bytes(f"{self.root}/map", params=_params({"f": response_format, "collections": _csv(collections), "bbox": format_bbox(bbox)}, extra_params))

    def collection_map(self, collection_id: FeatureId, *, bbox: BboxValue, response_format: str = "png", extra_params: Params = None) -> bytes:
        path = f"{_ogc_collection_path(self.root, collection_id)}/map"
        return self._bytes(path, params=_params({"f": response_format, "bbox": format_bbox(bbox)}, extra_params))

    def styled_collection_map(
        self,
        collection_id: FeatureId,
        style_id: str,
        *,
        bbox: BboxValue,
        response_format: str = "png",
        extra_params: Params = None,
    ) -> bytes:
        path = f"{_ogc_collection_path(self.root, collection_id)}/styles/{encode_path_segment(style_id)}/map"
        return self._bytes(path, params=_params({"f": response_format, "bbox": format_bbox(bbox)}, extra_params))

    def collection_tilesets(self, collection_id: FeatureId) -> JsonObject:
        return self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/map/tiles")

    def collection_tileset(self, collection_id: FeatureId, tile_matrix_set_id: str) -> JsonObject:
        path = f"{_ogc_collection_path(self.root, collection_id)}/map/tiles/{encode_path_segment(tile_matrix_set_id)}"
        return self._json("GET", path)


class OgcTilesClient(_SyncProtocol):
    """OGC API Tiles wrapper."""

    root = "/ogc/tiles"

    def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    def collections(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return with_rows(self._json("GET", f"{self.root}/collections", params=_params({"f": response_format}, extra_params)), "collections")

    def collection(self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", _ogc_collection_path(self.root, collection_id), params=_params({"f": response_format}, extra_params))

    def tile_matrix_sets(self) -> JsonObject:
        return with_rows(self._json("GET", f"{self.root}/tileMatrixSets"), "tileMatrixSets")

    def tile_matrix_set(self, tile_matrix_set_id: str) -> JsonObject:
        return self._json("GET", f"{self.root}/tileMatrixSets/{encode_path_segment(tile_matrix_set_id)}")

    def dataset_tilesets(self) -> JsonObject:
        return self._json("GET", f"{self.root}/tiles")

    def collection_tilesets(self, collection_id: FeatureId) -> JsonObject:
        return self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/tiles")

    def tile(
        self,
        tile_matrix_set_id: str,
        tile_matrix: str,
        row: int,
        col: int,
        *,
        collection_id: FeatureId | None = None,
        response_format: str | None = None,
        extra_params: Params = None,
    ) -> bytes:
        """Fetch a tile in the default encoding or a requested format.

        ``response_format`` is sent as the OGC ``f`` query parameter (for
        example, ``"png"`` for a rendered raster tile). ``extra_params``
        passes deployment-specific query parameters and takes precedence over
        ``response_format`` when it also contains ``f``. Omitting both keeps
        the historical request URL unchanged.
        """
        prefix = f"{self.root}/tiles" if collection_id is None else f"{_ogc_collection_path(self.root, collection_id)}/tiles"
        path = f"{prefix}/{encode_path_segment(tile_matrix_set_id)}/{encode_path_segment(tile_matrix)}/{row}/{col}"
        if response_format is None and extra_params is None:
            return self._bytes(path)
        defaults = {"f": response_format} if response_format is not None else None
        return self._bytes(path, params=_params(defaults, extra_params))


class OgcCoveragesClient(_SyncProtocol):
    """OGC API Coverages wrapper."""

    root = "/ogc/coverages"

    def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    def collections(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return with_rows(self._json("GET", f"{self.root}/collections", params=_params({"f": response_format}, extra_params)), "collections")

    def collection(self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", _ogc_collection_path(self.root, collection_id), params=_params({"f": response_format}, extra_params))

    def schema(self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/schema", params=_params({"f": response_format}, extra_params))

    def domain_set(self, collection_id: FeatureId, *, extra_params: Params = None) -> CoverageDomainSet:
        return normalize_coverage_domain_set(self.collection(collection_id, extra_params=extra_params))

    def range_type(self, collection_id: FeatureId, *, extra_params: Params = None) -> CoverageRangeType:
        return normalize_coverage_range_type(collection_id, self.schema(collection_id, extra_params=extra_params))

    def get_coverage(self, collection_id: FeatureId, request: CoverageRequest) -> CoverageResult:
        params, accept, max_bytes = build_ogc_coverage_query(request)
        path = f"{_ogc_collection_path(self.root, collection_id)}/coverage"
        return fetch_coverage_sync(self.client, path, CoverageFetchSpec(params, accept, max_bytes))

    def coverage(
        self,
        collection_id: FeatureId,
        *,
        bbox: BboxValue | None = None,
        bbox_crs: str | None = None,
        crs: str | None = None,
        scale_size: str | None = None,
        scale_factor: float | None = None,
        resolution: str | None = None,
        properties: CsvValue | None = None,
        datetime: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> bytes:
        """Read a coverage, optionally windowed to a subset of the source raster.

        With no subset arguments this returns the whole coverage (as before).
        Pass ``bbox`` (in ``bbox_crs``) to clip a spatial window, and one of
        ``scale_size`` (e.g. ``"x(512),y(512)"``), ``scale_factor``, or
        ``resolution`` to read at a reduced/target resolution rather than
        downloading the full-resolution blob — the raster-GP equivalent of
        reading a clipped, possibly resampled extent. ``properties`` selects a
        band subset; ``datetime`` selects a temporal slice; ``crs`` sets the
        output CRS.
        """
        params = _coverage_window_params(
            response_format=response_format,
            bbox=bbox,
            bbox_crs=bbox_crs,
            crs=crs,
            scale_size=scale_size,
            scale_factor=scale_factor,
            resolution=resolution,
            properties=properties,
            datetime=datetime,
            extra_params=extra_params,
        )
        return self._bytes(f"{_ogc_collection_path(self.root, collection_id)}/coverage", params=params)


class OgcProcessesClient(_SyncProtocol):
    """OGC API Processes wrapper."""

    root = "/ogc/processes"

    def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    def processes(self) -> JsonObject:
        return with_rows(self._json("GET", f"{self.root}/processes"), "processes")

    def process(self, process_id: str) -> JsonObject:
        return self._json("GET", f"{self.root}/processes/{encode_path_segment(process_id)}")

    def execute(self, process_id: str, payload: Mapping[str, Any]) -> JsonObject:
        return self._json("POST", f"{self.root}/processes/{encode_path_segment(process_id)}/execution", json_body=payload)

    def execute_bytes(self, process_id: str, payload: Mapping[str, Any]) -> bytes:
        """Run a process and return its answer as the server sent it, for an output that is not JSON.

        An HTML output needs a ``Content-Disposition`` header, because a web page without one is an error.
        """
        path = f"{self.root}/processes/{encode_path_segment(process_id)}/execution"
        response = self.client._request("POST", path, json_body=payload)
        check_content(response)
        return response.content

    def jobs(self) -> JsonObject:
        return with_rows(self._json("GET", f"{self.root}/jobs"), "jobs")

    def job(self, job_id: str) -> JsonObject:
        return self._json("GET", f"{self.root}/jobs/{encode_path_segment(job_id)}")

    def job_results(self, job_id: str) -> JsonObject:
        return self._json("GET", f"{self.root}/jobs/{encode_path_segment(job_id)}/results")

    def job_result_bytes(self, job_id: str) -> bytes:
        """Return the results of a job as the server sent them, for an output that is not JSON.

        An HTML output needs a ``Content-Disposition`` header, because a web page without one is an error.
        """
        return self._bytes(f"{self.root}/jobs/{encode_path_segment(job_id)}/results")

    def dismiss_job(self, job_id: str) -> None:
        self._json("DELETE", f"{self.root}/jobs/{encode_path_segment(job_id)}")


class AsyncOgcMapsClient(_AsyncProtocol):
    """Async OGC API Maps wrapper."""

    root = "/ogc/maps"

    async def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    async def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    async def openapi(self) -> JsonObject:
        return await self._json("GET", f"{self.root}/openapi.json")

    async def map(self, *, collections: CsvValue, bbox: BboxValue, response_format: str = "png", extra_params: Params = None) -> bytes:
        return await self._bytes(f"{self.root}/map", params=_params({"f": response_format, "collections": _csv(collections), "bbox": format_bbox(bbox)}, extra_params))

    async def collection_map(self, collection_id: FeatureId, *, bbox: BboxValue, response_format: str = "png", extra_params: Params = None) -> bytes:
        path = f"{_ogc_collection_path(self.root, collection_id)}/map"
        return await self._bytes(path, params=_params({"f": response_format, "bbox": format_bbox(bbox)}, extra_params))

    async def styled_collection_map(
        self,
        collection_id: FeatureId,
        style_id: str,
        *,
        bbox: BboxValue,
        response_format: str = "png",
        extra_params: Params = None,
    ) -> bytes:
        path = f"{_ogc_collection_path(self.root, collection_id)}/styles/{encode_path_segment(style_id)}/map"
        return await self._bytes(path, params=_params({"f": response_format, "bbox": format_bbox(bbox)}, extra_params))

    async def collection_tilesets(self, collection_id: FeatureId) -> JsonObject:
        return await self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/map/tiles")

    async def collection_tileset(self, collection_id: FeatureId, tile_matrix_set_id: str) -> JsonObject:
        path = f"{_ogc_collection_path(self.root, collection_id)}/map/tiles/{encode_path_segment(tile_matrix_set_id)}"
        return await self._json("GET", path)


class AsyncOgcTilesClient(_AsyncProtocol):
    """Async OGC API Tiles wrapper."""

    root = "/ogc/tiles"

    async def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    async def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    async def collections(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return with_rows(await self._json("GET", f"{self.root}/collections", params=_params({"f": response_format}, extra_params)), "collections")

    async def collection(self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", _ogc_collection_path(self.root, collection_id), params=_params({"f": response_format}, extra_params))

    async def tile_matrix_sets(self) -> JsonObject:
        return with_rows(await self._json("GET", f"{self.root}/tileMatrixSets"), "tileMatrixSets")

    async def tile_matrix_set(self, tile_matrix_set_id: str) -> JsonObject:
        return await self._json("GET", f"{self.root}/tileMatrixSets/{encode_path_segment(tile_matrix_set_id)}")

    async def dataset_tilesets(self) -> JsonObject:
        return await self._json("GET", f"{self.root}/tiles")

    async def collection_tilesets(self, collection_id: FeatureId) -> JsonObject:
        return await self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/tiles")

    async def tile(
        self,
        tile_matrix_set_id: str,
        tile_matrix: str,
        row: int,
        col: int,
        *,
        collection_id: FeatureId | None = None,
        response_format: str | None = None,
        extra_params: Params = None,
    ) -> bytes:
        """Fetch a tile in the default encoding or a requested format.

        See :meth:`OgcTilesClient.tile` for parameter semantics.
        """
        prefix = f"{self.root}/tiles" if collection_id is None else f"{_ogc_collection_path(self.root, collection_id)}/tiles"
        path = f"{prefix}/{encode_path_segment(tile_matrix_set_id)}/{encode_path_segment(tile_matrix)}/{row}/{col}"
        if response_format is None and extra_params is None:
            return await self._bytes(path)
        defaults = {"f": response_format} if response_format is not None else None
        return await self._bytes(path, params=_params(defaults, extra_params))


class AsyncOgcCoveragesClient(_AsyncProtocol):
    """Async OGC API Coverages wrapper."""

    root = "/ogc/coverages"

    async def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    async def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    async def collections(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return with_rows(await self._json("GET", f"{self.root}/collections", params=_params({"f": response_format}, extra_params)), "collections")

    async def collection(self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", _ogc_collection_path(self.root, collection_id), params=_params({"f": response_format}, extra_params))

    async def schema(self, collection_id: FeatureId, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/schema", params=_params({"f": response_format}, extra_params))

    async def domain_set(self, collection_id: FeatureId, *, extra_params: Params = None) -> CoverageDomainSet:
        return normalize_coverage_domain_set(await self.collection(collection_id, extra_params=extra_params))

    async def range_type(self, collection_id: FeatureId, *, extra_params: Params = None) -> CoverageRangeType:
        return normalize_coverage_range_type(collection_id, await self.schema(collection_id, extra_params=extra_params))

    async def get_coverage(self, collection_id: FeatureId, request: CoverageRequest) -> CoverageResult:
        params, accept, max_bytes = build_ogc_coverage_query(request)
        path = f"{_ogc_collection_path(self.root, collection_id)}/coverage"
        return await fetch_coverage_async(self.client, path, CoverageFetchSpec(params, accept, max_bytes))

    async def coverage(
        self,
        collection_id: FeatureId,
        *,
        bbox: BboxValue | None = None,
        bbox_crs: str | None = None,
        crs: str | None = None,
        scale_size: str | None = None,
        scale_factor: float | None = None,
        resolution: str | None = None,
        properties: CsvValue | None = None,
        datetime: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> bytes:
        """Read a coverage, optionally windowed to a subset of the source raster.

        With no subset arguments this returns the whole coverage (as before).
        Pass ``bbox`` (in ``bbox_crs``) to clip a spatial window, and one of
        ``scale_size`` (e.g. ``"x(512),y(512)"``), ``scale_factor``, or
        ``resolution`` to read at a reduced/target resolution rather than
        downloading the full-resolution blob — the raster-GP equivalent of
        reading a clipped, possibly resampled extent. ``properties`` selects a
        band subset; ``datetime`` selects a temporal slice; ``crs`` sets the
        output CRS.
        """
        params = _coverage_window_params(
            response_format=response_format,
            bbox=bbox,
            bbox_crs=bbox_crs,
            crs=crs,
            scale_size=scale_size,
            scale_factor=scale_factor,
            resolution=resolution,
            properties=properties,
            datetime=datetime,
            extra_params=extra_params,
        )
        return await self._bytes(f"{_ogc_collection_path(self.root, collection_id)}/coverage", params=params)


class AsyncOgcProcessesClient(_AsyncProtocol):
    """Async OGC API Processes wrapper."""

    root = "/ogc/processes"

    async def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    async def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    async def processes(self) -> JsonObject:
        return with_rows(await self._json("GET", f"{self.root}/processes"), "processes")

    async def process(self, process_id: str) -> JsonObject:
        return await self._json("GET", f"{self.root}/processes/{encode_path_segment(process_id)}")

    async def execute(self, process_id: str, payload: Mapping[str, Any]) -> JsonObject:
        return await self._json("POST", f"{self.root}/processes/{encode_path_segment(process_id)}/execution", json_body=payload)

    async def execute_bytes(self, process_id: str, payload: Mapping[str, Any]) -> bytes:
        """Run a process and return its answer as the server sent it, for an output that is not JSON.

        An HTML output needs a ``Content-Disposition`` header, because a web page without one is an error.
        """
        path = f"{self.root}/processes/{encode_path_segment(process_id)}/execution"
        response = await self.client._request("POST", path, json_body=payload)
        check_content(response)
        return response.content

    async def jobs(self) -> JsonObject:
        return with_rows(await self._json("GET", f"{self.root}/jobs"), "jobs")

    async def job(self, job_id: str) -> JsonObject:
        return await self._json("GET", f"{self.root}/jobs/{encode_path_segment(job_id)}")

    async def job_results(self, job_id: str) -> JsonObject:
        return await self._json("GET", f"{self.root}/jobs/{encode_path_segment(job_id)}/results")

    async def job_result_bytes(self, job_id: str) -> bytes:
        """Return the results of a job as the server sent them, for an output that is not JSON.

        An HTML output needs a ``Content-Disposition`` header, because a web page without one is an error.
        """
        return await self._bytes(f"{self.root}/jobs/{encode_path_segment(job_id)}/results")

    async def dismiss_job(self, job_id: str) -> None:
        await self._json("DELETE", f"{self.root}/jobs/{encode_path_segment(job_id)}")


_RECORDS_ROOT = "/ogc/records"
_RECORD_PAGES = PageLayout(_records_from_page, lambda record: record.get("id"))


def _record_pages(collection_id: FeatureId, params: Params, window: PageWindow) -> JsonPageSource:
    first = JsonPageRequest("GET", f"{_ogc_collection_path(_RECORDS_ROOT, collection_id)}/items", params)
    return JsonPageSource(_RECORD_PAGES, first, window)


class OgcRecordsClient(_SyncProtocol):
    """OGC API Records wrapper."""

    root = _RECORDS_ROOT

    def collection(self, collection_id: FeatureId) -> "OgcRecordsCollectionClient":
        return OgcRecordsCollectionClient(self.client, collection_id)

    def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    def openapi(self) -> JsonObject:
        return self._json("GET", f"{self.root}/openapi.json")

    def collections(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return with_rows(self._json("GET", f"{self.root}/collections", params=_params({"f": response_format}, extra_params)), "collections")

    def get_collection(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        return self._json(
            "GET",
            _ogc_collection_path(self.root, collection_id),
            params=_params({"f": response_format}, extra_params),
        )

    def queryables(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        return self._json(
            "GET",
            f"{_ogc_collection_path(self.root, collection_id)}/queryables",
            params=_params({"f": response_format}, extra_params),
        )

    def records(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> JsonObject:
        payload = self._json(
            "GET",
            f"{_ogc_collection_path(self.root, collection_id)}/items",
            params=_ogc_records_params(
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                q=q,
                ids=ids,
                properties=properties,
                sortby=sortby,
                type=type,
            ),
        )
        return _with_records(payload)

    def items(self, collection_id: FeatureId, **kwargs: Any) -> JsonObject:
        return self.records(collection_id, **kwargs)

    def record(
        self,
        collection_id: FeatureId,
        record_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        path = f"{_ogc_collection_path(self.root, collection_id)}/items/{encode_path_segment(str(record_id))}"
        return self._json("GET", path, params=_params({"f": response_format}, extra_params))

    def item(self, collection_id: FeatureId, record_id: FeatureId, **kwargs: Any) -> JsonObject:
        return self.record(collection_id, record_id, **kwargs)

    def search(self, collection_id: FeatureId, *, params: Params = None) -> JsonObject:
        """Search one catalog collection with OGC Records query parameters (``q``, ``bbox``, ``datetime``)."""
        return _with_records(self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/items", params=params))

    def record_pages(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> Iterator[JsonObject]:
        yield from self.collection(collection_id).record_pages(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            q=q,
            ids=ids,
            properties=properties,
            sortby=sortby,
            type=type,
        )

    def records_all(self, collection_id: FeatureId, **kwargs: Any) -> list[JsonObject]:
        return list(self.iter_records(collection_id, **kwargs))

    def iter_records(self, collection_id: FeatureId, **kwargs: Any) -> Iterator[JsonObject]:
        yield from self.collection(collection_id).iter_records(**kwargs)


class OgcRecordsCollectionClient:
    """Collection-bound synchronous OGC API Records wrapper."""

    def __init__(self, client: SupportsSyncRequest, collection_id: FeatureId) -> None:
        self.client = client
        self.collection_id = collection_id

    def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return OgcRecordsClient(self.client).get_collection(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    def queryables(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return OgcRecordsClient(self.client).queryables(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    def records(
        self,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> JsonObject:
        return OgcRecordsClient(self.client).records(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            q=q,
            ids=ids,
            properties=properties,
            sortby=sortby,
            type=type,
        )

    def items(self, **kwargs: Any) -> JsonObject:
        return self.records(**kwargs)

    def record(
        self,
        record_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        return OgcRecordsClient(self.client).record(
            self.collection_id,
            record_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    def item(self, record_id: FeatureId, **kwargs: Any) -> JsonObject:
        return self.record(record_id, **kwargs)

    def search(self, *, params: Params = None) -> JsonObject:
        return OgcRecordsClient(self.client).search(self.collection_id, params=params)

    def record_pages(
        self,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> Iterator[JsonObject]:
        params = _ogc_records_params(
            response_format=response_format,
            extra_params=extra_params,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            q=q,
            ids=ids,
            properties=properties,
            sortby=sortby,
            type=type,
        )
        source = _record_pages(self.collection_id, params, query_page_window(params, (page_size, limit, offset)))
        yield from walk_json_pages(self.client, source)

    def records_all(self, **kwargs: Any) -> list[JsonObject]:
        return list(self.iter_records(**kwargs))

    def iter_records(self, **kwargs: Any) -> Iterator[JsonObject]:
        yield from walk_rows(self.record_pages(**kwargs), _records_from_page, kwargs.get("limit"))

    def items_all(self, **kwargs: Any) -> list[JsonObject]:
        return self.records_all(**kwargs)

    def iter_items(self, **kwargs: Any) -> Iterator[JsonObject]:
        yield from self.iter_records(**kwargs)


class AsyncOgcRecordsClient(_AsyncProtocol):
    """Async OGC API Records wrapper."""

    root = _RECORDS_ROOT

    def collection(self, collection_id: FeatureId) -> "AsyncOgcRecordsCollectionClient":
        return AsyncOgcRecordsCollectionClient(self.client, collection_id)

    async def landing(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.root, params=_params({"f": response_format}, extra_params))

    async def conformance(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.root}/conformance", params=_params({"f": response_format}, extra_params))

    async def openapi(self) -> JsonObject:
        return await self._json("GET", f"{self.root}/openapi.json")

    async def collections(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return with_rows(await self._json("GET", f"{self.root}/collections", params=_params({"f": response_format}, extra_params)), "collections")

    async def get_collection(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        return await self._json(
            "GET",
            _ogc_collection_path(self.root, collection_id),
            params=_params({"f": response_format}, extra_params),
        )

    async def queryables(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        return await self._json(
            "GET",
            f"{_ogc_collection_path(self.root, collection_id)}/queryables",
            params=_params({"f": response_format}, extra_params),
        )

    async def records(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> JsonObject:
        payload = await self._json(
            "GET",
            f"{_ogc_collection_path(self.root, collection_id)}/items",
            params=_ogc_records_params(
                response_format=response_format,
                extra_params=extra_params,
                limit=limit,
                offset=offset,
                bbox=bbox,
                datetime=datetime,
                filter=filter,
                q=q,
                ids=ids,
                properties=properties,
                sortby=sortby,
                type=type,
            ),
        )
        return _with_records(payload)

    async def items(self, collection_id: FeatureId, **kwargs: Any) -> JsonObject:
        return await self.records(collection_id, **kwargs)

    async def record(
        self,
        collection_id: FeatureId,
        record_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        path = f"{_ogc_collection_path(self.root, collection_id)}/items/{encode_path_segment(str(record_id))}"
        return await self._json("GET", path, params=_params({"f": response_format}, extra_params))

    async def item(self, collection_id: FeatureId, record_id: FeatureId, **kwargs: Any) -> JsonObject:
        return await self.record(collection_id, record_id, **kwargs)

    async def search(self, collection_id: FeatureId, *, params: Params = None) -> JsonObject:
        """Search one catalog collection with OGC Records query parameters (``q``, ``bbox``, ``datetime``)."""
        return _with_records(await self._json("GET", f"{_ogc_collection_path(self.root, collection_id)}/items", params=params))

    async def record_pages(
        self,
        collection_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> AsyncIterator[JsonObject]:
        async for page in self.collection(collection_id).record_pages(
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            page_size=page_size,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            q=q,
            ids=ids,
            properties=properties,
            sortby=sortby,
            type=type,
        ):
            yield page

    async def records_all(self, collection_id: FeatureId, **kwargs: Any) -> list[JsonObject]:
        return [record async for record in self.iter_records(collection_id, **kwargs)]

    async def iter_records(self, collection_id: FeatureId, **kwargs: Any) -> AsyncIterator[JsonObject]:
        async for record in self.collection(collection_id).iter_records(**kwargs):
            yield record


class AsyncOgcRecordsCollectionClient:
    """Collection-bound asynchronous OGC API Records wrapper."""

    def __init__(self, client: SupportsAsyncRequest, collection_id: FeatureId) -> None:
        self.client = client
        self.collection_id = collection_id

    async def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await AsyncOgcRecordsClient(self.client).get_collection(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    async def queryables(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await AsyncOgcRecordsClient(self.client).queryables(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    async def records(
        self,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> JsonObject:
        return await AsyncOgcRecordsClient(self.client).records(
            self.collection_id,
            response_format=response_format,
            extra_params=extra_params,
            limit=limit,
            offset=offset,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            q=q,
            ids=ids,
            properties=properties,
            sortby=sortby,
            type=type,
        )

    async def items(self, **kwargs: Any) -> JsonObject:
        return await self.records(**kwargs)

    async def record(
        self,
        record_id: FeatureId,
        *,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        return await AsyncOgcRecordsClient(self.client).record(
            self.collection_id,
            record_id,
            response_format=response_format,
            extra_params=extra_params,
        )

    async def item(self, record_id: FeatureId, **kwargs: Any) -> JsonObject:
        return await self.record(record_id, **kwargs)

    async def search(self, *, params: Params = None) -> JsonObject:
        return await AsyncOgcRecordsClient(self.client).search(self.collection_id, params=params)

    async def record_pages(
        self,
        *,
        response_format: str = "json",
        extra_params: Params = None,
        limit: int | None = None,
        offset: int | None = None,
        page_size: int | None = None,
        bbox: BboxValue | None = None,
        datetime: str | None = None,
        filter: str | None = None,
        q: str | None = None,
        ids: CsvValue | None = None,
        properties: CsvValue | None = None,
        sortby: str | None = None,
        type: str | None = None,
    ) -> AsyncIterator[JsonObject]:
        params = _ogc_records_params(
            response_format=response_format,
            extra_params=extra_params,
            bbox=bbox,
            datetime=datetime,
            filter=filter,
            q=q,
            ids=ids,
            properties=properties,
            sortby=sortby,
            type=type,
        )
        source = _record_pages(self.collection_id, params, query_page_window(params, (page_size, limit, offset)))
        async for page in walk_json_pages_async(self.client, source):
            yield page

    async def records_all(self, **kwargs: Any) -> list[JsonObject]:
        return [record async for record in self.iter_records(**kwargs)]

    async def iter_records(self, **kwargs: Any) -> AsyncIterator[JsonObject]:
        async for record in walk_rows_async(self.record_pages(**kwargs), _records_from_page, kwargs.get("limit")):
            yield record

    async def items_all(self, **kwargs: Any) -> list[JsonObject]:
        return await self.records_all(**kwargs)

    async def iter_items(self, **kwargs: Any) -> AsyncIterator[JsonObject]:
        async for record in self.iter_records(**kwargs):
            yield record


__all__ = [
    "AsyncOgcCoveragesClient",
    "AsyncOgcMapsClient",
    "AsyncOgcProcessesClient",
    "AsyncOgcRecordsClient",
    "AsyncOgcRecordsCollectionClient",
    "AsyncOgcTilesClient",
    "OgcCoveragesClient",
    "OgcMapsClient",
    "OgcProcessesClient",
    "OgcRecordsClient",
    "OgcRecordsCollectionClient",
    "OgcTilesClient",
]
