"""An OData read returns coordinates only in the CRS that its Layer is stored in, so a query may ask for no other."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ._query import odata_layer_id
from ._result_crs import WGS84_WKID, _crs_for_typed
from ._source_query import _feature_query_for_source
from .errors import HonuaCapabilityNotSupportedError
from .models import Query, SourceDescriptor


def layer_with_requested_crs(descriptor: SourceDescriptor, query: Query) -> int | None:
    """Return the Layer whose stored CRS decides whether *query* can be answered. ``None`` needs no check."""
    if descriptor.protocol != "odata" or query.crs is None or query.limit == 0:
        return None
    layer_id = odata_layer_id(_feature_query_for_source(descriptor, query))
    if layer_id is None:
        raise _refusal(descriptor, "an output crs needs a source that names one Layer.")
    return layer_id


def require_stored_crs(descriptor: SourceDescriptor, query: Query, layer: Mapping[str, Any]) -> None:
    """Refuse *query* unless it asks for the CRS that *layer* is stored in."""
    srid = layer.get("Srid")
    if not isinstance(srid, int):
        raise _refusal(descriptor, "the Layer states no Srid, so the crs of its coordinates is unknown.")
    # The server states 0 for a Layer without a CRS and returns its coordinates as WGS 84.
    stored = _crs_for_typed(srid or WGS84_WKID)
    if _crs_for_typed(query.crs) != stored:
        raise _refusal(
            descriptor, f"it returns coordinates only as the Layer stores them, in {stored}, not in {query.crs}."
        )


def _refusal(descriptor: SourceDescriptor, reason: str) -> HonuaCapabilityNotSupportedError:
    return HonuaCapabilityNotSupportedError("query", descriptor.protocol, source_id=descriptor.id, reason=reason)
