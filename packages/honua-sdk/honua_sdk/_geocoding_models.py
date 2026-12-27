"""Shared data models for the sync/async GeocodeServer clients.

These types are defined once here and imported by both the asynchronous
source-of-truth (:mod:`honua_sdk.async_geocoding`) and its generated
synchronous mirror (:mod:`honua_sdk.geocoding`), so the codegen transform in
``scripts/gen_sync.py`` only has to mirror the client class — the models do
not differ between the two transports.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from ._arguments import finite_number
from ._masked_printing import print_without_credentials
from ._responses import required_rows


@dataclass
class GeocodeResult:
    address: str
    latitude: float
    longitude: float
    score: float
    attributes: dict[str, str | None]


@dataclass
class ReverseGeocodeResult:
    """An address near a point. ``latitude`` and ``longitude`` are ``None`` when the server gives no location for it."""

    address: str
    latitude: float | None
    longitude: float | None
    attributes: dict[str, str | None]


@dataclass
class GeocodeSuggestion:
    text: str
    magic_key: str
    is_collection: bool


@dataclass(frozen=True, slots=True)
class BatchGeocodeRecord:
    """One input address record for ``GeocodeServer/geocodeAddresses``."""

    single_line: str | None = None
    object_id: int | None = None
    address: str | None = None
    city: str | None = None
    region: str | None = None
    postal: str | None = None
    country_code: str | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class BatchGeocodeOptions:
    """Optional parameters for ``GeocodeServer/geocodeAddresses``."""

    spatial_reference_wkid: int = 4326
    country_codes: str | Sequence[str] | None = None
    out_fields: str | Sequence[str] | None = None
    provider: str | None = None
    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class BatchGeocodeLocation:
    """One correlated output location from ``GeocodeServer/geocodeAddresses``."""

    result_id: int
    input_address: str
    matched: bool
    address: str
    latitude: float | None
    longitude: float | None
    score: float
    status: str | None
    attributes: Mapping[str, str | None]

    def to_geocode_result(self) -> GeocodeResult | None:
        """Convert a matched entry to a :class:`GeocodeResult`, or ``None`` if unmatched."""
        if not self.matched or self.latitude is None or self.longitude is None:
            return None
        return GeocodeResult(
            address=self.address,
            latitude=self.latitude,
            longitude=self.longitude,
            score=self.score,
            attributes=dict(self.attributes),
        )


@dataclass(frozen=True, slots=True)
class BatchGeocodeResult:
    """Typed response from ``GeocodeServer/geocodeAddresses``."""

    locations: tuple[BatchGeocodeLocation, ...]
    spatial_reference_wkid: int | None
    raw: Mapping[str, Any] = field(repr=False)

    @property
    def matched(self) -> tuple[BatchGeocodeLocation, ...]:
        """Return only matched locations in input order."""
        return tuple(item for item in self.locations if item.matched)

    @property
    def unmatched(self) -> tuple[BatchGeocodeLocation, ...]:
        """Return only unmatched locations in input order."""
        return tuple(item for item in self.locations if not item.matched)


def _extract_location_xy(location: Any) -> tuple[float, float] | None:
    """Return ``(longitude, latitude)`` from a GeocodeServer ``location``.

    Returns ``None`` when the location is missing, not a mapping, or lacks a
    usable ``x``/``y`` pair. Defaulting absent coordinates to ``0`` would
    silently emit a valid-looking ``(0, 0)`` "null island" result that masks
    a geocode miss — so a missing location is treated as "no result" instead.
    """
    if not isinstance(location, Mapping):
        return None
    raw_x = location.get("x")
    raw_y = location.get("y")
    if raw_x is None or raw_y is None or isinstance(raw_x, bool) or isinstance(raw_y, bool):
        return None
    try:
        x, y = float(raw_x), float(raw_y)
    except (TypeError, ValueError):
        return None
    return (x, y) if math.isfinite(x) and math.isfinite(y) else None


def _reverse_geocode_params(latitude: float, longitude: float, wkid: int) -> dict[str, Any]:
    x, y = finite_number("longitude", longitude), finite_number("latitude", latitude)
    location = {"x": x, "y": y, "spatialReference": {"wkid": wkid}}
    return {"f": "json", "location": json.dumps(location), "outSR": wkid}


def _parse_reverse_match(data: Mapping[str, Any]) -> ReverseGeocodeResult | None:
    """The address and its location, or ``None`` when the server gave neither."""
    address = data.get("address", {})
    attributes = dict(address) if isinstance(address, Mapping) else {}
    match_address = attributes.get("Match_addr", "")
    location = _extract_location_xy(data.get("location"))
    if location is None and not match_address:
        return None
    longitude, latitude = location or (None, None)
    return ReverseGeocodeResult(address=match_address, longitude=longitude, latitude=latitude, attributes=attributes)


def _parse_forward_candidates(data: Mapping[str, Any]) -> list[GeocodeResult]:
    results: list[GeocodeResult] = []
    for candidate in required_rows(data, "candidates"):
        if not isinstance(candidate, Mapping):
            continue
        coords = _extract_location_xy(candidate.get("location"))
        if coords is None:
            continue
        longitude, latitude = coords
        raw_score = candidate.get("score", 0.0)
        score = (
            float(raw_score)
            if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool) and math.isfinite(raw_score)
            else 0.0
        )
        results.append(
            GeocodeResult(
                address=candidate.get("address", ""),
                longitude=longitude,
                latitude=latitude,
                score=score,
                attributes=candidate.get("attributes", {}),
            )
        )
    return results
