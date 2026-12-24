"""Shared serialization and version helpers for Honua Admin models."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import MISSING, fields
from typing import Any

_MIN_VERSION_COMPONENTS = 3

# Derived, not chosen: release/sdk-capability-baseline.json declares
# ``minimumServerVersion: first-release`` (every required capability ships in the first
# honua-server release), and honua-release docs/SDK-SERVER-BASELINE-RULE.md maps a
# first-release baseline to ``2026.1.0-0``, the least SemVer identity of the first
# release line. Honua Server versions are ``<year>.<release>.<patch>`` SemVer triples
# (2026.1.1); the major tracks the year, not compatibility, so the control-plane API
# major carries the breaking-change signal. Builds that predate the server's version
# identity report ``1.0.0+<sha>`` and fall below the floor.
# tests/admin/test_server_floor_baseline.py fails when this and the baseline disagree;
# the JS and .NET SDKs carry the same value.
MINIMUM_SUPPORTED_SERVER_VERSION = "2026.1.0-0"
MINIMUM_SUPPORTED_CONTROL_PLANE_API_MAJOR = 1
MINIMUM_SUPPORTED_CONTROL_PLANE_BASE_PATH = "/api/v1/admin"
MINIMUM_SUPPORTED_SERVER_RELEASE_CHANNEL = "preview"

_RELEASE_CHANNEL_ORDER = {
    "nightly": 0,
    "dev": 1,
    "alpha": 2,
    "preview": 3,
    "beta": 4,
    "rc": 5,
    "stable": 6,
    "lts": 7,
}

_VERSION_COMPONENT_PATTERN = re.compile(r"\d+")


def _to_snake(name: str) -> str:
    """Convert camelCase to snake_case."""
    s1 = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s1).lower()


def _to_camel(name: str) -> str:
    """Convert snake_case to camelCase."""
    parts = name.split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def _snake_keys(d: dict[str, Any]) -> dict[str, Any]:
    """Convert top-level dict keys from camelCase to snake_case."""
    return {_to_snake(k): v for k, v in d.items()}


def _camel_keys(d: dict[str, Any]) -> dict[str, Any]:
    """Convert top-level dict keys from snake_case to camelCase."""
    return {_to_camel(k): v for k, v in d.items()}


def _extract_fields(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    """Extract only the fields that exist on *cls* from a snake-cased dict.

    A nullable field that the server left out of the object is ``None``, unless
    the object has no field of the model at all. A null in place of a
    list or an object is the empty one that the model starts with.
    """
    model_fields = fields(cls)
    describes_model = any(item.name in data for item in model_fields)
    extracted: dict[str, Any] = {}
    for item in model_fields:
        value = data.get(item.name)
        if value is None and item.default_factory is not MISSING:
            continue
        if value is None and item.name in data and str(item.type).startswith("list["):
            value = []
        was_left_out = describes_model and item.default is MISSING and "None" in str(item.type)
        if item.name in data or was_left_out:
            extracted[item.name] = value
    return extracted


def _to_dict_value(value: Any) -> Any:
    """Convert nested SDK models to API dictionaries."""
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, list):
        return [_to_dict_value(item) for item in value]
    if isinstance(value, dict):
        return {k: _to_dict_value(v) for k, v in value.items()}
    return value


def _dataclass_to_camel_dict(instance: Any) -> dict[str, Any]:
    """Serialise dataclass fields to a camelCase API dictionary."""
    d: dict[str, Any] = {}
    for f in fields(instance):
        val = getattr(instance, f.name)
        if val is not None:
            d[_to_camel(f.name)] = _to_dict_value(val)
    return d


def _model_list(cls: Any, values: Any) -> list[Any]:
    """Parse a list of nested dict payloads into model instances."""
    if not isinstance(values, list):
        return []
    return [cls.from_dict(item) if isinstance(item, dict) else item for item in values]


def _parse_version_components(version: str | None) -> tuple[int, int, int] | None:
    """Parse a coarse version tuple from semver- or calver-like version strings."""
    if not version:
        return None
    parts = [int(part) for part in _VERSION_COMPONENT_PATTERN.findall(version)]
    if len(parts) < _MIN_VERSION_COMPONENTS:
        return None
    return (parts[0], parts[1], parts[2])


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    return tuple(str(item) for item in value) if isinstance(value, list | tuple) else ()


def _as_int_tuple(value: Any) -> tuple[int, ...]:
    return tuple(int(item) for item in value) if isinstance(value, list | tuple) else ()
