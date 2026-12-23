"""Domain sub-clients (sync & async) for Honua Admin OGC and layer styles."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Unpack

import httpx
from honua_sdk.http import check_content, decode_model, encode_path_segment, with_rows

from ._models import (
    DEFAULT_STYLE_ENCODING as _DEFAULT_STYLE_ENCODING,
)
from ._models import (
    LayerStyleResponse,
    LayerStyleUpdateRequest,
    OgcStyleMetadata,
    OgcStylesheet,
    OgcStylesList,
    StyleEncoding,
    style_encoding_media_type,
)
from ._subclient_options import (
    AdminCallOptions,
    AdminWriteOptions,
    StylesheetOptions,
    StyleUpdateOptions,
)
from ._transport import (
    JsonEndpoint,
    RawEndpoint,
    SupportsAsyncAdminTransport,
    SupportsSyncAdminTransport,
    dispatch_json_async,
    dispatch_json_sync,
    dispatch_raw_async,
    dispatch_raw_sync,
    json_object,
)


def _stylesheet_from_response(
    style_id: str,
    encoding: StyleEncoding,
    response: httpx.Response,
) -> OgcStylesheet:
    check_content(response)
    return OgcStylesheet(
        style_id=style_id,
        encoding=encoding,
        media_type=response.headers.get("content-type", style_encoding_media_type(encoding)),
        content=response.text,
    )


def _update_style_headers(options: StyleUpdateOptions) -> dict[str, str]:
    headers = {"Content-Type": style_encoding_media_type("mapbox-style")}
    if options.get("strict", False):
        headers["Prefer"] = "handling=strict"
    return headers


def _list_spec(options: AdminCallOptions) -> RawEndpoint[OgcStylesList]:
    return RawEndpoint(
        "GET",
        "/ogc/styles",
        lambda response: decode_model(OgcStylesList.from_dict, with_rows(json_object(response), "styles")),
        params={"f": "json"},
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _get_stylesheet_spec(style_id: str, options: StylesheetOptions) -> RawEndpoint[OgcStylesheet]:
    encoding: StyleEncoding = options.get("encoding", _DEFAULT_STYLE_ENCODING)
    accept = style_encoding_media_type(encoding)
    return RawEndpoint(
        "GET",
        f"/ogc/styles/{encode_path_segment(style_id)}",
        lambda response: _stylesheet_from_response(style_id, encoding, response),
        headers={"Accept": accept},
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _get_metadata_spec(style_id: str, options: AdminCallOptions) -> RawEndpoint[OgcStyleMetadata]:
    return RawEndpoint(
        "GET",
        f"/ogc/styles/{encode_path_segment(style_id)}/metadata",
        lambda response: decode_model(OgcStyleMetadata.from_dict, json_object(response)),
        params={"f": "json"},
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _update_spec(
    style_id: str, style: Mapping[str, Any], options: StyleUpdateOptions
) -> RawEndpoint[None]:
    return RawEndpoint(
        "PUT",
        f"/ogc/styles/{encode_path_segment(style_id)}",
        lambda _response: None,
        json_body=dict(style),
        headers=_update_style_headers(options),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


def _get_layer_style_spec(layer_id: int, options: AdminCallOptions) -> JsonEndpoint[LayerStyleResponse]:
    return JsonEndpoint(
        "GET",
        f"/api/v1/admin/metadata/layers/{layer_id}/style",
        LayerStyleResponse.from_dict,
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
    )


def _update_layer_style_spec(
    layer_id: int, request: LayerStyleUpdateRequest, options: AdminWriteOptions
) -> JsonEndpoint[LayerStyleResponse]:
    return JsonEndpoint(
        "PUT",
        f"/api/v1/admin/metadata/layers/{layer_id}/style",
        LayerStyleResponse.from_dict,
        json_body=request.to_dict(),
        timeout=options.get("timeout"),
        extra_headers=options.get("extra_headers"),
        idempotency_key=options.get("idempotency_key"),
    )


class AdminStylesClient:
    """Resource sub-client for OGC and layer styles."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> OgcStylesList:
        """List OGC styles."""
        return dispatch_raw_sync(self._client, _list_spec(options))

    def get_stylesheet(self, style_id: str, **options: Unpack[StylesheetOptions]) -> OgcStylesheet:
        """Fetch an OGC stylesheet document."""
        return dispatch_raw_sync(self._client, _get_stylesheet_spec(style_id, options))

    def get_metadata(self, style_id: str, **options: Unpack[AdminCallOptions]) -> OgcStyleMetadata:
        """Fetch metadata for an OGC style."""
        return dispatch_raw_sync(self._client, _get_metadata_spec(style_id, options))

    def update(self, style_id: str, style: Mapping[str, Any], **options: Unpack[StyleUpdateOptions]) -> None:
        """Create or replace an OGC stylesheet."""
        dispatch_raw_sync(self._client, _update_spec(style_id, style, options))

    def get_layer_style(self, layer_id: int, **options: Unpack[AdminCallOptions]) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        return dispatch_json_sync(self._client, _get_layer_style_spec(layer_id, options))

    def update_layer_style(
        self, layer_id: int, request: LayerStyleUpdateRequest, **options: Unpack[AdminWriteOptions]
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        return dispatch_json_sync(self._client, _update_layer_style_spec(layer_id, request, options))


class AsyncAdminStylesClient:
    """Async resource sub-client for OGC and layer styles."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> OgcStylesList:
        """List OGC styles."""
        return await dispatch_raw_async(self._client, _list_spec(options))

    async def get_stylesheet(self, style_id: str, **options: Unpack[StylesheetOptions]) -> OgcStylesheet:
        """Fetch an OGC stylesheet document."""
        return await dispatch_raw_async(self._client, _get_stylesheet_spec(style_id, options))

    async def get_metadata(self, style_id: str, **options: Unpack[AdminCallOptions]) -> OgcStyleMetadata:
        """Fetch metadata for an OGC style."""
        return await dispatch_raw_async(self._client, _get_metadata_spec(style_id, options))

    async def update(self, style_id: str, style: Mapping[str, Any], **options: Unpack[StyleUpdateOptions]) -> None:
        """Create or replace an OGC stylesheet."""
        await dispatch_raw_async(self._client, _update_spec(style_id, style, options))

    async def get_layer_style(self, layer_id: int, **options: Unpack[AdminCallOptions]) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        return await dispatch_json_async(self._client, _get_layer_style_spec(layer_id, options))

    async def update_layer_style(
        self, layer_id: int, request: LayerStyleUpdateRequest, **options: Unpack[AdminWriteOptions]
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        return await dispatch_json_async(self._client, _update_layer_style_spec(layer_id, request, options))
