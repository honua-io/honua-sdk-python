"""OGC API Coverages and WCS 2.0 protocol clients."""

from __future__ import annotations

from collections.abc import Sequence

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest
from honua_sdk.errors import (
    HonuaRasterBudgetError,
    HonuaWcsExceptionError,
    RasterBudgetDetails,
    RasterPromotionHint,
    WcsExceptionDetails,
)

from ._base import Params, _AsyncProtocol, _SyncProtocol
from ._coverage_models import (
    DEFAULT_COVERAGE_MAX_BYTES,
    CoverageAxis,
    CoverageAxisSubset,
    CoverageDomainSet,
    CoverageRangeField,
    CoverageRangeType,
    CoverageRequest,
    CoverageResult,
    CoverageScalar,
    CoverageScaleSize,
    WcsCapabilities,
    WcsCapabilitiesRequest,
    WcsCoverageDescription,
    WcsGetCoverageRequest,
)
from ._coverage_parsers import (
    CoverageFetchSpec,
    check_wcs_xml_response,
    fetch_coverage_async,
    fetch_coverage_sync,
    parse_wcs_capabilities,
    parse_wcs_coverage_descriptions,
)
from ._coverage_query import (
    build_wcs_capabilities_query,
    build_wcs_describe_query,
    build_wcs_get_coverage_query,
    resolve_wcs_path,
)
from .ogc_extras import AsyncOgcCoveragesClient, OgcCoveragesClient

CoveragesClient = OgcCoveragesClient
AsyncCoveragesClient = AsyncOgcCoveragesClient


class WcsClient(_SyncProtocol):
    """Synchronous OGC Web Coverage Service (WCS 2.0.1) protocol client."""

    version = "2.0.1"

    def __init__(
        self,
        client: SupportsSyncRequest,
        service_id: str,
        *,
        base_path: str | None = None,
    ) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_wcs_path(service_id, base_path)

    def capabilities(self, request: WcsCapabilitiesRequest | None = None) -> WcsCapabilities:
        """Fetch and parse WCS 2.0.1 ``GetCapabilities`` metadata."""
        params = build_wcs_capabilities_query(request, self.version)
        response = self.client._request(
            "GET",
            self.path,
            params=params,
            extra_headers={"Accept": "application/xml,text/xml;q=0.9"},
        )
        return parse_wcs_capabilities(check_wcs_xml_response(response))

    def describe_coverage(
        self,
        coverage_ids: str | Sequence[str],
        *,
        extra_params: Params = None,
    ) -> tuple[WcsCoverageDescription, ...]:
        """Fetch and parse WCS 2.0.1 ``DescribeCoverage`` metadata for one or more coverages."""
        params = build_wcs_describe_query(coverage_ids, extra_params, self.version)
        response = self.client._request(
            "GET",
            self.path,
            params=params,
            extra_headers={"Accept": "application/xml,text/xml;q=0.9"},
        )
        return parse_wcs_coverage_descriptions(check_wcs_xml_response(response))

    def get_coverage(self, coverage_id: str, request: WcsGetCoverageRequest) -> CoverageResult:
        """Fetch a bounded WCS 2.0.1 coverage (GeoTIFF, PNG, or JPEG)."""
        params, accept, max_bytes = build_wcs_get_coverage_query(coverage_id, request, self.version)
        return fetch_coverage_sync(self.client, self.path, CoverageFetchSpec(params, accept, max_bytes))


class AsyncWcsClient(_AsyncProtocol):
    """Asynchronous OGC Web Coverage Service (WCS 2.0.1) protocol client."""

    version = "2.0.1"

    def __init__(
        self,
        client: SupportsAsyncRequest,
        service_id: str,
        *,
        base_path: str | None = None,
    ) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_wcs_path(service_id, base_path)

    async def capabilities(self, request: WcsCapabilitiesRequest | None = None) -> WcsCapabilities:
        """Fetch and parse WCS 2.0.1 ``GetCapabilities`` metadata."""
        params = build_wcs_capabilities_query(request, self.version)
        response = await self.client._request(
            "GET",
            self.path,
            params=params,
            extra_headers={"Accept": "application/xml,text/xml;q=0.9"},
        )
        return parse_wcs_capabilities(check_wcs_xml_response(response))

    async def describe_coverage(
        self,
        coverage_ids: str | Sequence[str],
        *,
        extra_params: Params = None,
    ) -> tuple[WcsCoverageDescription, ...]:
        """Fetch and parse WCS 2.0.1 ``DescribeCoverage`` metadata for one or more coverages."""
        params = build_wcs_describe_query(coverage_ids, extra_params, self.version)
        response = await self.client._request(
            "GET",
            self.path,
            params=params,
            extra_headers={"Accept": "application/xml,text/xml;q=0.9"},
        )
        return parse_wcs_coverage_descriptions(check_wcs_xml_response(response))

    async def get_coverage(self, coverage_id: str, request: WcsGetCoverageRequest) -> CoverageResult:
        """Fetch a bounded WCS 2.0.1 coverage (GeoTIFF, PNG, or JPEG)."""
        params, accept, max_bytes = build_wcs_get_coverage_query(coverage_id, request, self.version)
        return await fetch_coverage_async(self.client, self.path, CoverageFetchSpec(params, accept, max_bytes))


__all__ = [
    "DEFAULT_COVERAGE_MAX_BYTES",
    "AsyncCoveragesClient",
    "AsyncOgcCoveragesClient",
    "AsyncWcsClient",
    "CoverageAxis",
    "CoverageAxisSubset",
    "CoverageDomainSet",
    "CoverageRangeField",
    "CoverageRangeType",
    "CoverageRequest",
    "CoverageResult",
    "CoverageScalar",
    "CoverageScaleSize",
    "CoveragesClient",
    "HonuaRasterBudgetError",
    "HonuaWcsExceptionError",
    "OgcCoveragesClient",
    "RasterBudgetDetails",
    "RasterPromotionHint",
    "WcsCapabilities",
    "WcsCapabilitiesRequest",
    "WcsClient",
    "WcsCoverageDescription",
    "WcsExceptionDetails",
    "WcsGetCoverageRequest",
]
