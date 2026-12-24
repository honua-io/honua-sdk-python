"""A spatial filter selects the rows over HTTP and over gRPC that PostGIS selects for the same area."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from honua_sdk import HonuaClient
from live_layers import GEOSERVICES, GRPC, SCRATCH_LAYER, client_options, open_layer, with_both_clients
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

_POINTS = {
    "west of the antimeridian": (175.0, -5.0),
    "east of the antimeridian": (-175.0, -5.0),
    "between": (15.0, 5.0),
    "left": (1.0, 1.0),
    "hole of left": (5.0, 5.0),
    "right": (21.0, 1.0),
    "hole of right": (25.0, 5.0),
}

_DOCKER = shutil.which("docker") or "docker"
_SELECTION = """
SELECT objectid FROM honua.features
WHERE attributes->>'name' LIKE :'marker'
  AND ST_Intersects(geometry, ST_SetSRID(ST_GeomFromGeoJSON(:'area'), 4326));
"""


def _square(west: float, south: float, size: float) -> list[list[float]]:
    """A clockwise ring."""
    return [[west, south], [west, south + size], [west + size, south + size], [west + size, south], [west, south]]


_LEFT, _RIGHT = _square(0, 0, 10), _square(20, 0, 10)
_HOLE_OF_LEFT, _HOLE_OF_RIGHT = _square(4, 4, 2)[::-1], _square(24, 4, 2)[::-1]
_TWO_PARTS = [[_LEFT, _HOLE_OF_LEFT], [_RIGHT, _HOLE_OF_RIGHT]]
_AROUND_THE_ANTIMERIDIAN = [[_square(170, -10, 10)], [_square(-180, -10, 10)]]
_DEGREES = {"wkid": 4326}

_FILTERS = {
    "box across the antimeridian": ({"bbox": (170, -10, -170, 0)}, _AROUND_THE_ANTIMERIDIAN),
    "envelope across the antimeridian": (
        {
            "spatial_filter": {
                "geometry": {"xmin": 170, "ymin": -10, "xmax": -170, "ymax": 0, "spatialReference": _DEGREES}
            }
        },
        _AROUND_THE_ANTIMERIDIAN,
    ),
    "rings of two parts, holes last": (
        {
            "spatial_filter": {
                "geometry": {
                    "rings": [_LEFT, _RIGHT, _HOLE_OF_LEFT, _HOLE_OF_RIGHT],
                    "spatialReference": _DEGREES,
                }
            }
        },
        _TWO_PARTS,
    ),
    "holes that go round like their parts": (
        {
            "spatial_filter": {
                "geometry": {
                    "rings": [_LEFT, _RIGHT, _HOLE_OF_LEFT[::-1], _HOLE_OF_RIGHT[::-1]],
                    "spatialReference": _DEGREES,
                }
            }
        },
        _TWO_PARTS,
    ),
    "GeoJSON of two parts": (
        {
            "spatial_filter": {
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [[ring[::-1] for ring in part] for part in _TWO_PARTS],
                }
            }
        },
        _TWO_PARTS,
    ),
}
_SELECTED = {
    "box across the antimeridian": {"west of the antimeridian", "east of the antimeridian"},
    "envelope across the antimeridian": {"west of the antimeridian", "east of the antimeridian"},
    "rings of two parts, holes last": {"left", "right"},
    "holes that go round like their parts": {"left", "right"},
    "GeoJSON of two parts": {"left", "right"},
}


@dataclass(frozen=True, slots=True)
class _Points:
    """The rows of this suite, by the name of the place where each of them is."""

    target: ConformanceTarget
    marker: str
    ids: dict[str, int]

    def places(self, ids: Iterable[int]) -> set[str]:
        selected = set(ids)
        return {place for place, object_id in self.ids.items() if object_id in selected}

    def selected_by_sql(self, container: str, area: Any) -> set[str]:
        """Ask the database of the server for the rows in *area*."""
        polygon = json.dumps({"type": "MultiPolygon", "coordinates": area})
        psql = ["psql", "-U", "postgres", "-d", "honua_compat", "-tA", "-v", f"marker={self.marker}%", "-v", f"area={polygon}"]
        answer = subprocess.run(  # noqa: S603 -- a fixed command against the test database
            [_DOCKER, "exec", "-i", container, *psql],
            input=_SELECTION, check=True, capture_output=True, text=True, timeout=60,
        )
        return self.places(int(line) for line in answer.stdout.split())


@pytest.fixture(scope="module")
def points(conformance_target: ConformanceTarget) -> Iterator[_Points]:
    marker = f"sdk-area-{uuid.uuid4().hex}"
    adds = [
        {"attributes": {"name": f"{marker} {place}", "status": "active"}, "geometry": {"x": x, "y": y}}
        for place, (x, y) in _POINTS.items()
    ]
    with HonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client:
        layer = open_layer(client, GEOSERVICES, SCRATCH_LAYER)
        added = layer.apply_edits(adds=adds)
        assert added.all_succeeded, added
        ids = dict(zip(_POINTS, (int(item.object_id) for item in added.add_results), strict=True))
        yield _Points(conformance_target, marker, ids)
        assert layer.apply_edits(deletes=list(ids.values())).all_succeeded


@pytest.mark.parametrize("method", ["query", "stream"])
@pytest.mark.parametrize("name", _FILTERS)
def test_a_filter_selects_the_same_rows_over_each_transport_as_in_the_database(
    points: _Points, name: str, method: str
) -> None:
    filters, area = _FILTERS[name]

    def read(protocol: str) -> list[set[str]]:
        answers = with_both_clients(
            points.target,
            lambda client: getattr(open_layer(client, protocol, SCRATCH_LAYER), method)(
                where=f"name LIKE '{points.marker}%'", **filters
            ),
        )
        rows = [getattr(answer, "features", answer) for answer in answers]
        return [points.places(int(row.id) for row in answer) for answer in rows]

    assert read(GEOSERVICES) == [_SELECTED[name]] * 2
    assert read(GRPC) == [_SELECTED[name]] * 2
    if container := os.environ.get("HONUA_DATABASE_CONTAINER"):
        assert points.selected_by_sql(container, area) == _SELECTED[name]
