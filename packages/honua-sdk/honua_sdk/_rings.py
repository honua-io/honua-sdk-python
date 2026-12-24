"""Group the flat ring list of a GeoServices polygon into parts with their holes."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

Ring = Sequence[Sequence[Any]]


def group_rings(rings: Sequence[Ring]) -> list[list[Ring]]:
    """Return one ``[exterior, *holes]`` list for each part, in the order of the exteriors.

    An exterior runs clockwise and a hole counter-clockwise, and a hole may come before or after its exterior. A hole
    belongs to the smallest exterior around it. The first ring, and a hole that lies in no exterior, are exteriors,
    because some servers write their rings the other way round.
    """
    parts = {index: [ring] for index, ring in enumerate(rings) if index == 0 or _signed_area(ring) <= 0}
    exteriors = {index: part[0] for index, part in parts.items()}
    for index, ring in enumerate(rings):
        if index in exteriors:
            continue
        around = [candidate for candidate, exterior in exteriors.items() if _is_inside(ring, exterior)]
        owner = min(around, key=lambda candidate: abs(_signed_area(exteriors[candidate])), default=index)
        parts.setdefault(owner, []).append(ring)
    return [parts[index] for index in sorted(parts)]


def _signed_area(ring: Ring) -> float:
    """The area of *ring*, positive when it runs counter-clockwise."""
    edges = zip(ring, [*ring[1:], *ring[:1]], strict=True)
    return sum(float(a[0]) * float(b[1]) - float(b[0]) * float(a[1]) for a, b in edges) / 2.0


def _is_inside(hole: Ring, exterior: Ring) -> bool:
    """Whether *hole* lies in *exterior*, which it may touch."""
    for vertex in hole:
        side = _side_of(float(vertex[0]), float(vertex[1]), exterior)
        if side is not None:
            return side
    return True


def _side_of(x: float, y: float, ring: Ring) -> bool | None:
    """Whether the point is inside *ring*, or ``None`` when it is on the ring itself."""
    is_inside = False
    for start, end in zip(ring, [*ring[1:], *ring[:1]], strict=True):
        x1, y1, x2, y2 = float(start[0]), float(start[1]), float(end[0]), float(end[1])
        turn = (x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)
        if turn == 0 and min(x1, x2) <= x <= max(x1, x2) and min(y1, y2) <= y <= max(y1, y2):
            return None
        if (y1 > y) != (y2 > y) and (turn > 0) == (y2 > y1):
            is_inside = not is_inside
    return is_inside
