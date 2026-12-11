"""Executing live cases for every cataloged public SDK protocol operation.

Each :class:`SurfaceCase` binds one cataloged ``(surface, operation)`` to a runner that
calls the public SDK operation against the seeded candidate and asserts the response
against the seeded data. Capability keys come from the catalog, so a case can never
certify an operation under a different capability than the SDK factory declares.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from honua_sdk import HonuaClient
    from scripts._conformance import ConformanceTarget, FixtureBundle
    from scripts._conformance_catalog import CatalogedOperation

Runner = Callable[["HonuaClient", "ConformanceTarget", "FixtureBundle"], dict[str, Any]]

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SEED_BBOX = (-122.5, 37.7, -122.35, 37.84)
SEED_POINT = {"x": -122.49, "y": 37.71, "spatialReference": {"wkid": 4326}}


@dataclass(frozen=True)
class SurfaceCase:
    """One executing certification case for one cataloged operation."""

    name: str
    surface: str
    operation: str
    facets: tuple[str, ...]
    fixture: str
    sdk_method: str
    request_path: str
    runner: Runner


#: ``(surface, operation, runner, sdk_method, request_path)``, optionally followed by a fixture name.
CaseSpec = tuple[Any, ...]
_KINDS: dict[str, tuple[tuple[str, ...], str]] = {
    "metadata": (("positive", "metadata"), "feature_describe_service"),
    "media": (("positive", "media-schema"), "tile_get_tile"),
}


def build_cases(kind: str, specs: Iterable[CaseSpec]) -> tuple[SurfaceCase, ...]:
    """Build cases of one kind: ``metadata`` documents or ``media`` payloads."""
    facets, default_fixture = _KINDS[kind]
    built = []
    for surface, operation, runner, sdk_method, path, *fixture in specs:
        name = f"{surface}_{operation}".replace("-", "_")
        built.append(SurfaceCase(name, surface, operation, facets, fixture[0] if fixture else default_fixture,
                                 sdk_method, path, runner))
    return tuple(built)


def require(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def mapping(value: object, message: str) -> Mapping[str, Any]:
    require(isinstance(value, Mapping), message)
    assert isinstance(value, Mapping)
    return value


def items(value: object, message: str) -> list[Any]:
    require(isinstance(value, list) and value, message)
    assert isinstance(value, list)
    return value


def require_png(content: object, message: str) -> int:
    require(isinstance(content, (bytes, bytearray)) and bytes(content[:8]) == PNG_SIGNATURE, message)
    assert isinstance(content, (bytes, bytearray))
    return len(content)


def surface_cases() -> tuple[SurfaceCase, ...]:
    """Every surface case, in catalog order of the modules that define them."""
    from scripts import (
        _conformance_cases_geoservices,
        _conformance_cases_imagery,
        _conformance_cases_ogc,
        _conformance_cases_ows,
        _conformance_cases_platform,
        _conformance_cases_sync,
        _conformance_cases_writes,
    )

    return (
        *_conformance_cases_platform.CASES,
        *_conformance_cases_geoservices.CASES,
        *_conformance_cases_imagery.CASES,
        *_conformance_cases_ogc.CASES,
        *_conformance_cases_ows.CASES,
        *_conformance_cases_sync.CASES,
        *_conformance_cases_writes.CASES,
    )


def surface_certification(
    catalog: Mapping[tuple[str, str], CatalogedOperation],
) -> dict[str, tuple[str, str, str, list[str]]]:
    """Certification rows for every surface case, keyed by case name, capability from the catalog."""
    rows: dict[str, tuple[str, str, str, list[str]]] = {}
    for case in surface_cases():
        operation = catalog.get((case.surface, case.operation))
        if operation is None:
            raise ValueError(f"surface case {case.name} targets uncataloged {case.surface}/{case.operation}")
        if case.name in rows:
            raise ValueError(f"duplicate surface case name {case.name}")
        rows[case.name] = (operation.capability_key, case.surface, case.operation, list(case.facets))
    return rows
