"""Internal MapServer parameter builders for GeoServices REST clients."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Required, TypedDict, Unpack

from honua_sdk._bbox import format_bbox

from ._base import BboxValue, Params, _bool_text, _params, _query_value


class MapIdentifyOptions(TypedDict, total=False):
    map_extent: Required[BboxValue]
    image_display: Required[str]
    tolerance: int
    layers: str | None
    return_geometry: bool
    response_format: str
    extra_params: Params


def map_identify_params(
    geometry: Mapping[str, Any] | str,
    **options: Unpack[MapIdentifyOptions],
) -> dict[str, Any]:
    params = _params(
        {
            "f": options.get("response_format", "json"),
            "geometry": _query_value(geometry),
            "mapExtent": format_bbox(options["map_extent"]),
            "imageDisplay": options["image_display"],
            "tolerance": options.get("tolerance", 3),
            "returnGeometry": _bool_text(options.get("return_geometry", True)),
        },
        options.get("extra_params"),
    )
    layers = options.get("layers")
    if layers is not None:
        params["layers"] = layers
    return params
