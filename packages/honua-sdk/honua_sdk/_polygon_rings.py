"""Group the flat list of rings in a GeoServices REST polygon into polygons with their holes."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from functools import cached_property
from itertools import pairwise
from math import hypot
from typing import Any

Ring = Sequence[Sequence[Any]]
_Vertex = tuple[float, float]
_Edge = tuple[_Vertex, _Vertex]

_MAX_BANDS = 1024
_SCANLINE_SHARES = (0.19, 0.37, 0.53, 0.71, 0.89)
#: How far outside a ring a vertex may lie because of rounding or reprojection, as a share of the size of the ring.
_ROUNDING_SHARE = 1e-4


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

    A ring inside an exterior is a hole of it, and a ring inside a hole is an exterior
    again. The direction of these rings does not matter, because not every service and
    caller keeps to clockwise exteriors. Of two rings that cross, the smaller one is a hole
    only if it runs the other way. Empty rings are left out.
    """
    if len(rings) == 1:
        return [list(rings)]
    outlines = [_Outline(ring) for ring in rings if len(ring) > 0]
    around = _larger_rings_around(outlines)
    exteriors = {index for index, larger in enumerate(around) if len(larger) % 2 == 0}
    parts = {index: [outlines[index].ring] for index in sorted(exteriors)}
    for index, larger in enumerate(around):
        if index not in exteriors:
            smallest = min(exteriors.intersection(larger), key=lambda exterior: outlines[exterior].area, default=index)
            parts.setdefault(smallest, []).append(outlines[index].ring)
    return list(parts.values())


def _larger_rings_around(outlines: Sequence[_Outline]) -> list[list[int]]:
    """Return for each outline the indexes of the larger ones that it lies in."""
    around: list[list[int]] = [[] for _ in outlines]
    reachable: list[int] = []
    for index in sorted(range(len(outlines)), key=lambda index: outlines[index].west):
        outline = outlines[index]
        reachable = [other for other in reachable if outlines[other].east >= outline.west]
        for other in reachable:
            if outlines[other].holds(outline):
                around[index].append(other)
            elif outline.holds(outlines[other]):
                around[other].append(index)
        reachable.append(index)
    return around


def _pairs(values: Sequence[float]) -> Iterator[tuple[float, float]]:
    return zip(values[::2], values[1::2], strict=False)


def _distance(x: float, y: float, edge: _Edge) -> float:
    (x1, y1), (x2, y2) = edge
    length = (x2 - x1) ** 2 + (y2 - y1) ** 2
    share = 0.0 if length == 0 else max(0.0, min(1.0, ((x - x1) * (x2 - x1) + (y - y1) * (y2 - y1)) / length))
    return hypot(x - x1 - share * (x2 - x1), y - y1 - share * (y2 - y1))


class _Outline:
    """A ring with its box, and with its edges by height once a point is looked up."""

    def __init__(self, ring: Ring) -> None:
        self.ring = ring
        self.vertices = [(float(vertex[0]), float(vertex[1])) for vertex in ring]
        signed_area = ring_signed_area(ring)
        self.area, self.is_clockwise = abs(signed_area), signed_area < 0
        xs, ys = [x for x, _ in self.vertices], [y for _, y in self.vertices]
        self.west, self.east, self.south, self.north = min(xs), max(xs), min(ys), max(ys)
        self._bands: list[list[_Edge]] = []

    def holds(self, inner: _Outline) -> bool:
        """Whether *inner* is smaller and lies in this ring, where it may touch the ring.

        A rounded vertex of *inner* may lie just outside, so a point well inside it decides,
        and two rings of the same direction that cross are separate parts.
        """
        if self.area <= inner.area or self.south > inner.north or self.north < inner.south:
            return False
        x, y = inner.point_within
        if not self.south <= y <= self.north:
            return False
        if not self._covers(x, y):
            return False
        return self.is_clockwise != inner.is_clockwise or not self._is_left_by(inner)

    def _covers(self, x: float, y: float) -> bool:
        return sum(crossing < x for crossing in self._crossings_at(y)) % 2 == 1

    def _is_left_by(self, inner: _Outline) -> bool:
        """Whether *inner* reaches outside this ring by more than rounding explains."""
        margin = _ROUNDING_SHARE * max(self.east - self.west, self.north - self.south)
        return any(
            not self._covers(x, y) and not self._is_near(x, y, margin)
            for edge in inner.edges
            for x, y in self._middles_of_pieces(edge)
        )

    def _middles_of_pieces(self, edge: _Edge) -> Iterator[_Vertex]:
        """Yield a point of each piece that this ring cuts *edge* into."""
        (x1, y1), (x2, y2) = edge
        cuts = {0.0, 1.0}
        for (x3, y3), (x4, y4) in self._edges_between(*sorted((y1, y2))):
            slope = (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3)
            if slope != 0:
                along = ((x3 - x1) * (y4 - y3) - (y3 - y1) * (x4 - x3)) / slope
                across = ((x3 - x1) * (y2 - y1) - (y3 - y1) * (x2 - x1)) / slope
                if 0 < along < 1 and 0 <= across <= 1:
                    cuts.add(along)
        for start, end in pairwise(sorted(cuts)):
            middle = (start + end) / 2
            yield x1 + middle * (x2 - x1), y1 + middle * (y2 - y1)

    def _is_near(self, x: float, y: float, margin: float) -> bool:
        return any(_distance(x, y, edge) <= margin for edge in self._edges_between(y - margin, y + margin))

    @cached_property
    def point_within(self) -> _Vertex:
        """A point well inside the ring, so that rounded vertices on another ring do not decide."""
        height = self.north - self.south
        spans = [
            (right - left, (left + right) / 2, y)
            for y in (self.south + height * share for share in _SCANLINE_SHARES)
            for left, right in _pairs(sorted(self._crossings_at(y)))
        ]
        _, x, y = max(spans, default=(0.0, *self.vertices[0]))
        return x, y

    def _crossings_at(self, y: float) -> list[float]:
        """Return where the ring crosses the height *y*."""
        return [
            x1 + (y - y1) / (y2 - y1) * (x2 - x1) for (x1, y1), (x2, y2) in self._edges_at(y) if (y1 > y) != (y2 > y)
        ]

    @cached_property
    def edges(self) -> list[_Edge]:
        return list(zip(self.vertices, self.vertices[1:] + self.vertices[:1], strict=True))

    def _edges_between(self, south: float, north: float) -> Iterator[_Edge]:
        self._edges_at(south)
        for band in self._bands[self._band_of(south) : self._band_of(north) + 1]:
            yield from band

    def _edges_at(self, y: float) -> list[_Edge]:
        if not self._bands:
            self._bands = [[] for _ in range(min(_MAX_BANDS, len(self.vertices)))]
            for start, end in self.edges:
                first, last = sorted((self._band_of(start[1]), self._band_of(end[1])))
                for band in self._bands[first : last + 1]:
                    band.append((start, end))
        return self._bands[self._band_of(y)]

    def _band_of(self, y: float) -> int:
        height = self.north - self.south
        position = (y - self.south) / height if height > 0 else 0.0
        return max(0, min(int(position * len(self._bands)), len(self._bands) - 1))


__all__ = ["polygon_parts", "ring_signed_area"]
