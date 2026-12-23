"""Honua compatibility shim for the desktop geoprocessing scripting API.

Customers replace the desktop scripting module import with ``import honua_gp`` and
point the shim at a Honua deployment via :func:`configure` or the
``HONUA_BASE_URL`` / ``HONUA_API_KEY`` environment variables. Every shim call
dispatches through ``honua_sdk`` / ``honua_admin`` / OGC API Processes and
writes an audit JSONL record.
"""

from __future__ import annotations

from typing import Any

# Re-export the raster input model from honua_sdk so callers can build raster
# references (layer id / raster id / GeoTIFF bytes) without importing the SDK
# module directly: ``honua_gp.RasterReference.from_layer_id(...)``.
from honua_sdk.geoprocessing import LayerReference, RasterReference

from . import analysis as analysis  # re-export sub-package
from . import da as da
from . import management as management
from . import sa as sa
from ._audit import AuditWriter, default_writer, set_audit_writer
from ._compat import COMPAT, FunctionEntry, anchor_for, entry_for
from ._errors import (
    ExecuteError,
    ExecuteWarning,
    HonuaGpConfigurationError,
    HonuaGpResolveError,
    HonuaGpUnsupportedError,
)
from ._raster_tools import RasterResult
from ._resolve import ResolvedSource, resolve
from ._session import HonuaSession, LayerAlias, get_session
from .env import env

# Re-export Describe / ListFields at the package level to mirror the real scripting API,
# where both are top-level convenience functions rather than
# ``management.*``-only.
from .management import (
    Describe,
    DescribeResult,
    FieldDescribe,
    ListFields,
    Selection,
    SpatialReferenceInfo,
)

try:
    from importlib.metadata import version as _meta_version

    __version__: str = _meta_version("honua-gp")
except Exception:  # pragma: no cover -- editable / not-installed fallback
    __version__ = "0.0.0.dev0"


def configure(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    bearer_token: str | None = None,
    client: Any | None = None,
    admin_client: Any | None = None,
    processes_client: Any | None = None,
    **client_kwargs: Any,
) -> None:
    """Configure the global Honua session.

    ``base_url`` + (``api_key`` or ``bearer_token``) is the standard path.
    The remaining keywords (``client``, ``admin_client``, ``processes_client``)
    accept pre-built instances for testing or wire-once integration cases.

    Credentials are refused over a plain ``http://`` base URL unless its host
    is ``localhost`` or a loopback address. Pass ``allow_insecure_http=True``
    (forwarded to the SDK clients) or set ``HONUA_ALLOW_INSECURE_HTTP=1`` to
    opt in.

    A ``base_url`` for another server starts a clean session: the previous
    sign-in details, client options and layer names are dropped. Pass the new
    server's sign-in details in the same call.
    """

    get_session().configure(
        base_url=base_url,
        api_key=api_key,
        bearer_token=bearer_token,
        client=client,
        admin_client=admin_client,
        processes_client=processes_client,
        **client_kwargs,
    )


def configure_from_env() -> None:
    """Configure the global session from ``HONUA_BASE_URL`` / ``HONUA_API_KEY``."""

    get_session().configure_from_env()


def close() -> None:
    """Close any clients owned by the global session."""

    get_session().close()


def reset() -> None:
    """Reset the global session (test-only helper)."""

    get_session().reset()


# Module-level shorthand for management.GetCount, as the scripting API offers.
GetCount = management.GetCount


# Legacy suffix-style aliases. The real scripting API exposes both ``analysis.Buffer``
# and ``Buffer_analysis``; many production scripts use the suffix form,
# so the shim re-exports the top-of-corpus entries that way too. Adding a
# new alias requires only listing it here and in ``__all__`` below.
_SUFFIX_ALIASES: dict[str, Any] = {
    # analysis.*
    "Buffer_analysis": analysis.Buffer,
    "Clip_analysis": analysis.Clip,
    "Erase_analysis": analysis.Erase,
    "Intersect_analysis": analysis.Intersect,
    "Near_analysis": analysis.Near,
    "SpatialJoin_analysis": analysis.SpatialJoin,
    "Union_analysis": analysis.Union,
    # management.*
    "Append_management": management.Append,
    "CalculateField_management": management.CalculateField,
    "Copy_management": management.Copy,
    "CopyFeatures_management": management.CopyFeatures,
    "Delete_management": management.Delete,
    "Dissolve_management": management.Dissolve,
    "GetCount_management": management.GetCount,
    "MakeFeatureLayer_management": management.MakeFeatureLayer,
    "MakeTableView_management": management.MakeTableView,
    "Merge_management": management.Merge,
    "Project_management": management.Project,
    "SelectLayerByAttribute_management": management.SelectLayerByAttribute,
    "SelectLayerByLocation_management": management.SelectLayerByLocation,
}

globals().update(_SUFFIX_ALIASES)


__all__ = [
    "COMPAT",
    "Append_management",
    "AuditWriter",
    "Buffer_analysis",
    "CalculateField_management",
    "Clip_analysis",
    "CopyFeatures_management",
    "Copy_management",
    "Delete_management",
    "Describe",
    "DescribeResult",
    "Dissolve_management",
    "Erase_analysis",
    "ExecuteError",
    "ExecuteWarning",
    "FieldDescribe",
    "FunctionEntry",
    "GetCount",
    "GetCount_management",
    "HonuaGpConfigurationError",
    "HonuaGpResolveError",
    "HonuaGpUnsupportedError",
    "HonuaSession",
    "Intersect_analysis",
    "LayerAlias",
    "LayerReference",
    "ListFields",
    "MakeFeatureLayer_management",
    "MakeTableView_management",
    "Merge_management",
    "Near_analysis",
    "Project_management",
    "RasterReference",
    "RasterResult",
    "ResolvedSource",
    "SelectLayerByAttribute_management",
    "SelectLayerByLocation_management",
    "Selection",
    "SpatialJoin_analysis",
    "SpatialReferenceInfo",
    "Union_analysis",
    "__version__",
    "analysis",
    "anchor_for",
    "close",
    "configure",
    "configure_from_env",
    "da",
    "default_writer",
    "entry_for",
    "env",
    "get_session",
    "management",
    "reset",
    "resolve",
    "sa",
    "set_audit_writer",
]
