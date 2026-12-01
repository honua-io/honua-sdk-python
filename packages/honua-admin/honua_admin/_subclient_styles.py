"""Domain sub-clients (sync & async) for Honua Admin OGC and layer styles."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Unpack

import httpx
from honua_sdk.http import encode_path_segment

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
from ._transport import SupportsAsyncAdminTransport, SupportsSyncAdminTransport, json_object


def _stylesheet_from_response(
    style_id: str,
    encoding: StyleEncoding,
    response: httpx.Response,
) -> OgcStylesheet:
    return OgcStylesheet(
        style_id=style_id,
        encoding=encoding,
        media_type=response.headers.get("content-type", style_encoding_media_type(encoding)),
        content=response.text,
    )


def _update_style_headers(*, strict: bool) -> dict[str, str]:
    headers = {"Content-Type": style_encoding_media_type("mapbox-style")}
    if strict:
        headers["Prefer"] = "handling=strict"
    return headers


class AdminStylesClient:
    """Resource sub-client for OGC and layer styles."""

    def __init__(self, client: SupportsSyncAdminTransport) -> None:
        self._client = client

    def list(self, **options: Unpack[AdminCallOptions]) -> OgcStylesList:
        """List OGC styles."""
        response = self._client._request(
            "GET",
            "/ogc/styles",
            params={"f": "json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStylesList.from_dict(json_object(response))

    def get_stylesheet(
        self,
        style_id: str,
        **options: Unpack[StylesheetOptions],
    ) -> OgcStylesheet:
        """Fetch an OGC stylesheet document."""
        encoding: StyleEncoding = options.get("encoding", _DEFAULT_STYLE_ENCODING)
        accept = style_encoding_media_type(encoding)
        response = self._client._request(
            "GET",
            f"/ogc/styles/{encode_path_segment(style_id)}",
            headers={"Accept": accept},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return _stylesheet_from_response(style_id, encoding, response)

    def get_metadata(
        self,
        style_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OgcStyleMetadata:
        """Fetch metadata for an OGC style."""
        response = self._client._request(
            "GET",
            f"/ogc/styles/{encode_path_segment(style_id)}/metadata",
            params={"f": "json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStyleMetadata.from_dict(json_object(response))

    def update(
        self,
        style_id: str,
        style: Mapping[str, Any],
        **options: Unpack[StyleUpdateOptions],
    ) -> None:
        """Create or replace an OGC stylesheet."""
        self._client._request(
            "PUT",
            f"/ogc/styles/{encode_path_segment(style_id)}",
            json_body=dict(style),
            headers=_update_style_headers(strict=bool(options.get("strict", False))),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    def get_layer_style(
        self,
        layer_id: int,
        **options: Unpack[AdminCallOptions],
    ) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        data = self._client._request_json(
            "GET",
            f"/api/v1/admin/metadata/layers/{layer_id}/style",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return LayerStyleResponse.from_dict(data)

    def update_layer_style(
        self,
        layer_id: int,
        request: LayerStyleUpdateRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        data = self._client._request_json(
            "PUT",
            f"/api/v1/admin/metadata/layers/{layer_id}/style",
            json_body=request.to_dict(),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return LayerStyleResponse.from_dict(data)


class AsyncAdminStylesClient:
    """Async resource sub-client for OGC and layer styles."""

    def __init__(self, client: SupportsAsyncAdminTransport) -> None:
        self._client = client

    async def list(self, **options: Unpack[AdminCallOptions]) -> OgcStylesList:
        """List OGC styles."""
        response = await self._client._request(
            "GET",
            "/ogc/styles",
            params={"f": "json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStylesList.from_dict(json_object(response))

    async def get_stylesheet(
        self,
        style_id: str,
        **options: Unpack[StylesheetOptions],
    ) -> OgcStylesheet:
        """Fetch an OGC stylesheet document."""
        encoding: StyleEncoding = options.get("encoding", _DEFAULT_STYLE_ENCODING)
        accept = style_encoding_media_type(encoding)
        response = await self._client._request(
            "GET",
            f"/ogc/styles/{encode_path_segment(style_id)}",
            headers={"Accept": accept},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return _stylesheet_from_response(style_id, encoding, response)

    async def get_metadata(
        self,
        style_id: str,
        **options: Unpack[AdminCallOptions],
    ) -> OgcStyleMetadata:
        """Fetch metadata for an OGC style."""
        response = await self._client._request(
            "GET",
            f"/ogc/styles/{encode_path_segment(style_id)}/metadata",
            params={"f": "json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStyleMetadata.from_dict(json_object(response))

    async def update(
        self,
        style_id: str,
        style: Mapping[str, Any],
        **options: Unpack[StyleUpdateOptions],
    ) -> None:
        """Create or replace an OGC stylesheet."""
        await self._client._request(
            "PUT",
            f"/ogc/styles/{encode_path_segment(style_id)}",
            json_body=dict(style),
            headers=_update_style_headers(strict=bool(options.get("strict", False))),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )

    async def get_layer_style(
        self,
        layer_id: int,
        **options: Unpack[AdminCallOptions],
    ) -> LayerStyleResponse:
        """Fetch the style definition attached to *layer_id*."""
        data = await self._client._request_json(
            "GET",
            f"/api/v1/admin/metadata/layers/{layer_id}/style",
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return LayerStyleResponse.from_dict(data)

    async def update_layer_style(
        self,
        layer_id: int,
        request: LayerStyleUpdateRequest,
        **options: Unpack[AdminWriteOptions],
    ) -> LayerStyleResponse:
        """Update the style definition attached to *layer_id*."""
        data = await self._client._request_json(
            "PUT",
            f"/api/v1/admin/metadata/layers/{layer_id}/style",
            json_body=request.to_dict(),
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
            idempotency_key=options.get("idempotency_key"),
        )
        return LayerStyleResponse.from_dict(data)
