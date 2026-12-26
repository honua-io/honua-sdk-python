"""OGC Web Map Service (WMS) protocol clients."""

# ruff: noqa: E501, PLR0913

from __future__ import annotations

from honua_sdk._bbox import BboxRule, format_bbox
from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk._http import encode_path_segment
from honua_sdk._result_crs import _crs_for_typed

from ._base import (
    BboxValue,
    BinaryResponse,
    CsvValue,
    OgcImageFormat,
    Params,
    _AsyncProtocol,
    _csv,
    _params,
    _SyncProtocol,
)
from ._ows_capabilities import WmsCapabilities, parse_wms_capabilities


def _map_bbox(bbox: BboxValue, crs: str) -> str:
    """Write *bbox* in the axis order of *crs*: WMS 1.3.0 puts latitude first for EPSG:4326."""
    longitude_first = crs.upper().endswith("CRS84") or _crs_for_typed(crs) != "EPSG:4326"
    return format_bbox(bbox, BboxRule(longitude_axis=0 if longitude_first else 1))


class WmsClient(_SyncProtocol):
    """WMS wrapper."""

    def __init__(self, client: SupportsSyncRequest, service_id: str) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = f"/ogc/services/{encode_path_segment(service_id)}/wms"

    def request(self, operation: str, *, params: Params = None) -> bytes:
        return self._bytes(self.path, params=_params({"service": "WMS", "version": "1.3.0", "request": operation}, params))

    def request_response(self, operation: str, *, params: Params = None) -> BinaryResponse:
        return self._binary_response(
            self.path,
            params=_params({"service": "WMS", "version": "1.3.0", "request": operation}, params),
        )

    def capabilities(self) -> str:
        return self.request("GetCapabilities").decode("utf-8")

    def parsed_capabilities(self) -> WmsCapabilities:
        return parse_wms_capabilities(self.capabilities())

    def map(self, *, layers: CsvValue, bbox: BboxValue, width: int, height: int, crs: str = "EPSG:4326", styles: str = "", image_format: str = "image/png", extra_params: Params = None) -> bytes:
        return self.map_response(
            layers=layers,
            bbox=bbox,
            width=width,
            height=height,
            crs=crs,
            styles=styles,
            image_format=image_format,
            extra_params=extra_params,
        ).content

    def map_response(
        self,
        *,
        layers: CsvValue,
        bbox: BboxValue,
        width: int,
        height: int,
        crs: str = "EPSG:4326",
        styles: str = "",
        image_format: OgcImageFormat = "image/png",
        extra_params: Params = None,
    ) -> BinaryResponse:
        # STYLES is a mandatory GetMap parameter in WMS 1.1.1/1.3.0 (an empty
        # value selects each layer's default style), so it is always emitted.
        # For 1.3.0 with a geographic CRS such as EPSG:4326 the BBOX axis order
        # is lat/lon (miny,minx,maxy,maxx); callers must order ``bbox`` to match.
        params = _params({"layers": _csv(layers), "styles": styles, "bbox": _map_bbox(bbox, crs), "width": width, "height": height, "crs": crs, "format": image_format}, extra_params)
        return self.request_response("GetMap", params=params)

    def feature_info(self, *, layers: CsvValue, query_layers: CsvValue, i: int, j: int, bbox: BboxValue, width: int, height: int, crs: str = "EPSG:4326", info_format: str = "application/json", styles: str = "", extra_params: Params = None) -> bytes:
        return self.feature_info_response(
            layers=layers,
            query_layers=query_layers,
            i=i,
            j=j,
            bbox=bbox,
            width=width,
            height=height,
            crs=crs,
            info_format=info_format,
            styles=styles,
            extra_params=extra_params,
        ).content

    def feature_info_response(
        self,
        *,
        layers: CsvValue,
        query_layers: CsvValue,
        i: int,
        j: int,
        bbox: BboxValue,
        width: int,
        height: int,
        crs: str = "EPSG:4326",
        info_format: str = "application/json",
        styles: str = "",
        extra_params: Params = None,
    ) -> BinaryResponse:
        # GetFeatureInfo embeds a GetMap request, so the mandatory map params
        # (CRS, STYLES) plus the mandatory INFO_FORMAT must be present or
        # spec-compliant servers reject the request.
        params = _params({"layers": _csv(layers), "styles": styles, "query_layers": _csv(query_layers), "crs": crs, "info_format": info_format, "i": i, "j": j, "bbox": _map_bbox(bbox, crs), "width": width, "height": height}, extra_params)
        return self.request_response("GetFeatureInfo", params=params)


class AsyncWmsClient(_AsyncProtocol):
    """Async WMS wrapper."""

    def __init__(self, client: SupportsAsyncRequest, service_id: str) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = f"/ogc/services/{encode_path_segment(service_id)}/wms"

    async def request(self, operation: str, *, params: Params = None) -> bytes:
        return await self._bytes(self.path, params=_params({"service": "WMS", "version": "1.3.0", "request": operation}, params))

    async def request_response(self, operation: str, *, params: Params = None) -> BinaryResponse:
        return await self._binary_response(
            self.path,
            params=_params({"service": "WMS", "version": "1.3.0", "request": operation}, params),
        )

    async def capabilities(self) -> str:
        return (await self.request("GetCapabilities")).decode("utf-8")

    async def parsed_capabilities(self) -> WmsCapabilities:
        return parse_wms_capabilities(await self.capabilities())

    async def map(self, *, layers: CsvValue, bbox: BboxValue, width: int, height: int, crs: str = "EPSG:4326", styles: str = "", image_format: str = "image/png", extra_params: Params = None) -> bytes:
        return (
            await self.map_response(
                layers=layers,
                bbox=bbox,
                width=width,
                height=height,
                crs=crs,
                styles=styles,
                image_format=image_format,
                extra_params=extra_params,
            )
        ).content

    async def map_response(
        self,
        *,
        layers: CsvValue,
        bbox: BboxValue,
        width: int,
        height: int,
        crs: str = "EPSG:4326",
        styles: str = "",
        image_format: OgcImageFormat = "image/png",
        extra_params: Params = None,
    ) -> BinaryResponse:
        # STYLES is a mandatory GetMap parameter in WMS 1.1.1/1.3.0 (an empty
        # value selects each layer's default style), so it is always emitted.
        # For 1.3.0 with a geographic CRS such as EPSG:4326 the BBOX axis order
        # is lat/lon (miny,minx,maxy,maxx); callers must order ``bbox`` to match.
        params = _params({"layers": _csv(layers), "styles": styles, "bbox": _map_bbox(bbox, crs), "width": width, "height": height, "crs": crs, "format": image_format}, extra_params)
        return await self.request_response("GetMap", params=params)

    async def feature_info(self, *, layers: CsvValue, query_layers: CsvValue, i: int, j: int, bbox: BboxValue, width: int, height: int, crs: str = "EPSG:4326", info_format: str = "application/json", styles: str = "", extra_params: Params = None) -> bytes:
        return (
            await self.feature_info_response(
                layers=layers,
                query_layers=query_layers,
                i=i,
                j=j,
                bbox=bbox,
                width=width,
                height=height,
                crs=crs,
                info_format=info_format,
                styles=styles,
                extra_params=extra_params,
            )
        ).content

    async def feature_info_response(
        self,
        *,
        layers: CsvValue,
        query_layers: CsvValue,
        i: int,
        j: int,
        bbox: BboxValue,
        width: int,
        height: int,
        crs: str = "EPSG:4326",
        info_format: str = "application/json",
        styles: str = "",
        extra_params: Params = None,
    ) -> BinaryResponse:
        # GetFeatureInfo embeds a GetMap request, so the mandatory map params
        # (CRS, STYLES) plus the mandatory INFO_FORMAT must be present or
        # spec-compliant servers reject the request.
        params = _params({"layers": _csv(layers), "styles": styles, "query_layers": _csv(query_layers), "crs": crs, "info_format": info_format, "i": i, "j": j, "bbox": _map_bbox(bbox, crs), "width": width, "height": height}, extra_params)
        return await self.request_response("GetFeatureInfo", params=params)


__all__ = [
    "AsyncWmsClient",
    "WmsClient",
]
