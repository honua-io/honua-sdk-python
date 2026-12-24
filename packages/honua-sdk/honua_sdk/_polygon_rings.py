"""Group the flat list of rings in a GeoServices REST polygon into polygons with their holes."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

Ring = Sequence[Sequence[Any]]


def ring_signed_area(ring: Ring) -> float:
    """Shoelace signed area in the X/Y plane (positive == counter-clockwise)."""
    area = 0.0
    count = len(ring)
    for idx in range(count):
        x1, y1 = float(ring[idx][0]), float(ring[idx][1])
        x2, y2 = float(ring[(idx + 1) % count][0]), float(ring[(idx + 1) % count][1])
        area += x1 * y2 - x2 * y1
    return area / 2.0


def polygon_parts(rings: Sequence[Ring]) -> list[list[Ring]]:
    """Return one list per polygon: its exterior ring, then its holes.

    An exterior ring is clockwise and a hole counter-clockwise, in any order. A hole
    belongs to the smallest exterior around it. A counter-clockwise ring that no
    exterior contains is an exterior that the service wound the wrong way.
    """
    if len(rings) == 1:
        return [list(rings)]
    areas = [ring_signed_area(ring) for ring in rings]
    exteriors = {index for index, area in enumerate(areas) if area <= 0}
    holes: dict[int, list[int]] = {}
    for index in sorted(set(range(len(rings))) - exteriors, key=lambda index: -areas[index]):
        around = [exterior for exterior in exteriors if _is_inside(rings[index], rings[exterior])]
        if around:
            holes.setdefault(min(around, key=lambda exterior: abs(areas[exterior])), []).append(index)
        else:
            exteriors.add(index)
    return [
        [rings[exterior], *(rings[hole] for hole in sorted(holes.get(exterior, ())))] for exterior in sorted(exteriors)
    ]


def _is_inside(inner: Ring, outer: Ring) -> bool:
    if not _box_holds(outer, inner):
        return False
    for vertex in _vertices_and_midpoints(inner):
        side = _side_of(vertex, outer)
        if side is not None:
            return side
    return True


def _box_holds(outer: Ring, inner: Ring) -> bool:
    return all(
        min(vertex[axis] for vertex in outer) <= min(vertex[axis] for vertex in inner)
        and max(vertex[axis] for vertex in inner) <= max(vertex[axis] for vertex in outer)
        for axis in (0, 1)
    )


def _vertices_and_midpoints(ring: Ring) -> list[tuple[float, float]]:
    vertices = [(float(vertex[0]), float(vertex[1])) for vertex in ring]
    pairs = zip(vertices, vertices[1:] + vertices[:1], strict=True)
    return vertices + [((x1 + x2) / 2, (y1 + y2) / 2) for (x1, y1), (x2, y2) in pairs]


def _side_of(point: tuple[float, float], ring: Ring) -> bool | None:
    """Return whether *point* is inside *ring*, or None when it lies on the ring itself."""
    x, y = point
    inside = False
    for (x1, y1, *_), (x2, y2, *_) in zip(ring, [*ring[1:], ring[0]], strict=True):
        cross = (x2 - x1) * (y - y1) - (x - x1) * (y2 - y1)
        if cross == 0 and min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2):
            return None
        if (y1 > y) != (y2 > y) and (cross > 0) == (y2 > y1):
            inside = not inside
    return inside


__all__ = ["polygon_parts", "ring_signed_area"]
