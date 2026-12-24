"""Group the flat ring list of a GeoServices polygon into parts with their holes."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from itertools import pairwise
from typing import Any

Ring = Sequence[Sequence[Any]]

_LARGER = 1.0 + 1e-9
"""How much more area an exterior needs than its hole. An island that fills a hole has the same area, give or take the
rounding."""


def signed_area(ring: Ring) -> float:
    """The area of *ring*, positive when it runs counter-clockwise."""
    if not ring:
        return 0.0
    west, south = float(ring[0][0]), float(ring[0][1])
    points = [(float(vertex[0]) - west, float(vertex[1]) - south) for vertex in ring]
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise([*points, points[0]])) / 2.0


def group_rings(rings: Sequence[Ring]) -> list[list[Ring]]:
    """Return one ``[exterior, *holes]`` list for each part, in the order of the exteriors.

    An exterior runs clockwise and a hole counter-clockwise, and a hole may come before or after its exterior. A hole
    belongs to the smallest exterior around it. A first ring that runs counter-clockwise and lies in no exterior is an
    exterior too, and so is any later hole outside every exterior, because some servers write their rings the other way
    round.
    """
    outlines = [_Outline(ring) for ring in rings]
    exteriors = {index for index, outline in enumerate(outlines) if outline.area <= 0}
    if outlines and _smallest_around(0, outlines, exteriors) is None:
        exteriors.add(0)
    parts: dict[int, list[Ring]] = {}
    holes: list[tuple[int, Ring]] = []
    for index, ring in enumerate(rings):
        owner = None if index in exteriors else _smallest_around(index, outlines, exteriors)
        if owner is None:
            parts[index] = [ring]
        else:
            holes.append((owner, ring))
    for owner, ring in holes:
        parts[owner].append(ring)
    return list(parts.values())


class _Outline:
    """A closed ring, its direction and the area it covers."""

    def __init__(self, ring: Ring) -> None:
        points = [(float(vertex[0]), float(vertex[1])) for vertex in ring]
        self.edges = list(pairwise([*points, *points[:1]]))
        self.area = signed_area(ring)
        self.south = min((y for _x, y in points), default=0.0)
        self.north = max((y for _x, y in points), default=0.0)

    def surrounds(self, other: _Outline) -> bool:
        """Whether *other* lies in this ring, which it may touch.

        One point well inside *other* decides. Its vertices cannot, because the coordinates of a vertex on a sloping
        edge of this ring are rounded to one side of that edge.
        """
        point = other.inner_point()
        if point is None or abs(self.area) <= abs(other.area) * _LARGER:
            return False
        x, y = point
        return self.south <= y <= self.north and sum(crossing > x for crossing in self._crossings(y)) % 2 == 1

    def inner_point(self) -> tuple[float, float] | None:
        """The middle of the ring at half its height, or ``None`` when it covers nothing."""
        y = (self.south + self.north) / 2.0
        crossings = sorted(self._crossings(y))
        spans = list(zip(crossings[::2], crossings[1::2], strict=False))
        if not spans:
            return None
        start, end = max(spans, key=lambda span: span[1] - span[0])
        return (start + end) / 2.0, y

    def _crossings(self, y: float) -> list[float]:
        """Where the ring crosses the horizontal line at *y*."""
        return [
            x1 + (y - y1) * (x2 - x1) / (y2 - y1) for (x1, y1), (x2, y2) in self.edges if (y1 > y) != (y2 > y)
        ]


def _smallest_around(index: int, outlines: Sequence[_Outline], exteriors: Collection[int]) -> int | None:
    """The smallest of *exteriors* that surrounds the ring at *index*."""
    around = [other for other in exteriors if other != index and outlines[other].surrounds(outlines[index])]
    return min(around, key=lambda other: (abs(outlines[other].area), other), default=None)
