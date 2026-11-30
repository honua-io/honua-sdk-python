"""Honua Python SDK -- data-plane and protocol clients.

The top-level namespace exposes the *task-oriented* public surface: the
sync/async :class:`HonuaClient` and :class:`AsyncHonuaClient`, the geocoding
clients, typed models (:class:`Query`, :class:`Result`,
:class:`SourceDescriptor`, etc.), the :class:`Source` / :class:`AsyncSource`
facade, the auth helpers, and the error hierarchy.

Per-protocol HTTP handler classes (``GeoServicesFeatureServerClient``,
``StacClient``, ``WfsClient``, ``HonuaOgcFeatures``, the ``Async*`` variants,
helper dataclasses like ``BinaryResponse`` / ``ODataQuery``, and the
``BboxValue`` / ``CsvValue`` / ``JsonObject`` type aliases) live under the
``honua_sdk.protocols`` and ``honua_sdk.ogc`` submodules to keep the
top-level namespace focused::

    from honua_sdk.protocols import BinaryResponse, ODataQuery, WfsClient
    from honua_sdk.ogc import HonuaOgcFeatures

Optional GeoPandas integration is available via ``honua_sdk.geopandas``::

    from honua_sdk.geopandas import (
        arrow_to_geodataframe,
        features_to_geodataframe,
        geodataframe_to_features,
        to_geodataframe,
    )

Install with:  ``pip install honua-sdk[geopandas]``

Optional Arrow IPC / GeoParquet decoding for ``query_arrow`` and
``query_parquet`` is available via ``honua_sdk.arrow``::

    from honua_sdk.arrow import decode_arrow_ipc, decode_parquet

Install with:  ``pip install honua-sdk[arrow]``

Optional raster interop (for server geoprocessing output) is available via
``honua_sdk.raster``::

    from honua_sdk.raster import geotiff_to_xarray, open_geotiff

Install with:  ``pip install honua-sdk[raster]``
"""

from __future__ import annotations

try:
    from importlib.metadata import version as _meta_version

    __version__: str = _meta_version("honua-sdk")
except Exception:  # pragma: no cover -- editable / not-installed fallback
    __version__ = "0.0.0.dev0"

from ._cog_models import (
    DEFAULT_PROMOTION_PROCESS_ID,
    SUPPORTED_COMPRESSIONS,
    SUPPORTED_PREDICTORS,
    SUPPORTED_PUBLIC_TILE_FORMATS,
    SUPPORTED_TILE_MATRIX_SETS,
    CogMetadata,
    CogOverviewLevel,
    CogRangeRecord,
    CogSessionOptions,
    CogSupportDisposition,
    CogSupportEvaluation,
    CogTileRequest,
    CogTransferLedger,
    CogTransferLimits,
    CogWindowData,
    evaluate_cog_support,
    evaluate_cog_tile_matrix_set,
)
from ._geocoding_models import (
    GeocodeResult,
    GeocodeSuggestion,
    ReverseGeocodeResult,
)
from ._portal_models import (
    PortalAuthInfo,
    PortalClientConfig,
    PortalFeatureServiceRef,
    PortalInfo,
    PortalItem,
    PortalRequestOptions,
    PortalSearchOptions,
    PortalSearchResult,
    PortalSelf,
    PortalTokenCredential,
    PortalTokenOptions,
    PortalUser,
)
from ._portal_urls import normalize_portal_url, resolve_feature_service_url
from .async_client import AsyncHonuaClient
from .async_cog import AsyncCogClient, AsyncCogSession
from .async_geocoding import AsyncHonuaGeocodingClient
from .async_portal import AsyncHonuaPortalClient, AsyncPortalFeatureService
from .auth import (
    AsyncAuthProvider,
    AsyncRefreshableBearerTokenProvider,
    AuthProvider,
    BearerToken,
    CallableAuthProvider,
    InMemoryTokenStore,
    RefreshableBearerTokenProvider,
    StaticAuthProvider,
    TokenStore,
)
from .client import HonuaClient
from .cog import CogClient, CogSession
from .errors import (
    CogUnsupportedDetails,
    FailureKind,
    FieldFailure,
    HonuaAuthError,
    HonuaCapabilityNotSupportedError,
    HonuaCogError,
    HonuaCogUnsupportedError,
    HonuaError,
    HonuaGrpcError,
    HonuaHttpError,
    HonuaRasterBudgetError,
    HonuaRateLimitError,
    HonuaTimeoutError,
    HonuaTransportError,
    HonuaWcsExceptionError,
    ProtocolMetadata,
    RasterBudgetDetails,
    RasterPromotionHint,
    TerminalFailureReceipt,
    WcsExceptionDetails,
)
from .geocoding import HonuaGeocodingClient
from .models import (
    CAPABILITIES,
    DEFAULT_CAPABILITIES,
    PROTOCOL_ALIASES,
    PROTOCOLS,
    ApplyEditsResult,
    Capability,
    DataPlaneCapabilities,
    DegradedReason,
    EditOperationResult,
    Extent,
    Feature,
    FeatureQuery,
    FeatureQueryResult,
    FeatureSet,
    Field,
    LayerSchema,
    Pagination,
    Protocol,
    Query,
    QueryFeature,
    QueryProtocol,
    Result,
    ServiceAddress,
    ServiceSummary,
    SourceDescriptor,
    SourceLocator,
    capability_set,
    default_capabilities,
    normalize_capability,
    normalize_protocol,
)
from .portal import HonuaPortalClient, PortalFeatureService
from .source import AsyncSource, Source

# Per-protocol handler classes (sync + async), helper dataclasses, and type
# aliases intentionally do NOT appear in ``__all__``. Import them from
# ``honua_sdk.protocols`` or ``honua_sdk.ogc`` instead.

__all__ = [  # noqa: RUF022 -- grouped by category for human discoverability
    "__version__",
    # Clients (sync + async, data-plane + geocoding + portal facade)
    "HonuaClient",
    "AsyncHonuaClient",
    "HonuaGeocodingClient",
    "AsyncHonuaGeocodingClient",
    "HonuaPortalClient",
    "AsyncHonuaPortalClient",
    "PortalFeatureService",
    "AsyncPortalFeatureService",
    # COG sessions, managed tile client, and support matrix
    "CogSession",
    "AsyncCogSession",
    "CogClient",
    "AsyncCogClient",
    "CogMetadata",
    "CogOverviewLevel",
    "CogRangeRecord",
    "CogSessionOptions",
    "CogSupportDisposition",
    "CogSupportEvaluation",
    "CogTileRequest",
    "CogTransferLedger",
    "CogTransferLimits",
    "CogWindowData",
    "DEFAULT_PROMOTION_PROCESS_ID",
    "SUPPORTED_COMPRESSIONS",
    "SUPPORTED_PREDICTORS",
    "SUPPORTED_PUBLIC_TILE_FORMATS",
    "SUPPORTED_TILE_MATRIX_SETS",
    "evaluate_cog_support",
    "evaluate_cog_tile_matrix_set",
    # Source / Query facade
    "Source",
    "AsyncSource",
    "ServiceAddress",
    "SourceDescriptor",
    "SourceLocator",
    "Query",
    "Pagination",
    "Result",
    "QueryFeature",
    "DegradedReason",
    "FeatureQuery",
    "FeatureQueryResult",
    # Typed layer schema (Describe / ListFields equivalent)
    "LayerSchema",
    "Field",
    "Extent",
    # Legacy / protocol-shaped models still surfaced at the top level
    "Feature",
    "FeatureSet",
    "ApplyEditsResult",
    "EditOperationResult",
    "DataPlaneCapabilities",
    "ServiceSummary",
    # Geocoding result models
    "GeocodeResult",
    "GeocodeSuggestion",
    "ReverseGeocodeResult",
    # Portal facade models, options, and URL helpers
    "PortalAuthInfo",
    "PortalClientConfig",
    "PortalFeatureServiceRef",
    "PortalInfo",
    "PortalItem",
    "PortalRequestOptions",
    "PortalSearchOptions",
    "PortalSearchResult",
    "PortalSelf",
    "PortalTokenCredential",
    "PortalTokenOptions",
    "PortalUser",
    "normalize_portal_url",
    "resolve_feature_service_url",
    # Protocol / capability registry + normalization helpers
    "Protocol",
    "QueryProtocol",
    "Capability",
    "PROTOCOLS",
    "PROTOCOL_ALIASES",
    "CAPABILITIES",
    "DEFAULT_CAPABILITIES",
    "normalize_protocol",
    "normalize_capability",
    "capability_set",
    "default_capabilities",
    # Auth
    "AuthProvider",
    "AsyncAuthProvider",
    "AsyncRefreshableBearerTokenProvider",
    "BearerToken",
    "CallableAuthProvider",
    "InMemoryTokenStore",
    "RefreshableBearerTokenProvider",
    "StaticAuthProvider",
    "TokenStore",
    # Error hierarchy
    "HonuaError",
    "HonuaCapabilityNotSupportedError",
    "HonuaCogError",
    "HonuaHttpError",
    "HonuaAuthError",
    "HonuaRateLimitError",
    "HonuaRasterBudgetError",
    "HonuaCogUnsupportedError",
    "HonuaWcsExceptionError",
    "HonuaTransportError",
    "HonuaTimeoutError",
    "HonuaGrpcError",
    "CogUnsupportedDetails",
    "FailureKind",
    "FieldFailure",
    "ProtocolMetadata",
    "RasterBudgetDetails",
    "RasterPromotionHint",
    "TerminalFailureReceipt",
    "WcsExceptionDetails",
]
