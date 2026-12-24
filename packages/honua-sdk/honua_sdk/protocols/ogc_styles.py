"""OGC API - Styles protocol clients (sync and async)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Unpack

from honua_sdk._responses import check_content, with_rows

from ._base import JsonObject, _AsyncProtocol, _per_call_kwargs, _SyncProtocol
from ._ogc_styles_models import (
    MAPBOX_STYLE_MEDIA_TYPE,
    SLD_10_MEDIA_TYPE,
    SLD_11_MEDIA_TYPE,
    SLD_MEDIA_TYPE,
    OgcStyleEncoding,
    OgcStyleEntry,
    OgcStyleLink,
    OgcStyleMetadata,
    OgcStylesheet,
    OgcStylesList,
    StyleCallOptions,
    StyleHandlingPolicy,
    StyleValidationMode,
    StyleWriteOptions,
    _extract_media_type,
    _prepare_style_write,
    _serialize_style_payload,
    _style_path,
    _validate_style_id,
)

__all__ = [
    "MAPBOX_STYLE_MEDIA_TYPE",
    "SLD_10_MEDIA_TYPE",
    "SLD_11_MEDIA_TYPE",
    "SLD_MEDIA_TYPE",
    "AsyncOgcStylesClient",
    "OgcStyleEncoding",
    "OgcStyleEntry",
    "OgcStyleLink",
    "OgcStyleMetadata",
    "OgcStylesClient",
    "OgcStylesList",
    "OgcStylesheet",
    "StyleCallOptions",
    "StyleHandlingPolicy",
    "StyleValidationMode",
    "StyleWriteOptions",
]


# gen_sync: begin OgcStylesClient from AsyncOgcStylesClient
# AUTO-GENERATED from AsyncOgcStylesClient by scripts/gen_sync.py — do not edit by hand.
class OgcStylesClient(_SyncProtocol):
    """Synchronous client for Honua Server's OGC API - Styles surface."""

    root = "/ogc/styles"

    def list_styles(self, **options: Unpack[StyleCallOptions]) -> OgcStylesList:
        """List available styles via ``GET /ogc/styles?f=json``."""
        payload = self._json(
            "GET",
            self.root,
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStylesList.from_dict(with_rows(payload, "styles"))

    def conformance(self, **options: Unpack[StyleCallOptions]) -> JsonObject:
        """Fetch OGC API - Styles conformance classes via ``GET /ogc/styles/conformance``."""
        return self._json(
            "GET",
            f"{self.root}/conformance",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )

    def get_stylesheet(
        self,
        style_id: str,
        *,
        encoding: OgcStyleEncoding = OgcStyleEncoding.MAPBOX_STYLE,
        **options: Unpack[StyleCallOptions],
    ) -> OgcStylesheet:
        """Fetch a content-negotiated stylesheet via ``GET /ogc/styles/{styleId}``."""
        cleaned_id = _validate_style_id(style_id)
        response = self.client._request(
            "GET",
            _style_path(self.root, cleaned_id),
            headers={"Accept": encoding.accept_header},
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
            ),
        )
        check_content(response)
        return OgcStylesheet(
            style_id=cleaned_id,
            encoding=encoding,
            media_type=_extract_media_type(response),
            content=response.text,
        )

    def get_style_metadata(
        self,
        style_id: str,
        **options: Unpack[StyleCallOptions],
    ) -> OgcStyleMetadata:
        """Fetch descriptive style metadata via ``GET /ogc/styles/{styleId}/metadata``."""
        payload = self._json(
            "GET",
            f"{_style_path(self.root, style_id)}/metadata",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStyleMetadata.from_dict(payload)

    def create_style(
        self,
        style: str | Mapping[str, Any],
        **options: Unpack[StyleWriteOptions],
    ) -> str | None:
        """Create a standalone style via ``POST /ogc/styles`` and return its ``Location`` header when present."""
        body = _serialize_style_payload(style)
        params, headers = _prepare_style_write(options)
        response = self.client._request(
            "POST",
            self.root,
            params=params,
            content=body,
            headers=headers,
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
                idempotency_key=options.get("idempotency_key"),
            ),
        )
        check_content(response)
        location = response.headers.get("location")
        return str(location) if isinstance(location, str) else None

    def update_style(
        self,
        style_id: str,
        style: str | Mapping[str, Any],
        **options: Unpack[StyleWriteOptions],
    ) -> None:
        """Update an existing style via ``PUT /ogc/styles/{styleId}``."""
        body = _serialize_style_payload(style)
        params, headers = _prepare_style_write(options)
        response = self.client._request(
            "PUT",
            _style_path(self.root, style_id),
            params=params,
            content=body,
            headers=headers,
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
                idempotency_key=options.get("idempotency_key"),
            ),
        )
        check_content(response)

    def delete_style(
        self,
        style_id: str,
        **options: Unpack[StyleWriteOptions],
    ) -> None:
        """Delete a standalone style via ``DELETE /ogc/styles/{styleId}``."""
        response = self.client._request(
            "DELETE",
            _style_path(self.root, style_id),
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
                idempotency_key=options.get("idempotency_key"),
            ),
        )
        check_content(response)
# gen_sync: end OgcStylesClient


class AsyncOgcStylesClient(_AsyncProtocol):
    """Asynchronous client for Honua Server's OGC API - Styles surface."""

    root = "/ogc/styles"

    async def list_styles(self, **options: Unpack[StyleCallOptions]) -> OgcStylesList:
        """List available styles via ``GET /ogc/styles?f=json``."""
        payload = await self._json(
            "GET",
            self.root,
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStylesList.from_dict(with_rows(payload, "styles"))

    async def conformance(self, **options: Unpack[StyleCallOptions]) -> JsonObject:
        """Fetch OGC API - Styles conformance classes via ``GET /ogc/styles/conformance``."""
        return await self._json(
            "GET",
            f"{self.root}/conformance",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )

    async def get_stylesheet(
        self,
        style_id: str,
        *,
        encoding: OgcStyleEncoding = OgcStyleEncoding.MAPBOX_STYLE,
        **options: Unpack[StyleCallOptions],
    ) -> OgcStylesheet:
        """Fetch a content-negotiated stylesheet via ``GET /ogc/styles/{styleId}``."""
        cleaned_id = _validate_style_id(style_id)
        response = await self.client._request(
            "GET",
            _style_path(self.root, cleaned_id),
            headers={"Accept": encoding.accept_header},
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
            ),
        )
        check_content(response)
        return OgcStylesheet(
            style_id=cleaned_id,
            encoding=encoding,
            media_type=_extract_media_type(response),
            content=response.text,
        )

    async def get_style_metadata(
        self,
        style_id: str,
        **options: Unpack[StyleCallOptions],
    ) -> OgcStyleMetadata:
        """Fetch descriptive style metadata via ``GET /ogc/styles/{styleId}/metadata``."""
        payload = await self._json(
            "GET",
            f"{_style_path(self.root, style_id)}/metadata",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=options.get("timeout"),
            extra_headers=options.get("extra_headers"),
        )
        return OgcStyleMetadata.from_dict(payload)

    async def create_style(
        self,
        style: str | Mapping[str, Any],
        **options: Unpack[StyleWriteOptions],
    ) -> str | None:
        """Create a standalone style via ``POST /ogc/styles`` and return its ``Location`` header when present."""
        body = _serialize_style_payload(style)
        params, headers = _prepare_style_write(options)
        response = await self.client._request(
            "POST",
            self.root,
            params=params,
            content=body,
            headers=headers,
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
                idempotency_key=options.get("idempotency_key"),
            ),
        )
        check_content(response)
        location = response.headers.get("location")
        return str(location) if isinstance(location, str) else None

    async def update_style(
        self,
        style_id: str,
        style: str | Mapping[str, Any],
        **options: Unpack[StyleWriteOptions],
    ) -> None:
        """Update an existing style via ``PUT /ogc/styles/{styleId}``."""
        body = _serialize_style_payload(style)
        params, headers = _prepare_style_write(options)
        response = await self.client._request(
            "PUT",
            _style_path(self.root, style_id),
            params=params,
            content=body,
            headers=headers,
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
                idempotency_key=options.get("idempotency_key"),
            ),
        )
        check_content(response)

    async def delete_style(
        self,
        style_id: str,
        **options: Unpack[StyleWriteOptions],
    ) -> None:
        """Delete a standalone style via ``DELETE /ogc/styles/{styleId}``."""
        response = await self.client._request(
            "DELETE",
            _style_path(self.root, style_id),
            **_per_call_kwargs(
                timeout=options.get("timeout"),
                extra_headers=options.get("extra_headers"),
                idempotency_key=options.get("idempotency_key"),
            ),
        )
        check_content(response)
