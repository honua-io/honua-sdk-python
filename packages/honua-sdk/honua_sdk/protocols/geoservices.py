"""GeoServices REST FeatureServer/MapServer/ImageServer/GeometryServer protocol clients."""

# ruff: noqa: E501, PLR0913

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from typing import Any

import httpx

from honua_sdk._client_protocol import (
    SupportsAsyncFeatureService,
    SupportsAsyncMapService,
    SupportsAsyncRequest,
    SupportsSyncFeatureService,
    SupportsSyncMapService,
    SupportsSyncRequest,
)
from honua_sdk._http import _encode_path_segment
from honua_sdk.models import Feature, FeatureSet, LayerSchema, ServiceAddress

from . import _geoservices_feature as _feature
from . import _geoservices_geometry as _geometry
from . import _geoservices_image as _image
from . import _geoservices_map as _map
from ._base import (
    BboxValue,
    CsvValue,
    JsonObject,
    Params,
    _AsyncProtocol,
    _csv,
    _params,
    _query_value,
    _service_path,
    _SyncProtocol,
)
from ._geoservices_common import (
    AddAttachmentResult,
    AttachmentContent,
    AttachmentFile,
    AttachmentInfo,
    AttachmentOperationResult,
    AttachmentQueryResult,
    DeleteAttachmentResult,
    UpdateAttachmentResult,
    _attachment_ids_csv,
    _attachment_multipart_file,
    _opt_str,
    _resolve_object_ids,
)
from ._h3 import H3AggregationResult, H3QueryOptions
from ._typed_responses import FeatureServerMetadata

_KEEP_PRIVATE_EXPORTS = (_opt_str, _resolve_object_ids)

__all__ = [
    "AddAttachmentResult",
    "AsyncGeoServicesFeatureServerClient",
    "AsyncGeoServicesGeometryServerClient",
    "AsyncGeoServicesImageServerClient",
    "AsyncGeoServicesMapServerClient",
    "AttachmentContent",
    "AttachmentFile",
    "AttachmentInfo",
    "AttachmentOperationResult",
    "AttachmentQueryResult",
    "DeleteAttachmentResult",
    "GeoServicesFeatureServerClient",
    "GeoServicesGeometryServerClient",
    "GeoServicesImageServerClient",
    "GeoServicesMapServerClient",
    "UpdateAttachmentResult",
]


class GeoServicesFeatureServerClient(_SyncProtocol):
    """Synchronous GeoServices FeatureServer wrapper.

    Reach this via :meth:`HonuaClient.feature_server`.
    """

    client: SupportsSyncFeatureService

    def __init__(self, client: SupportsSyncFeatureService, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id

    @property
    def path(self) -> str:
        return _service_path(self.service_id, "FeatureServer", str(self.client._base_url))

    def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    def get_metadata(self, *, extra_params: Params = None) -> FeatureServerMetadata:
        """Return typed :class:`FeatureServerMetadata` for this FeatureServer."""
        return FeatureServerMetadata.from_dict(self.metadata(extra_params=extra_params))

    def layer_metadata(self, layer_id: int, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.path}/{layer_id}", params=_params({"f": response_format}, extra_params))

    def schema(self, layer_id: int, *, extra_params: Params = None) -> LayerSchema:
        """Return a typed :class:`LayerSchema` for a layer."""
        return LayerSchema.from_metadata(self.layer_metadata(layer_id, extra_params=extra_params))

    def query(
        self,
        layer_id: int,
        *,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return self.client.query_features(
            self.service_id,
            layer_id,
            where=where,
            out_fields=_csv(out_fields),
            return_geometry=return_geometry,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def query_pages(
        self,
        layer_id: int,
        *,
        page_size: int = 1000,
        limit: int | None = None,
        max_pages: int | None = 100,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[FeatureSet]:
        spec = _feature.PageSpec(page_size=page_size, limit=limit, max_pages=max_pages, extra_params=extra_params)
        return _feature.iter_feature_pages_sync(
            lambda page_extra: self.query(
                layer_id,
                where=where,
                out_fields=out_fields,
                return_geometry=return_geometry,
                extra_params=page_extra,
                timeout=timeout,
                extra_headers=extra_headers,
            ),
            spec,
        )

    def query_all(
        self,
        layer_id: int,
        *,
        page_size: int = 1000,
        limit: int | None = None,
        max_pages: int | None = 100,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[Feature]:
        pages = self.query_pages(
            layer_id,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            where=where,
            out_fields=out_fields,
            return_geometry=return_geometry,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _feature.collect_all_features_sync(pages, limit)

    def query_items(
        self,
        layer_id: int,
        *,
        page_size: int = 1000,
        limit: int | None = None,
        max_pages: int | None = 100,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Iterator[Feature]:
        pages = self.query_pages(
            layer_id,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            where=where,
            out_fields=out_fields,
            return_geometry=return_geometry,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _feature.iter_feature_items_sync(pages, limit)

    def apply_edits(
        self,
        layer_id: int,
        *,
        adds: Sequence[Mapping[str, Any]] | None = None,
        updates: Sequence[Mapping[str, Any]] | None = None,
        deletes: Sequence[int] | str | None = None,
        rollback_on_failure: bool = True,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return self.client.apply_edits(
            self.service_id,
            layer_id,
            adds=adds,
            updates=updates,
            deletes=deletes,
            rollback_on_failure=rollback_on_failure,
            idempotency_key=idempotency_key,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def query_related_records(
        self,
        layer_id: int,
        *,
        object_ids: CsvValue,
        relationship_id: int,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        params = _feature.related_records_params(
            object_ids,
            relationship_id,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/{layer_id}/queryRelatedRecords", params=params)

    def query_h3(
        self,
        layer_id: int,
        resolution: int,
        options: H3QueryOptions | None = None,
    ) -> "H3AggregationResult":
        """Aggregate features in *layer_id* into H3 hexagonal cells via ``queryH3``."""
        validated, method, path, params = _feature.prepare_h3_request((self.path, layer_id), resolution, options)
        payload = self._json("POST", path, data=params) if method == "POST" else self._json("GET", path, params=params)
        return _feature.parse_h3_response(payload, resolution=validated)

    def query_attachments(
        self,
        layer_id: int,
        object_id: int | None = None,
        *,
        object_ids: CsvValue | None = None,
        return_url: bool = False,
        attachment_types: CsvValue | None = None,
        keywords: CsvValue | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> AttachmentQueryResult:
        """Query attachment metadata for one or more features."""
        params = _feature.query_attachments_params(
            object_id,
            object_ids=object_ids,
            return_url=return_url,
            attachment_types=attachment_types,
            keywords=keywords,
            response_format=response_format,
            extra_params=extra_params,
        )
        return AttachmentQueryResult.from_dict(self._json("GET", f"{self.path}/{layer_id}/queryAttachments", params=params))

    def list_attachments(self, layer_id: int, object_id: int, *, extra_params: Params = None) -> tuple[AttachmentInfo, ...]:
        """List a single feature's attachments via the canonical infos resource."""
        payload = self._json("GET", f"{self.path}/{layer_id}/{object_id}/attachments", params=_params({"f": "json"}, extra_params))
        return _feature.parse_attachment_infos(payload, object_id=object_id)

    def add_attachment(
        self,
        layer_id: int,
        object_id: int,
        file: AttachmentFile,
        *,
        content_type: str | None = None,
        keywords: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AddAttachmentResult:
        """Upload a file attachment to a feature."""
        files = {"attachment": _attachment_multipart_file(file, content_type=content_type)}
        payload = self._json(
            "POST",
            f"{self.path}/{layer_id}/{object_id}/addAttachment",
            files=files,
            data=_feature.attachment_form_data(keywords=keywords),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return AddAttachmentResult.from_dict(payload)

    def update_attachment(
        self,
        layer_id: int,
        object_id: int,
        attachment_id: int,
        *,
        file: AttachmentFile | None = None,
        content_type: str | None = None,
        keywords: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> UpdateAttachmentResult:
        """Replace an attachment's bytes and/or update its keywords."""
        files = {"attachment": _attachment_multipart_file(file, content_type=content_type)} if file is not None else None
        payload = self._json(
            "POST",
            f"{self.path}/{layer_id}/{object_id}/updateAttachment",
            files=files,
            data=_feature.attachment_form_data(keywords=keywords, attachment_id=attachment_id),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return UpdateAttachmentResult.from_dict(payload)

    def delete_attachment(
        self,
        layer_id: int,
        object_id: int,
        attachment_ids: int | CsvValue,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[DeleteAttachmentResult, ...]:
        """Delete one or more attachments from a feature."""
        payload = self._json(
            "POST",
            f"{self.path}/{layer_id}/{object_id}/deleteAttachments",
            data={"f": "json", "attachmentIds": _attachment_ids_csv(attachment_ids)},
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return DeleteAttachmentResult.from_list(payload)

    def download_attachment(
        self,
        layer_id: int,
        object_id: int,
        attachment_id: int,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AttachmentContent:
        """Download an attachment's binary content."""
        response = self._binary_response(
            f"{self.path}/{layer_id}/{object_id}/attachments/{attachment_id}",
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return AttachmentContent.from_binary_response(response)


class GeoServicesMapServerClient(_SyncProtocol):
    """Synchronous GeoServices MapServer wrapper."""

    client: SupportsSyncMapService

    def __init__(self, client: SupportsSyncMapService, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id

    @property
    def path(self) -> str:
        return _service_path(self.service_id, "MapServer", str(self.client._base_url))

    def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    def layer_metadata(self, layer_id: int, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.path}/{layer_id}", params=_params({"f": response_format}, extra_params))

    def export(
        self,
        bbox: BboxValue,
        *,
        size: tuple[int, int] = (400, 400),
        image_format: str = "png",
        transparent: bool = True,
        dpi: int = 96,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> bytes:
        return self.client.export_map(
            self.service_id,
            bbox,
            size=size,
            image_format=image_format,
            transparent=transparent,
            dpi=dpi,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def identify(
        self,
        *,
        geometry: Mapping[str, Any] | str,
        map_extent: BboxValue,
        image_display: str,
        tolerance: int = 3,
        layers: str | None = None,
        return_geometry: bool = True,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        params = _map.map_identify_params(
            geometry,
            map_extent=map_extent,
            image_display=image_display,
            tolerance=tolerance,
            layers=layers,
            return_geometry=return_geometry,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/identify", params=params)

    def tile(self, level: int, row: int, col: int) -> bytes:
        return self._bytes(f"{self.path}/tile/{level}/{row}/{col}")


class GeoServicesImageServerClient(_SyncProtocol):
    """GeoServices ImageServer wrapper."""

    def __init__(self, client: SupportsSyncRequest, service_id: str | ServiceAddress | None = None) -> None:
        super().__init__(client)
        self.service_id = service_id

    @property
    def path(self) -> str:
        if self.service_id is None:
            return "/rest/services/ImageServer"
        return _service_path(self.service_id, "ImageServer", str(self.client._base_url))

    def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    def export_image(
        self,
        bbox: BboxValue,
        *,
        size: tuple[int, int] | None = None,
        image_format: str = "png",
        bbox_sr: int | str | None = None,
        image_sr: int | str | None = None,
        pixel_type: str | None = None,
        no_data: str | int | float | None = None,
        interpolation: str | None = None,
        band_ids: CsvValue | None = None,
        response_format: str = "image",
        extra_params: Params = None,
    ) -> bytes:
        """Export a windowed raster image from the ImageServer."""
        params = _image.export_image_params(
            bbox,
            size=size,
            image_format=image_format,
            bbox_sr=bbox_sr,
            image_sr=image_sr,
            pixel_type=pixel_type,
            no_data=no_data,
            interpolation=interpolation,
            band_ids=band_ids,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._bytes(f"{self.path}/exportImage", params=params)

    def identify(self, geometry: Mapping[str, Any] | str, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.path}/identify", params=_params({"f": response_format, "geometry": _query_value(geometry)}, extra_params))

    def query(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.path}/query", params=_params({"f": response_format}, extra_params))

    def tile(self, level: int, row: int, col: int) -> bytes:
        return self._bytes(f"{self.path}/tile/{level}/{row}/{col}")

    def legend(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", f"{self.path}/legend", params=_params({"f": response_format}, extra_params))

    def compute_histograms(
        self,
        geometry: Mapping[str, Any] | str,
        *,
        geometry_type: str = "esriGeometryEnvelope",
        mosaic_rule: Mapping[str, Any] | str | None = None,
        rendering_rule: Mapping[str, Any] | str | None = None,
        raster_ids: CsvValue | None = None,
        band_ids: CsvValue | None = None,
        histogram_parameters: Mapping[str, Any] | str | None = None,
        time: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Compute per-band histograms over ``geometry`` (GeoServices ``computeHistograms``)."""
        params = _image.histogram_params(
            geometry,
            geometry_type=geometry_type,
            mosaic_rule=mosaic_rule,
            rendering_rule=rendering_rule,
            raster_ids=raster_ids,
            band_ids=band_ids,
            histogram_parameters=histogram_parameters,
            time=time,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/computeHistograms", params=params)

    def compute_statistics_histograms(
        self,
        geometry: Mapping[str, Any] | str,
        *,
        geometry_type: str = "esriGeometryEnvelope",
        mosaic_rule: Mapping[str, Any] | str | None = None,
        rendering_rule: Mapping[str, Any] | str | None = None,
        raster_ids: CsvValue | None = None,
        band_ids: CsvValue | None = None,
        histogram_parameters: Mapping[str, Any] | str | None = None,
        time: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Compute per-band statistics and histograms over ``geometry``."""
        params = _image.histogram_params(
            geometry,
            geometry_type=geometry_type,
            mosaic_rule=mosaic_rule,
            rendering_rule=rendering_rule,
            raster_ids=raster_ids,
            band_ids=band_ids,
            histogram_parameters=histogram_parameters,
            time=time,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/computeStatisticsHistograms", params=params)

    def get_samples(
        self,
        geometry: Mapping[str, Any] | str,
        *,
        sample_count: int | None = None,
        mosaic_rule: Mapping[str, Any] | str | None = None,
        sr: int | str | None = None,
        time: str | None = None,
        multidimensional_definition: Sequence[Mapping[str, Any]] | Mapping[str, Any] | str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Sample raster pixel values at ``geometry`` (GeoServices ``getSamples``)."""
        params = _image.get_samples_params(
            geometry,
            sample_count=sample_count,
            mosaic_rule=mosaic_rule,
            sr=sr,
            time=time,
            multidimensional_definition=multidimensional_definition,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/getSamples", params=params)

    def multidimensional_info(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        """Return dimension/variable metadata for a multidimensional raster."""
        return self._json("GET", f"{self.path}/multidimensionalInfo", params=_params({"f": response_format}, extra_params))

    def measure(
        self,
        from_geometry: Mapping[str, Any] | str,
        measure_operation: str,
        *,
        geometry_type: str = "esriGeometryPoint",
        to_geometry: Mapping[str, Any] | str | None = None,
        linear_unit: str | None = None,
        angular_unit: str | None = None,
        area_unit: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Measure distance, angle, area, or a point on the raster (GeoServices ``measure``)."""
        params = _image.measure_params(
            from_geometry,
            measure_operation,
            geometry_type=geometry_type,
            to_geometry=to_geometry,
            linear_unit=linear_unit,
            angular_unit=angular_unit,
            area_unit=area_unit,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/measure", params=params)

    def find(
        self,
        to_geometry: Mapping[str, Any] | str,
        *,
        from_geometry: Mapping[str, Any] | str | None = None,
        in_sr: int | str | None = None,
        where: str | None = None,
        object_ids: CsvValue | None = None,
        max_count: int | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Find raster catalog images whose footprint contains ``to_geometry``."""
        params = _image.find_params(
            to_geometry,
            from_geometry=from_geometry,
            in_sr=in_sr,
            where=where,
            object_ids=object_ids,
            max_count=max_count,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/find", params=params)

    def project(
        self,
        geometries: Any,
        *,
        in_sr: int | str,
        out_sr: int | str,
        datum_transformation: int | str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Reproject a list of geometries against this ImageServer."""
        params = _image.image_project_params(
            geometries,
            in_sr=in_sr,
            out_sr=out_sr,
            datum_transformation=datum_transformation,
            response_format=response_format,
            extra_params=extra_params,
        )
        return self._json("GET", f"{self.path}/project", params=params)


class GeoServicesGeometryServerClient(_SyncProtocol):
    """GeoServices GeometryServer wrapper."""

    def __init__(self, client: SupportsSyncRequest) -> None:
        super().__init__(client)
        self.path = "/rest/services/Utilities/Geometry/GeometryServer"

    def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    def operation(
        self,
        name: str,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        method: str = "GET",
        response_format: str = "json",
    ) -> JsonObject:
        request_params = _params({"f": response_format}, params)
        return self._json(method, f"{self.path}/{_encode_path_segment(name)}", params=request_params, json_body=json_body)

    def project(
        self,
        geometries: Any,
        *,
        in_sr: int | str,
        out_sr: int | str,
        extra_params: Params = None,
    ) -> JsonObject:
        return self.operation(
            "project",
            params=_geometry.geometry_project_params(geometries, in_sr=in_sr, out_sr=out_sr, extra_params=extra_params),
        )

    def buffer(
        self,
        geometries: Any,
        *,
        in_sr: int | str,
        distances: CsvValue,
        unit: str | None = None,
        extra_params: Params = None,
    ) -> JsonObject:
        return self.operation(
            "buffer",
            params=_geometry.geometry_buffer_params(
                geometries, in_sr=in_sr, distances=distances, unit=unit, extra_params=extra_params
            ),
        )

    def simplify(
        self,
        geometries: Any,
        *,
        sr: int | str | None = None,
        extra_params: Params = None,
    ) -> JsonObject:
        return self.operation(
            "simplify",
            params=_geometry.geometry_simplify_params(geometries, sr=sr, extra_params=extra_params),
        )


class AsyncGeoServicesFeatureServerClient(_AsyncProtocol):
    """Async GeoServices FeatureServer wrapper."""

    client: SupportsAsyncFeatureService

    def __init__(self, client: SupportsAsyncFeatureService, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id

    @property
    def path(self) -> str:
        return _service_path(self.service_id, "FeatureServer", str(self.client._base_url))

    async def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    async def get_metadata(self, *, extra_params: Params = None) -> FeatureServerMetadata:
        """Return typed :class:`FeatureServerMetadata` for this FeatureServer."""
        return FeatureServerMetadata.from_dict(await self.metadata(extra_params=extra_params))

    async def layer_metadata(self, layer_id: int, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.path}/{layer_id}", params=_params({"f": response_format}, extra_params))

    async def schema(self, layer_id: int, *, extra_params: Params = None) -> LayerSchema:
        """Return a typed :class:`LayerSchema` for a layer."""
        return LayerSchema.from_metadata(await self.layer_metadata(layer_id, extra_params=extra_params))

    async def query(
        self,
        layer_id: int,
        *,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return await self.client.query_features(
            self.service_id,
            layer_id,
            where=where,
            out_fields=_csv(out_fields),
            return_geometry=return_geometry,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def query_pages(
        self,
        layer_id: int,
        *,
        page_size: int = 1000,
        limit: int | None = None,
        max_pages: int | None = 100,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[FeatureSet]:
        spec = _feature.PageSpec(page_size=page_size, limit=limit, max_pages=max_pages, extra_params=extra_params)
        async for page in _feature.iter_feature_pages_async(
            lambda page_extra: self.query(
                layer_id,
                where=where,
                out_fields=out_fields,
                return_geometry=return_geometry,
                extra_params=page_extra,
                timeout=timeout,
                extra_headers=extra_headers,
            ),
            spec,
        ):
            yield page

    async def query_all(
        self,
        layer_id: int,
        *,
        page_size: int = 1000,
        limit: int | None = None,
        max_pages: int | None = 100,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[Feature]:
        pages = self.query_pages(
            layer_id,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            where=where,
            out_fields=out_fields,
            return_geometry=return_geometry,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return await _feature.collect_all_features_async(pages, limit)

    async def query_items(
        self,
        layer_id: int,
        *,
        page_size: int = 1000,
        limit: int | None = None,
        max_pages: int | None = 100,
        where: str = "1=1",
        out_fields: CsvValue = "*",
        return_geometry: bool = True,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AsyncIterator[Feature]:
        pages = self.query_pages(
            layer_id,
            page_size=page_size,
            limit=limit,
            max_pages=max_pages,
            where=where,
            out_fields=out_fields,
            return_geometry=return_geometry,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        async for item in _feature.iter_feature_items_async(pages, limit):
            yield item

    async def apply_edits(
        self,
        layer_id: int,
        *,
        adds: Sequence[Mapping[str, Any]] | None = None,
        updates: Sequence[Mapping[str, Any]] | None = None,
        deletes: Sequence[int] | str | None = None,
        rollback_on_failure: bool = True,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        return await self.client.apply_edits(
            self.service_id,
            layer_id,
            adds=adds,
            updates=updates,
            deletes=deletes,
            rollback_on_failure=rollback_on_failure,
            idempotency_key=idempotency_key,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def query_related_records(
        self,
        layer_id: int,
        *,
        object_ids: CsvValue,
        relationship_id: int,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        params = _feature.related_records_params(
            object_ids,
            relationship_id,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/{layer_id}/queryRelatedRecords", params=params)

    async def query_h3(
        self,
        layer_id: int,
        resolution: int,
        options: H3QueryOptions | None = None,
    ) -> "H3AggregationResult":
        """Aggregate features in *layer_id* into H3 hexagonal cells via ``queryH3``."""
        validated, method, path, params = _feature.prepare_h3_request((self.path, layer_id), resolution, options)
        payload = (
            await self._json("POST", path, data=params)
            if method == "POST"
            else await self._json("GET", path, params=params)
        )
        return _feature.parse_h3_response(payload, resolution=validated)

    async def query_attachments(
        self,
        layer_id: int,
        object_id: int | None = None,
        *,
        object_ids: CsvValue | None = None,
        return_url: bool = False,
        attachment_types: CsvValue | None = None,
        keywords: CsvValue | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> AttachmentQueryResult:
        """Query attachment metadata for one or more features."""
        params = _feature.query_attachments_params(
            object_id,
            object_ids=object_ids,
            return_url=return_url,
            attachment_types=attachment_types,
            keywords=keywords,
            response_format=response_format,
            extra_params=extra_params,
        )
        return AttachmentQueryResult.from_dict(await self._json("GET", f"{self.path}/{layer_id}/queryAttachments", params=params))

    async def list_attachments(
        self, layer_id: int, object_id: int, *, extra_params: Params = None
    ) -> tuple[AttachmentInfo, ...]:
        """List a single feature's attachments via the canonical infos resource."""
        payload = await self._json("GET", f"{self.path}/{layer_id}/{object_id}/attachments", params=_params({"f": "json"}, extra_params))
        return _feature.parse_attachment_infos(payload, object_id=object_id)

    async def add_attachment(
        self,
        layer_id: int,
        object_id: int,
        file: AttachmentFile,
        *,
        content_type: str | None = None,
        keywords: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AddAttachmentResult:
        """Upload a file attachment to a feature."""
        files = await _feature.read_attachment_multipart_async(file, content_type=content_type)
        payload = await self._json(
            "POST",
            f"{self.path}/{layer_id}/{object_id}/addAttachment",
            files=files,
            data=_feature.attachment_form_data(keywords=keywords),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return AddAttachmentResult.from_dict(payload)

    async def update_attachment(
        self,
        layer_id: int,
        object_id: int,
        attachment_id: int,
        *,
        file: AttachmentFile | None = None,
        content_type: str | None = None,
        keywords: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> UpdateAttachmentResult:
        """Replace an attachment's bytes and/or update its keywords."""
        files = await _feature.read_attachment_multipart_async(file, content_type=content_type) if file is not None else None
        payload = await self._json(
            "POST",
            f"{self.path}/{layer_id}/{object_id}/updateAttachment",
            files=files,
            data=_feature.attachment_form_data(keywords=keywords, attachment_id=attachment_id),
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return UpdateAttachmentResult.from_dict(payload)

    async def delete_attachment(
        self,
        layer_id: int,
        object_id: int,
        attachment_ids: int | CsvValue,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> tuple[DeleteAttachmentResult, ...]:
        """Delete one or more attachments from a feature."""
        payload = await self._json(
            "POST",
            f"{self.path}/{layer_id}/{object_id}/deleteAttachments",
            data={"f": "json", "attachmentIds": _attachment_ids_csv(attachment_ids)},
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return DeleteAttachmentResult.from_list(payload)

    async def download_attachment(
        self,
        layer_id: int,
        object_id: int,
        attachment_id: int,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> AttachmentContent:
        """Download an attachment's binary content."""
        response = await self._binary_response(
            f"{self.path}/{layer_id}/{object_id}/attachments/{attachment_id}",
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return AttachmentContent.from_binary_response(response)


class AsyncGeoServicesMapServerClient(_AsyncProtocol):
    """Async GeoServices MapServer wrapper."""

    client: SupportsAsyncMapService

    def __init__(self, client: SupportsAsyncMapService, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id

    @property
    def path(self) -> str:
        return _service_path(self.service_id, "MapServer", str(self.client._base_url))

    async def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    async def layer_metadata(self, layer_id: int, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.path}/{layer_id}", params=_params({"f": response_format}, extra_params))

    async def export(
        self,
        bbox: BboxValue,
        *,
        size: tuple[int, int] = (400, 400),
        image_format: str = "png",
        transparent: bool = True,
        dpi: int = 96,
        extra_params: Params = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> bytes:
        return await self.client.export_map(
            self.service_id,
            bbox,
            size=size,
            image_format=image_format,
            transparent=transparent,
            dpi=dpi,
            extra_params=extra_params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def identify(
        self,
        *,
        geometry: Mapping[str, Any] | str,
        map_extent: BboxValue,
        image_display: str,
        tolerance: int = 3,
        layers: str | None = None,
        return_geometry: bool = True,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        params = _map.map_identify_params(
            geometry,
            map_extent=map_extent,
            image_display=image_display,
            tolerance=tolerance,
            layers=layers,
            return_geometry=return_geometry,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/identify", params=params)

    async def tile(self, level: int, row: int, col: int) -> bytes:
        return await self._bytes(f"{self.path}/tile/{level}/{row}/{col}")


class AsyncGeoServicesImageServerClient(_AsyncProtocol):
    """Async GeoServices ImageServer wrapper."""

    def __init__(self, client: SupportsAsyncRequest, service_id: str | ServiceAddress | None = None) -> None:
        super().__init__(client)
        self.service_id = service_id

    @property
    def path(self) -> str:
        if self.service_id is None:
            return "/rest/services/ImageServer"
        return _service_path(self.service_id, "ImageServer", str(self.client._base_url))

    async def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    async def export_image(
        self,
        bbox: BboxValue,
        *,
        size: tuple[int, int] | None = None,
        image_format: str = "png",
        bbox_sr: int | str | None = None,
        image_sr: int | str | None = None,
        pixel_type: str | None = None,
        no_data: str | int | float | None = None,
        interpolation: str | None = None,
        band_ids: CsvValue | None = None,
        response_format: str = "image",
        extra_params: Params = None,
    ) -> bytes:
        """Export a windowed raster image from the ImageServer."""
        params = _image.export_image_params(
            bbox,
            size=size,
            image_format=image_format,
            bbox_sr=bbox_sr,
            image_sr=image_sr,
            pixel_type=pixel_type,
            no_data=no_data,
            interpolation=interpolation,
            band_ids=band_ids,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._bytes(f"{self.path}/exportImage", params=params)

    async def identify(self, geometry: Mapping[str, Any] | str, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.path}/identify", params=_params({"f": response_format, "geometry": _query_value(geometry)}, extra_params))

    async def query(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.path}/query", params=_params({"f": response_format}, extra_params))

    async def tile(self, level: int, row: int, col: int) -> bytes:
        return await self._bytes(f"{self.path}/tile/{level}/{row}/{col}")

    async def legend(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", f"{self.path}/legend", params=_params({"f": response_format}, extra_params))

    async def compute_histograms(
        self,
        geometry: Mapping[str, Any] | str,
        *,
        geometry_type: str = "esriGeometryEnvelope",
        mosaic_rule: Mapping[str, Any] | str | None = None,
        rendering_rule: Mapping[str, Any] | str | None = None,
        raster_ids: CsvValue | None = None,
        band_ids: CsvValue | None = None,
        histogram_parameters: Mapping[str, Any] | str | None = None,
        time: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Compute per-band histograms over ``geometry`` (GeoServices ``computeHistograms``)."""
        params = _image.histogram_params(
            geometry,
            geometry_type=geometry_type,
            mosaic_rule=mosaic_rule,
            rendering_rule=rendering_rule,
            raster_ids=raster_ids,
            band_ids=band_ids,
            histogram_parameters=histogram_parameters,
            time=time,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/computeHistograms", params=params)

    async def compute_statistics_histograms(
        self,
        geometry: Mapping[str, Any] | str,
        *,
        geometry_type: str = "esriGeometryEnvelope",
        mosaic_rule: Mapping[str, Any] | str | None = None,
        rendering_rule: Mapping[str, Any] | str | None = None,
        raster_ids: CsvValue | None = None,
        band_ids: CsvValue | None = None,
        histogram_parameters: Mapping[str, Any] | str | None = None,
        time: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Compute per-band statistics and histograms over ``geometry``."""
        params = _image.histogram_params(
            geometry,
            geometry_type=geometry_type,
            mosaic_rule=mosaic_rule,
            rendering_rule=rendering_rule,
            raster_ids=raster_ids,
            band_ids=band_ids,
            histogram_parameters=histogram_parameters,
            time=time,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/computeStatisticsHistograms", params=params)

    async def get_samples(
        self,
        geometry: Mapping[str, Any] | str,
        *,
        sample_count: int | None = None,
        mosaic_rule: Mapping[str, Any] | str | None = None,
        sr: int | str | None = None,
        time: str | None = None,
        multidimensional_definition: Sequence[Mapping[str, Any]] | Mapping[str, Any] | str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Sample raster pixel values at ``geometry`` (GeoServices ``getSamples``)."""
        params = _image.get_samples_params(
            geometry,
            sample_count=sample_count,
            mosaic_rule=mosaic_rule,
            sr=sr,
            time=time,
            multidimensional_definition=multidimensional_definition,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/getSamples", params=params)

    async def multidimensional_info(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        """Return dimension/variable metadata for a multidimensional raster."""
        return await self._json("GET", f"{self.path}/multidimensionalInfo", params=_params({"f": response_format}, extra_params))

    async def measure(
        self,
        from_geometry: Mapping[str, Any] | str,
        measure_operation: str,
        *,
        geometry_type: str = "esriGeometryPoint",
        to_geometry: Mapping[str, Any] | str | None = None,
        linear_unit: str | None = None,
        angular_unit: str | None = None,
        area_unit: str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Measure distance, angle, area, or a point on the raster (GeoServices ``measure``)."""
        params = _image.measure_params(
            from_geometry,
            measure_operation,
            geometry_type=geometry_type,
            to_geometry=to_geometry,
            linear_unit=linear_unit,
            angular_unit=angular_unit,
            area_unit=area_unit,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/measure", params=params)

    async def find(
        self,
        to_geometry: Mapping[str, Any] | str,
        *,
        from_geometry: Mapping[str, Any] | str | None = None,
        in_sr: int | str | None = None,
        where: str | None = None,
        object_ids: CsvValue | None = None,
        max_count: int | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Find raster catalog images whose footprint contains ``to_geometry``."""
        params = _image.find_params(
            to_geometry,
            from_geometry=from_geometry,
            in_sr=in_sr,
            where=where,
            object_ids=object_ids,
            max_count=max_count,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/find", params=params)

    async def project(
        self,
        geometries: Any,
        *,
        in_sr: int | str,
        out_sr: int | str,
        datum_transformation: int | str | None = None,
        response_format: str = "json",
        extra_params: Params = None,
    ) -> JsonObject:
        """Reproject a list of geometries against this ImageServer."""
        params = _image.image_project_params(
            geometries,
            in_sr=in_sr,
            out_sr=out_sr,
            datum_transformation=datum_transformation,
            response_format=response_format,
            extra_params=extra_params,
        )
        return await self._json("GET", f"{self.path}/project", params=params)


class AsyncGeoServicesGeometryServerClient(_AsyncProtocol):
    """Async GeoServices GeometryServer wrapper."""

    def __init__(self, client: SupportsAsyncRequest) -> None:
        super().__init__(client)
        self.path = "/rest/services/Utilities/Geometry/GeometryServer"

    async def metadata(self, *, response_format: str = "json", extra_params: Params = None) -> JsonObject:
        return await self._json("GET", self.path, params=_params({"f": response_format}, extra_params))

    async def operation(
        self,
        name: str,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        method: str = "GET",
        response_format: str = "json",
    ) -> JsonObject:
        request_params = _params({"f": response_format}, params)
        return await self._json(method, f"{self.path}/{_encode_path_segment(name)}", params=request_params, json_body=json_body)

    async def project(
        self,
        geometries: Any,
        *,
        in_sr: int | str,
        out_sr: int | str,
        extra_params: Params = None,
    ) -> JsonObject:
        return await self.operation(
            "project",
            params=_geometry.geometry_project_params(geometries, in_sr=in_sr, out_sr=out_sr, extra_params=extra_params),
        )

    async def buffer(
        self,
        geometries: Any,
        *,
        in_sr: int | str,
        distances: CsvValue,
        unit: str | None = None,
        extra_params: Params = None,
    ) -> JsonObject:
        return await self.operation(
            "buffer",
            params=_geometry.geometry_buffer_params(
                geometries, in_sr=in_sr, distances=distances, unit=unit, extra_params=extra_params
            ),
        )

    async def simplify(
        self,
        geometries: Any,
        *,
        sr: int | str | None = None,
        extra_params: Params = None,
    ) -> JsonObject:
        return await self.operation(
            "simplify",
            params=_geometry.geometry_simplify_params(geometries, sr=sr, extra_params=extra_params),
        )
