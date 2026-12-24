"""Group the flat ring list of a GeoServices polygon into parts with their holes."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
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
    belongs to the smallest exterior around it. When the bounds of only one exterior are around it, that one is not
    checked further. A first ring that runs counter-clockwise and lies in no exterior is an exterior too, and so is any
    later hole outside the bounds of every exterior, because some servers write their rings the other way round.
    """
    outlines = [_Outline(ring) for ring in rings]
    owners = _owners(outlines)
    parts = {index: [ring] for index, ring in enumerate(rings) if index not in owners}
    for index, owner in sorted(owners.items()):
        parts[owner].append(rings[index])
    return list(parts.values())


class _Outline:
    """A closed ring, its direction and the area it covers."""

    def __init__(self, ring: Ring) -> None:
        points = [(float(vertex[0]), float(vertex[1])) for vertex in ring] or [(0.0, 0.0)]
        self.edges = list(pairwise([*points, points[0]]))
        self.area = signed_area(ring)
        xs, ys = zip(*points, strict=True)
        self.west, self.south, self.east, self.north = min(xs), min(ys), max(xs), max(ys)
        self.inner_x, self.inner_y = self._inner_point()

    def may_surround(self, other: _Outline) -> bool:
        """Whether this ring is large enough for *other* and has its middle within bounds."""
        is_larger = abs(self.area) > abs(other.area) * _LARGER
        return is_larger and self.south <= other.inner_y <= self.north and self.west <= other.inner_x <= self.east

    def surrounds(self, other: _Outline) -> bool:
        """Whether *other* lies in this ring, which it may touch.

        One point well inside *other* decides. Its vertices cannot, because the coordinates of a vertex on a sloping
        edge of this ring are rounded to one side of that edge.
        """
        return sum(crossing > other.inner_x for crossing in self._crossings(other.inner_y)) % 2 == 1

    def _inner_point(self) -> tuple[float, float]:
        """The middle of the ring at half its height, or its corner when it covers nothing."""
        y = (self.south + self.north) / 2.0
        crossings = sorted(self._crossings(y))
        spans = zip(crossings[::2], crossings[1::2], strict=False)
        start, end = max(spans, key=lambda span: span[1] - span[0], default=(self.west, self.west))
        return (start + end) / 2.0, y

    def _crossings(self, y: float) -> list[float]:
        """Where the ring crosses the horizontal line at *y*."""
        return [x1 + (y - y1) * (x2 - x1) / (y2 - y1) for (x1, y1), (x2, y2) in self.edges if (y1 > y) != (y2 > y)]


def _owners(outlines: Sequence[_Outline]) -> dict[int, int]:
    """The exterior around each hole."""
    holes = [index for index, outline in enumerate(outlines) if outline.area > 0]
    exteriors = [index for index, outline in enumerate(outlines) if outline.area <= 0]
    if holes[:1] == [0] and not any(
        outlines[index].may_surround(outlines[0]) and outlines[index].surrounds(outlines[0]) for index in exteriors
    ):
        holes.remove(0)
        exteriors.append(0)
    owners = {}
    for index, candidates in _candidates(outlines, holes, exteriors):
        nested = sorted(candidates, key=lambda other: (abs(outlines[other].area), other))
        smaller = (other for other in nested[:-1] if outlines[other].surrounds(outlines[index]))
        owners[index] = next(smaller, nested[-1])
    return owners


def _candidates(
    outlines: Sequence[_Outline], holes: Sequence[int], exteriors: Sequence[int]
) -> Iterator[tuple[int, list[int]]]:
    """Each hole with the exteriors whose bounds are around it, from west to east, so that it meets only near ones."""
    upcoming = sorted(exteriors, key=lambda index: outlines[index].west, reverse=True)
    near: list[int] = []
    for hole in sorted(holes, key=lambda index: outlines[index].inner_x):
        while upcoming and outlines[upcoming[-1]].west <= outlines[hole].inner_x:
            near.append(upcoming.pop())
        near = [index for index in near if outlines[index].east >= outlines[hole].inner_x]
        candidates = [index for index in near if outlines[index].may_surround(outlines[hole])]
        if candidates:
            yield hole, candidates
