"""Group the flat list of rings in a GeoServices REST polygon into polygons with their holes."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from functools import cached_property
from itertools import pairwise
from math import hypot, isclose, isfinite
from typing import Any

Ring = Sequence[Sequence[Any]]
_Vertex = tuple[float, float]
_Edge = tuple[_Vertex, _Vertex]

_MAX_BANDS = 1024
_SCANLINE_SHARES = (0.19, 0.37, 0.53, 0.71, 0.89)
#: How far outside a ring a vertex may lie because of rounding or reprojection, as a share of the size of the ring.
_ROUNDING_SHARE = 1e-4
#: How much the areas of an island and of the hole that it fills may differ because of rounding, as a share of them.
_SAME_AREA_SHARE = 1e-9


def signed_area(ring: Ring) -> float:
    """The area of *ring*, positive when it runs counter-clockwise."""
    if not ring:
        return 0.0
    west, south = float(ring[0][0]), float(ring[0][1])
    points = [(float(vertex[0]) - west, float(vertex[1]) - south) for vertex in ring]
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in pairwise([*points, points[0]])) / 2.0


def group_rings(rings: Sequence[Ring]) -> list[list[Ring]]:
    """Return one list per polygon: its exterior ring, then its holes.

    A ring inside an exterior is a hole of it, and a ring inside a hole is an exterior
    again. The direction of these rings does not matter, because not every service and
    caller keeps to clockwise exteriors. It matters only for a ring that runs like the
    exterior around it, and that has its own hole or fills a hole of that exterior: such a
    ring is a part. Of two rings that cross, the smaller one is a hole only if it runs the
    other way. A hole in the area that two exteriors share goes to one that runs the other
    way, and first to the one before it. Empty rings are left out.
    """
    if len(rings) == 1:
        return [list(rings)] if len(rings[0]) > 0 else []
    outlines = [_Outline(ring) for ring in rings if len(ring) > 0]
    nesting = _Nesting(outlines)
    around = [nesting.directly_around(index) for index in range(len(outlines))]
    parts_by_direction = nesting.parts_by_direction(around)
    exterior_of: dict[int, int] = {}
    for index in sorted(range(len(outlines)), key=lambda index: outlines[index].area, reverse=True):
        outer = around[index]
        is_hole = outer is not None and exterior_of[outer] == outer and index not in parts_by_direction
        exterior_of[index] = outer if outer is not None and is_hole else index
    parts = {index: [outlines[index].ring] for index in range(len(outlines)) if exterior_of[index] == index}
    for index in range(len(outlines)):
        if exterior_of[index] != index:
            parts[exterior_of[index]].append(outlines[index].ring)
    return list(parts.values())


class _Nesting:
    """Which of the *outlines* lies in which larger ones."""

    def __init__(self, outlines: Sequence[_Outline]) -> None:
        self._outlines = outlines
        self._around: list[list[int]] = [[] for _ in outlines]
        self._crosses: dict[tuple[int, int], bool] = {}
        reachable: list[int] = []
        for index in sorted(range(len(outlines)), key=lambda index: outlines[index].west):
            reachable = [other for other in reachable if outlines[other].east >= outlines[index].west]
            for other in reachable:
                smaller, larger = sorted((index, other), key=lambda each: outlines[each].area)
                if outlines[larger].surrounds(outlines[smaller]) and (
                    self.are_opposite(smaller, larger) or not self._leaves(smaller, larger)
                ):
                    self._around[smaller].append(larger)
            reachable.append(index)

    def directly_around(self, index: int) -> int | None:
        """Return the ring that decides what the ring at *index* is, or ``None`` when it lies in no other."""
        outwards = sorted(self._around[index], key=lambda other: self._outlines[other].area)
        if all(self._lies_whole_in(inner, outer) for inner, outer in pairwise(outwards)):
            return next(iter(outwards), None)
        candidates = [other for other in outwards if self.are_opposite(index, other)] or outwards
        further_out = {
            outer for other in candidates for outer in self._around[other] if self._lies_whole_in(other, outer)
        }
        return min(
            (other for other in candidates if other not in further_out),
            key=lambda other: (
                self._leaves(index, other),
                index - other if other < index else len(self._outlines) + other,
            ),
        )

    def parts_by_direction(self, around: Sequence[int | None]) -> set[int]:
        """Return the rings that run like the one *around* them and that hold or fill a ring of the other direction."""
        nested = {index: outer for index, outer in enumerate(around) if outer is not None}
        holes = {index: outer for index, outer in nested.items() if self.are_opposite(index, outer)}
        with_a_hole = set(holes.values())
        areas_of_holes: dict[tuple[float, ...], list[float]] = {}
        for index in holes:
            areas_of_holes.setdefault(self._outlines[index].box, []).append(self._outlines[index].area)
        return {
            index
            for index in nested.keys() - holes.keys()
            if index in with_a_hole
            or any(
                isclose(self._outlines[index].area, area, rel_tol=_SAME_AREA_SHARE)
                for area in areas_of_holes.get(self._outlines[index].box, ())
            )
        }

    def are_opposite(self, one: int, other: int) -> bool:
        return self._outlines[one].is_clockwise != self._outlines[other].is_clockwise

    def _lies_whole_in(self, inner: int, outer: int) -> bool:
        return outer in self._around[inner] and not self._leaves(inner, outer)

    def _leaves(self, inner: int, outer: int) -> bool:
        if (inner, outer) not in self._crosses:
            self._crosses[inner, outer] = self._outlines[outer].is_left_by(self._outlines[inner])
        return self._crosses[inner, outer]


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
        if not all(isfinite(x) and isfinite(y) for x, y in self.vertices):
            raise ValueError("Ring coordinates must be finite numbers.")
        area = signed_area(ring)
        if not isfinite(area):
            raise ValueError("Ring area overflows floating-point range.")
        self.area, self.is_clockwise = abs(area), area < 0
        xs, ys = [x for x, _ in self.vertices], [y for _, y in self.vertices]
        self.west, self.east, self.south, self.north = min(xs), max(xs), min(ys), max(ys)
        if not (isfinite(self.east - self.west) and isfinite(self.north - self.south)):
            raise ValueError("Ring extent overflows floating-point range.")
        self.box = (self.west, self.south, self.east, self.north)
        self._bands: list[list[_Edge]] = []

    def surrounds(self, inner: _Outline) -> bool:
        """Whether *inner* is smaller and mostly within this ring.

        A rounded vertex of *inner* may lie just outside, so a point well inside it decides.
        """
        if self.area <= inner.area * (1 + _SAME_AREA_SHARE) or self.south > inner.north or self.north < inner.south:
            return False
        x, y = inner.point_within
        return self.south <= y <= self.north and self._covers(x, y)

    def _covers(self, x: float, y: float) -> bool:
        return sum(crossing < x for crossing in self._crossings_at(y)) % 2 == 1

    def is_left_by(self, inner: _Outline) -> bool:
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


__all__ = ["Ring", "group_rings", "signed_area"]
