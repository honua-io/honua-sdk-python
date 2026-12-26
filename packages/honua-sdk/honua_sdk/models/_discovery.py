"""Server discovery / capability-advertisement model dataclasses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from honua_sdk._masked_printing import print_without_credentials

from ._helpers import _first_present, _optional_str
from ._protocols import (
    _capability_flags,
    _capability_names,
    _normalize_advertised_name,
    _normalized_surface_keys,
)


@print_without_credentials
@dataclass(frozen=True)
class ServiceSummary:
    """GeoServices catalog service summary."""

    name: str
    type: str | None = None
    url: str | None = None
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ServiceSummary":
        return cls(
            name=str(payload.get("name") or payload.get("serviceName") or ""),
            type=_optional_str(payload.get("type")),
            url=_optional_str(payload.get("url")),
            raw=dict(payload),
        )


def _server_version(report: Mapping[str, Any]) -> str | None:
    """Return the version that *report* gives for the server, at the top or under ``server``."""
    server = report.get("server")
    nested = server if isinstance(server, Mapping) else {}
    stated = (source.get(name) for source in (report, nested) for name in ("serverVersion", "server_version"))
    return next((str(version) for version in (*stated, report.get("version")) if version), None)


@print_without_credentials
@dataclass(frozen=True)
class DataPlaneCapabilities:
    """Data-plane capability discovery result."""

    server_version: str | None = None
    release_channel: str | None = None
    protocols: frozenset[str] = frozenset()
    features: Mapping[str, bool] = field(default_factory=dict)
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "DataPlaneCapabilities":
        features = _capability_flags(_first_present(payload, "features", "featureFlags"))
        compatibility = payload.get("compatibility")
        if isinstance(compatibility, Mapping):
            features = {**_capability_flags(compatibility.get("features")), **features}

        return cls(
            server_version=_server_version(payload),
            release_channel=_optional_str(_first_present(payload, "releaseChannel", "release_channel", "channel")),
            protocols=frozenset(_capability_names(_first_present(payload, "protocols", "dataProtocols", "surfaces"))),
            features=features,
            raw=dict(payload),
        )

    @classmethod
    def from_manifest(cls, payload: Mapping[str, Any]) -> "DataPlaneCapabilities":
        """Build :class:`DataPlaneCapabilities` from a ``/api/v1/capabilities/manifest`` payload."""
        raw_caps = payload.get("capabilities")
        protocols: list[str] = []
        features: dict[str, bool] = {}
        if isinstance(raw_caps, Sequence) and not isinstance(raw_caps, str):
            for entry in raw_caps:
                if isinstance(entry, str):
                    protocols.append(entry)
                elif isinstance(entry, Mapping):
                    key = entry.get("key") or entry.get("name") or entry.get("id")
                    enabled = all(bool(entry.get(state, True)) for state in ("supported", "enabled", "available"))
                    if isinstance(key, str) and key:
                        features[key] = enabled
                        if enabled:
                            protocols.append(key)
        synthesized: dict[str, Any] = dict(payload)
        if protocols and "protocols" not in synthesized:
            synthesized["protocols"] = protocols
        if features and "features" not in synthesized:
            synthesized["features"] = features
        return cls.from_dict(synthesized)

    def with_ogc_landing(self, ogc_landing: Mapping[str, Any] | None) -> "DataPlaneCapabilities":
        """Return a copy advertising ``ogc-features`` when *ogc_landing* is present."""
        if not ogc_landing:
            return self
        return DataPlaneCapabilities(
            server_version=self.server_version,
            release_channel=self.release_channel,
            protocols=frozenset((*self.protocols, "ogc-features")),
            features={**dict(self.features), "ogc-features": True},
            raw={**dict(self.raw), "ogc": dict(ogc_landing)},
        )

    @classmethod
    def from_discovery(
        cls,
        *,
        readiness: Mapping[str, Any],
        catalog: Mapping[str, Any],
    ) -> "DataPlaneCapabilities":
        protocols: set[str] = set(_capability_names(readiness.get("protocols")))
        services = catalog.get("services")
        if isinstance(services, Sequence) and not isinstance(services, str):
            protocols.add("geoservices")
            for service in services:
                if not isinstance(service, Mapping):
                    continue
                service_type = _optional_str(service.get("type"))
                if service_type is not None:
                    protocols.add(_normalize_advertised_name(service_type))

        return cls(
            server_version=_server_version(readiness),
            release_channel=_optional_str(_first_present(readiness, "releaseChannel", "release_channel", "channel")),
            protocols=frozenset(protocols),
            features={
                "readiness": bool(readiness),
                "service-catalog": isinstance(services, Sequence) and not isinstance(services, str),
            },
            raw={"readiness": dict(readiness), "catalog": dict(catalog)},
        )

    def supports(self, capability: str) -> bool:
        """Return whether a named protocol or feature is advertised."""
        keys = _normalized_surface_keys(capability)
        if any(self.features.get(key) is False for key in keys):
            return False
        return any(key in self.protocols or bool(self.features.get(key, False)) for key in keys)
