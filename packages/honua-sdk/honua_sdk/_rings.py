"""Group the flat ring list of a GeoServices polygon into parts with their holes."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from functools import cached_property
from typing import Any

Ring = Sequence[Sequence[Any]]
_Edge = tuple[float, float, float, float]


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
        self.vertices = [(float(vertex[0]), float(vertex[1])) for vertex in ring]

    @cached_property
    def edges(self) -> list[_Edge]:
        following = [*self.vertices[1:], *self.vertices[:1]]
        return [(*start, *end) for start, end in zip(self.vertices, following, strict=True)]

    @cached_property
    def area(self) -> float:
        """Positive when the ring runs counter-clockwise."""
        return sum(x1 * y2 - x2 * y1 for x1, y1, x2, y2 in self.edges) / 2.0

    @cached_property
    def bounds(self) -> _Edge:
        xs, ys = zip(*self.vertices, strict=True) if self.vertices else ((0.0,), (0.0,))
        return min(xs), min(ys), max(xs), max(ys)

    def surrounds(self, other: _Outline) -> bool:
        """Whether *other* lies in this ring, which it may touch."""
        west, south, east, north = self.bounds
        other_west, other_south, other_east, other_north = other.bounds
        if other_west < west or other_south < south or other_east > east or other_north > north:
            return False
        sides = (self._side_of(x, y) for x, y in other.vertices)
        return next((side for side in sides if side is not None), True)

    def _side_of(self, x: float, y: float) -> bool | None:
        """Whether the point is inside the ring, or ``None`` when it is on the ring itself."""
        is_inside = False
        for x1, y1, x2, y2 in self.edges:
            if (y1 > y and y2 > y) or (y1 < y and y2 < y):
                continue
            turn = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
            if turn == 0 and min(x1, x2) <= x <= max(x1, x2):
                return None
            if (y1 > y) != (y2 > y) and (turn > 0) == (y2 > y1):
                is_inside = not is_inside
        return is_inside


def _smallest_around(index: int, outlines: Sequence[_Outline], exteriors: Collection[int]) -> int | None:
    """The smallest of *exteriors* that surrounds the ring at *index*."""
    around = [other for other in exteriors if other != index and outlines[other].surrounds(outlines[index])]
    return min(around, key=lambda other: (abs(outlines[other].area), other), default=None)
