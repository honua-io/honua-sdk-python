"""Asynchronous HTTP client for Honua GeocodeServer APIs."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from . import _geocoding_batch
from ._async_retry import AsyncRetryTransport
from ._auth_refresh import build_auth_refresh_hook_async
from ._default_transport import AsyncDefaultTransport
from ._geocoding_models import (
    BatchGeocodeLocation,
    BatchGeocodeOptions,
    BatchGeocodeRecord,
    BatchGeocodeResult,
    GeocodeResult,
    GeocodeSuggestion,
    ReverseGeocodeResult,
    _extract_location_xy,
    _parse_forward_candidates,
)
from ._http import (
    HTTP_LIBRARY_ERRORS,
    apply_sensitive_auth_headers_async,
    apply_sticky_options,
    build_sensitive_auth_headers,
    encode_path_segment,
    encode_request_path,
    ensure_secure_credential_transport,
    extract_trusted_authority,
    join_base_path,
    normalize_base_url,
    supplied_client_base_url,
    to_http_error,
    to_transport_error,
    validate_auth_configuration,
    validate_external_client_auth_configuration,
)
from ._responses import parse_json_response_body, required_rows
from ._retry_core import with_whole_body
from .auth import AuthProvider

__all__ = [
    "AsyncHonuaGeocodingClient",
    "BatchGeocodeLocation",
    "BatchGeocodeOptions",
    "BatchGeocodeRecord",
    "BatchGeocodeResult",
    "GeocodeResult",
    "GeocodeSuggestion",
    "ReverseGeocodeResult",
]


class AsyncHonuaGeocodingClient:
    """Asynchronous task-oriented client for Honua GeocodeServer workflows."""

    def __init__(
        self,
        base_url: str,
        *,
        locator_name: str = "World",
        timeout: float = 30.0,
        api_key: str | None = None,
        bearer_token: str | None = None,
        auth_provider: AuthProvider | None = None,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        max_retries: int = 3,
        allow_insecure_http: bool = False,
    ) -> None:
        if client is not None and transport is not None:
            raise ValueError("Provide either `client` or `transport`, not both.")
        validate_auth_configuration(bearer_token=bearer_token, auth_provider=auth_provider)
        validate_external_client_auth_configuration(
            client=client,
            api_key=api_key,
            bearer_token=bearer_token,
            auth_provider=auth_provider,
        )
        ensure_secure_credential_transport(
            base_url,
            has_credentials=bool(api_key) or bool(bearer_token) or auth_provider is not None,
            allow_insecure_http=allow_insecure_http,
        )

        self._locator_name = locator_name
        self._owns_client = client is None
        self._options_timeout: float | None = None
        self._options_max_retries: int | None = None
        if client is not None:
            self._client = client
            self._base_url = supplied_client_base_url(base_url, client)
            return

        self._base_url = httpx.URL(normalize_base_url(base_url))
        trusted_authority = extract_trusted_authority(self._base_url)
        auth_headers = build_sensitive_auth_headers(api_key=api_key, bearer_token=bearer_token)

        async def _request_hook(request: httpx.Request) -> None:
            await apply_sensitive_auth_headers_async(
                request,
                trusted_authority=trusted_authority,
                auth_headers=auth_headers,
                auth_provider=auth_provider,
            )

        # Always wrap with the retry transport, as the core client does. A zero
        # retry budget is a single attempt.
        inner = transport or AsyncDefaultTransport()
        retry_transport = AsyncRetryTransport(inner, max_retries=max_retries)
        retry_transport.set_auth_refresh(build_auth_refresh_hook_async(trusted_authority, auth_provider))
        effective_transport: httpx.AsyncBaseTransport = retry_transport

        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=timeout,
            transport=effective_transport,
            event_hooks={"request": [_request_hook]},
        )

    async def __aenter__(self) -> AsyncHonuaGeocodingClient:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Release underlying HTTP resources if this instance owns the client.

        When constructed with an externally supplied
        :class:`httpx.AsyncClient`, ownership stays with the caller and
        this coroutine is a no-op.
        """
        if self._owns_client:
            await self._client.aclose()

    async def forward_geocode(
        self,
        address: str,
        *,
        max_results: int = 10,
        country_codes: str | None = None,
        spatial_reference_wkid: int = 4326,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[GeocodeResult]:
        """Find address candidates for a single-line address string.

        Args:
            address: Free-form single-line address.
            max_results: Maximum number of candidates the server may
                return (forwarded as ``maxLocations``).
            country_codes: Optional ISO country-code filter (forwarded as
                ``countryCode``).
            spatial_reference_wkid: WKID for returned coordinates
                (forwarded as ``outSR``); defaults to ``4326`` (WGS84).

        Returns:
            A list of :class:`GeocodeResult` candidates, ordered by the
            server-reported match score.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`_request`.

        Raises:
            HonuaHttpError: The server returned a non-success status.
            HonuaTransportError: The request failed at the transport layer.
        """
        locator_segment = encode_path_segment(self._locator_name)
        params: dict[str, Any] = {
            "f": "json",
            "singleLine": address,
            "maxLocations": max_results,
            "outSR": spatial_reference_wkid,
        }
        if country_codes is not None:
            params["countryCode"] = country_codes

        data = await self._request_json(
            "GET",
            f"/rest/services/{locator_segment}/GeocodeServer/findAddressCandidates",
            params=params,
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return _parse_forward_candidates(data)

    async def reverse_geocode(
        self,
        latitude: float,
        longitude: float,
        *,
        spatial_reference_wkid: int = 4326,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> ReverseGeocodeResult | None:
        """Reverse-geocode a coordinate pair into a postal address.

        Args:
            latitude: Latitude, or the y coordinate in another system.
            longitude: Longitude, or the x coordinate in another system.
            spatial_reference_wkid: WKID of both the input coordinates
                and the response location; defaults to ``4326`` (WGS84).

        Returns:
            A :class:`ReverseGeocodeResult` when the server returned
            either an address or a location; ``None`` when neither field
            was present in the response. An address without a location has
            ``None`` as its coordinates.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`_request`.

        Raises:
            HonuaHttpError: The server returned a non-success status.
            HonuaTransportError: The request failed at the transport layer.
        """
        locator_segment = encode_path_segment(self._locator_name)
        params: dict[str, Any] = {
            "f": "json",
            "location": json.dumps(
                {"x": float(longitude), "y": float(latitude), "spatialReference": {"wkid": spatial_reference_wkid}}
            ),
            "outSR": spatial_reference_wkid,
        }

        data = await self._request_json(
            "GET",
            f"/rest/services/{locator_segment}/GeocodeServer/reverseGeocode",
            params=params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

        addr_info = data.get("address", {})
        match_addr = addr_info.get("Match_addr", "") if isinstance(addr_info, Mapping) else ""
        attributes = dict(addr_info) if isinstance(addr_info, Mapping) else {}
        coords = _extract_location_xy(data.get("location"))

        # No usable location and no address text means the server returned no
        # match — surface that as ``None`` rather than a (0, 0) "null island".
        if coords is None and not match_addr:
            return None

        match_longitude, match_latitude = coords if coords is not None else (None, None)
        return ReverseGeocodeResult(
            address=match_addr,
            longitude=match_longitude,
            latitude=match_latitude,
            attributes=attributes,
        )

    async def suggest(
        self,
        text: str,
        *,
        max_suggestions: int = 5,
        country_codes: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> list[GeocodeSuggestion]:
        """Fetch typeahead suggestions for partial address text.

        Args:
            text: Partial address text the user has typed so far.
            max_suggestions: Maximum number of suggestions to return
                (forwarded as ``maxSuggestions``).
            country_codes: Optional ISO country-code filter (forwarded as
                ``countryCode``).

        Returns:
            A list of :class:`GeocodeSuggestion` objects. Pair the
            ``magic_key`` field with a follow-up
            :meth:`forward_geocode` call to resolve a chosen suggestion.

        Per-request options (``timeout`` / ``extra_headers``) are forwarded
        to :meth:`_request`.

        Raises:
            HonuaHttpError: The server returned a non-success status.
            HonuaTransportError: The request failed at the transport layer.
        """
        locator_segment = encode_path_segment(self._locator_name)
        params: dict[str, Any] = {
            "f": "json",
            "text": text,
            "maxSuggestions": max_suggestions,
        }
        if country_codes is not None:
            params["countryCode"] = country_codes

        data = await self._request_json(
            "GET",
            f"/rest/services/{locator_segment}/GeocodeServer/suggest",
            params=params,
            timeout=timeout,
            extra_headers=extra_headers,
        )

        results: list[GeocodeSuggestion] = []
        for suggestion in required_rows(data, "suggestions"):
            if not isinstance(suggestion, Mapping):
                # Skip malformed (non-object) entries rather than raising a raw
                # AttributeError outside the Honua error contract.
                continue
            results.append(
                GeocodeSuggestion(
                    text=suggestion.get("text", ""),
                    magic_key=suggestion.get("magicKey", ""),
                    is_collection=suggestion.get("isCollection", False),
                )
            )
        return results

    async def batch_geocode(
        self,
        addresses: Sequence[str | BatchGeocodeRecord],
        options: BatchGeocodeOptions | None = None,
    ) -> BatchGeocodeResult:
        """Batch-geocode addresses via ``GeocodeServer/geocodeAddresses``."""
        opts = options or BatchGeocodeOptions()
        if not addresses:
            return _geocoding_batch.empty_batch_result(opts)
        kwargs, expected = _geocoding_batch.prepare_batch_call((self._base_url, self._locator_name), addresses, opts)
        apply_sticky_options(kwargs, self, opts.timeout)
        try:
            response = await self._client.request(**with_whole_body(kwargs))
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc
        return _geocoding_batch.parse_batch_response(expected, response, opts.spatial_reference_wkid)

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        response = await self._request(
            method,
            path,
            params=params,
            json_body=json_body,
            timeout=timeout,
            extra_headers=extra_headers,
            idempotency_key=idempotency_key,
        )
        # Reuse the shared parser so GeocodeServer error envelopes returned as
        # HTTP 200 (``{"error": {...}}``) surface as ``HonuaHttpError`` rather
        # than flowing back as a success dict.
        return parse_json_response_body(response)

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> httpx.Response:
        headers: dict[str, str] | None = None
        if extra_headers is not None or idempotency_key is not None:
            headers = {}
            if extra_headers:
                headers.update(extra_headers)
            if idempotency_key is not None:
                headers["Idempotency-Key"] = idempotency_key
        # Build a full URL the same way the core client does: prepend any
        # base-URL path prefix (so sub-path hosting resolves) and override the
        # raw path so httpx does not percent-decode already-encoded segments
        # (e.g. a locator name containing a space or "/").
        base_url = self._base_url
        raw_path = join_base_path(base_url, path)
        url = base_url.copy_with(raw_path=encode_request_path(raw_path))
        request_kwargs: dict[str, Any] = {
            "method": method,
            "url": url,
            "params": params,
            "json": json_body,
            "headers": headers,
        }
        apply_sticky_options(request_kwargs, self, timeout)
        try:
            response = await self._client.request(**with_whole_body(request_kwargs))
        except HTTP_LIBRARY_ERRORS as exc:
            raise to_transport_error(exc) from exc
        if response.status_code >= 400:
            raise to_http_error(response)
        return response
