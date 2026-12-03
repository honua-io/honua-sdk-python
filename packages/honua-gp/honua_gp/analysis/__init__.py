"""``analysis`` shim -- 15 functions.

Seven analysis tools are process-backed via the projection adapter
(:mod:`honua_gp._process_tools`):

* ``Buffer`` -> honua-server ``analytics.buffer-aggregate`` (layerId +
  distance/unit + dissolve).
* ``SpatialJoin`` -> honua-server ``analytics.spatial-join`` (layerId +
  joinLayerId + predicate).
* ``Clip`` -> honua-server ``overlay.clip`` (layer-aware inline GeoJSON).
* ``Intersect`` -> honua-server ``overlay.intersect`` (layer-aware inline GeoJSON).
* ``Union`` -> honua-server ``overlay.union`` (layer-aware inline GeoJSON).
* ``Erase`` -> honua-server ``overlay.erase`` (layer-aware inline GeoJSON).
* ``Near`` -> honua-server ``proximity.near`` (planar nearest feature).

The remaining analytics stubs (NearestNeighbor, TabulateIntersection,
MultipleRingBuffer, PointDistance, SummarizeWithin, SymmetricalDifference,
Update, Identity) have no single-call server process and stay honest
``HonuaGpUnsupportedError`` stubs with real tracking issue URLs.
"""

from __future__ import annotations

from typing import Any

from honua_gp._dispatch import raise_unsupported
from honua_gp._process_tools import Result, run_layer_process


def Buffer(*args: Any, **kwargs: Any) -> Result:
    return run_layer_process("analysis.Buffer", *args, **kwargs)


def Clip(*args: Any, **kwargs: Any) -> Result:
    return run_layer_process("analysis.Clip", *args, **kwargs)


def Intersect(*args: Any, **kwargs: Any) -> Result:
    return run_layer_process("analysis.Intersect", *args, **kwargs)


def Union(*args: Any, **kwargs: Any) -> Result:
    return run_layer_process("analysis.Union", *args, **kwargs)


def Erase(*args: Any, **kwargs: Any) -> Result:
    return run_layer_process("analysis.Erase", *args, **kwargs)


def SpatialJoin(*args: Any, **kwargs: Any) -> Result:
    return run_layer_process("analysis.SpatialJoin", *args, **kwargs)


def NearestNeighbor(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.NearestNeighbor", args=args, kwargs=kwargs)


def Near(*args: Any, **kwargs: Any) -> Result:
    return run_layer_process("analysis.Near", *args, **kwargs)


def TabulateIntersection(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.TabulateIntersection", args=args, kwargs=kwargs)


def MultipleRingBuffer(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.MultipleRingBuffer", args=args, kwargs=kwargs)


def PointDistance(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.PointDistance", args=args, kwargs=kwargs)


def SummarizeWithin(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.SummarizeWithin", args=args, kwargs=kwargs)


def SymmetricalDifference(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.SymmetricalDifference", args=args, kwargs=kwargs)


def Update(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.Update", args=args, kwargs=kwargs)


def Identity(*args: Any, **kwargs: Any) -> Any:
    raise_unsupported("analysis.Identity", args=args, kwargs=kwargs)


__all__ = [
    "Buffer",
    "Clip",
    "Erase",
    "Identity",
    "Intersect",
    "MultipleRingBuffer",
    "Near",
    "NearestNeighbor",
    "PointDistance",
    "Result",
    "SpatialJoin",
    "SummarizeWithin",
    "SymmetricalDifference",
    "TabulateIntersection",
    "Union",
    "Update",
]
