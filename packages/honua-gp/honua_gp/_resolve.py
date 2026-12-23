"""Resolve workspace paths into Honua-friendly source identifiers.

Real customer scripts pass paths like ``r"C:\\GIS\\parcels.gdb\\Parcels"``,
``"in_memory\\layer1"``, ArcSDE connection strings, or
``env.workspace``-relative names. The shim cannot magically know what
the corresponding Honua resource ID is, so we provide:

* A documented ``HONUA_GP_PATH_MAP`` env-var override (JSON object).
* A ``honua://`` URI shape that maps directly to a ``SourceLocator``.
* Pass-through for plain identifiers (treated as service-relative names).

``resolve`` classifies a path and returns the input string when it cannot.
``locate_layer`` and ``confirm_layer`` turn the result into a service and layer
id, and raise when the server does not list the layer the script names.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

from honua_sdk.errors import HonuaError

from ._errors import HonuaGpConfigurationError, HonuaGpResolveError
from ._output_artifact import OUTPUT_SOURCE_PREFIX
from ._session import HonuaSession, LayerAlias, ServiceLayers, connected_address, get_session, server_key

_HONUA_URI = re.compile(r"^honua://(?P<rest>.+)$")
_WINDOWS_ABSOLUTE = re.compile(r"^[A-Za-z]:[\\/]")
_GDB_RE = re.compile(r"\.gdb([\\/]|$)", re.IGNORECASE)
_SDE_RE = re.compile(r"\.sde([\\/]|$)", re.IGNORECASE)
_FEATURE_SERVER_LAYER_RE = re.compile(
    r"(?:^|/)rest/services/(?P<service>.+?)/FeatureServer/(?P<layer>\d+)/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_IN_MEMORY_PREFIXES = ("in_memory", "memory", "in_memory\\", "in_memory/")


@dataclass(frozen=True)
class ResolvedSource:
    """Resolved workspace path."""

    source: str
    kind: str  # "honua-uri" | "in-memory" | "workspace-relative" | "absolute" | "alias"
    workspace: str | None = None
    layer: str | None = None
    raw: str | None = None
    server_url: str | None = None
    """Server root (everything before ``rest/services``) of an absolute
    FeatureServer URL, or of a layer made from one; ``None`` otherwise."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "kind": self.kind,
            "workspace": self.workspace,
            "layer": self.layer,
            "raw": self.raw,
            "server_url": self.server_url,
        }


def _path_map() -> dict[str, str]:
    raw = os.environ.get("HONUA_GP_PATH_MAP")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HonuaGpConfigurationError(f"HONUA_GP_PATH_MAP is not valid JSON: {exc}.") from exc
    if not isinstance(parsed, dict) or not all(isinstance(value, str) for value in parsed.values()):
        raise HonuaGpConfigurationError(
            "HONUA_GP_PATH_MAP must be a JSON object that maps each path to a honua:// source string."
        )
    return parsed


def _resolve_feature_server_path(path: str, raw: str) -> ResolvedSource | None:
    feature_layer = _FEATURE_SERVER_LAYER_RE.search(path)
    if feature_layer is None:
        return None
    service = unquote(feature_layer.group("service").strip("/"))
    if "/" in service:
        # The SDK addresses a service as ONE escaped path segment, so a
        # foldered id would reach the server as ``folder%2Fname`` and 404.
        raise HonuaGpResolveError(
            raw,
            hint=(
                "Foldered GeoServices REST services (rest/services/<folder>/<service>/FeatureServer) "
                "are not addressable through honua_gp; map this URL to "
                "honua://services/<service>/<layer> with HONUA_GP_PATH_MAP."
            ),
        )
    layer = feature_layer.group("layer")
    prefix = path[: feature_layer.start()]
    split = urlsplit(prefix)
    server_url = prefix.rstrip("/") if split.scheme and split.netloc else None
    return ResolvedSource(
        source=f"honua://services/{service}/{layer}",
        kind="honua-uri",
        layer=layer,
        raw=raw,
        server_url=server_url,
    )


def _resolve_filesystem_or_relative(path: str, raw: str, session: HonuaSession) -> ResolvedSource:
    # 5. in_memory / memory layer.
    lowered = path.lower()
    if lowered.startswith(_IN_MEMORY_PREFIXES):
        tail = path.rsplit("/", maxsplit=1)[-1].rsplit("\\", maxsplit=1)[-1]
        return ResolvedSource(source=f"in_memory:{tail}", kind="in-memory", raw=raw)

    # 6. Absolute Windows / POSIX path.
    if _WINDOWS_ABSOLUTE.match(path) or path.startswith("/") or path.startswith("\\\\"):
        normalized = path.replace("\\", "/")
        layer = normalized.rsplit("/", 1)[-1]
        workspace_match = _GDB_RE.search(normalized) or _SDE_RE.search(normalized)
        workspace = None
        if workspace_match is not None:
            workspace_end = workspace_match.end(0)
            workspace = normalized[: workspace_end - 1].rsplit("/", 1)[-1]
        return ResolvedSource(
            source=layer,
            kind="absolute",
            workspace=workspace or session.workspace,
            layer=layer,
            raw=raw,
        )

    # 7. Fall back to workspace-relative name.
    return ResolvedSource(
        source=path,
        kind="workspace-relative",
        workspace=session.workspace,
        layer=path,
        raw=raw,
    )


def resolve(path: Any, *, session: HonuaSession | None = None) -> ResolvedSource:
    """Resolve a workspace path / layer-name into a Honua source string."""

    if path is None:
        raise HonuaGpResolveError("None", hint="Path / layer name must not be None.")

    session = session or get_session()
    if not isinstance(path, str):
        return ResolvedSource(source=str(path), kind="passthrough", raw=str(path))

    raw = path

    # 1. Alias registered via MakeFeatureLayer / MakeTableView.
    alias = session.get_layer(path)
    if alias is not None:
        return ResolvedSource(
            source=alias.source,
            kind="alias",
            workspace=alias.workspace,
            layer=alias.name,
            raw=raw,
            server_url=alias.server_url,
        )

    # A GP output name whose job never succeeded has no binding; falling
    # through would look it up in the workspace.
    unbound_reason = session.unbound_output_reason(path)
    if unbound_reason is not None:
        raise HonuaGpResolveError(raw, hint=unbound_reason)

    # 2. Explicit honua:// URI.
    if _HONUA_URI.match(path) is not None:
        return ResolvedSource(source=path, kind="honua-uri", raw=raw)

    # 3. HONUA_GP_PATH_MAP override.
    overrides = _path_map()
    if path in overrides:
        return ResolvedSource(source=overrides[path], kind="honua-uri", raw=raw)

    # 4. GeoServices REST FeatureServer layer URL/path.
    feature_layer_resolved = _resolve_feature_server_path(path, raw)
    if feature_layer_resolved is not None:
        return feature_layer_resolved

    return _resolve_filesystem_or_relative(path, raw, session)


def resolve_or_register_output(path: Any, *, session: HonuaSession | None = None) -> ResolvedSource:
    """Resolve an output path and, if it's a string, register an alias.

    Output paths from scripting-API calls are typically created by the call itself.
    The shim mirrors that by registering a layer alias so subsequent calls
    can reuse the same name without re-resolving against the workspace.

    Unlike input resolution, output registration does NOT short-circuit on an
    existing alias: an output path that collides with a prior registration is
    a duplicate-output condition. :meth:`HonuaSession.register_layer` then
    raises :class:`HonuaGpConfigurationError` unless ``env.overwriteOutput``
    is true -- bubble that error so the second process call does not silently
    overwrite a protected output.
    """

    session = session or get_session()
    resolved = resolve(path, session=session)
    if resolved.kind != "honua-uri" and isinstance(path, str):
        alias = LayerAlias(
            name=path,
            source=resolved.source,
            workspace=resolved.workspace or session.workspace,
        )
        session.register_layer(alias)
    return resolved


def require_configured_server(resolved: ResolvedSource, session: HonuaSession) -> None:
    """Reject an absolute FeatureServer URL, or a layer made from one, that names a different server.

    The shim sends every request to the configured ``base_url`` (or the
    ``HONUA_BASE_URL`` the first client build picks up). Silently answering a
    URL for another host from the configured one would return that server's
    data under the wrong name, so a mismatch fails before any request.
    """

    if resolved.server_url is None:
        return
    configured = connected_address(session) or os.environ.get("HONUA_BASE_URL")
    if not configured:
        return
    if server_key(resolved.server_url) != server_key(configured):
        raise HonuaGpResolveError(
            resolved.raw or resolved.source,
            hint=(
                f"Its URL names the server {resolved.server_url!r} but honua_gp is configured "
                f"for {configured!r}; point honua_gp.configure(base_url=...) or HONUA_BASE_URL "
                "at that server, or pass the relative rest/services/<service>/FeatureServer/<layer> path."
            ),
        )


_WORKSPACE_URI_PREFIX = "honua://services/"
_LAYER_URI_RE = re.compile(r"honua://services/(?P<service>[^/]+)/(?P<layer>[0-9]+)/?")
_SERVICE_LAYER_PATH_RE = re.compile(r"(?P<service>[^/]+)/(?P<layer>[0-9]+)")
_LAYER_ID_RE = re.compile(r"[0-9]+")
_BACKEND_ERRORS = (HonuaError, RuntimeError, ValueError, TypeError, KeyError, AttributeError, OSError)


@dataclass(frozen=True)
class LayerLocator:
    """A FeatureServer service and the id of one layer or table in it."""

    service_id: str
    layer_id: int

    @property
    def uri(self) -> str:
        return f"{_WORKSPACE_URI_PREFIX}{self.service_id}/{self.layer_id}"


def _service_layers(name: str, service_id: str, *, session: HonuaSession) -> ServiceLayers:
    try:
        layers = session.service_layers(service_id)
    except _BACKEND_ERRORS as exc:
        raise HonuaGpResolveError(
            name,
            hint=f"Could not read the layer list of service {service_id!r} to confirm {name!r}: {exc}",
        ) from exc
    if not layers.ids:
        raise HonuaGpResolveError(
            name,
            hint=f"Service {service_id!r} reported no layers or tables, so {name!r} cannot be confirmed.",
        )
    return layers


def _workspace_layer_id(name: str, service_id: str, *, session: HonuaSession) -> int:
    """Look a name up in the layers the service reports; a numeric name is the id itself."""

    if _LAYER_ID_RE.fullmatch(name):
        return int(name)
    matches = _service_layers(name, service_id, session=session).matching_ids(name)
    if not matches:
        session.forget_service_layers(service_id)
        layers = _service_layers(name, service_id, session=session)
        matches = layers.matching_ids(name)
        if not matches:
            raise HonuaGpResolveError(
                name,
                hint=(
                    f"Service {service_id!r} has no layer or table named {name!r}. Use one of "
                    f"{sorted(known for known, _ in layers.names)!r}, a numeric layer id, or a "
                    "HONUA_GP_PATH_MAP entry."
                ),
            )
    if len(matches) > 1:
        raise HonuaGpResolveError(
            name,
            hint=(
                f"Service {service_id!r} has more than one layer or table named {name!r} (ids {sorted(matches)}); "
                f"address one as {_WORKSPACE_URI_PREFIX}{service_id}/<layerId>."
            ),
        )
    return matches[0]


def _workspace_service_id(workspace: Any) -> str | None:
    if not isinstance(workspace, str) or not workspace.startswith(_WORKSPACE_URI_PREFIX):
        return None
    return workspace.removeprefix(_WORKSPACE_URI_PREFIX).strip("/").split("/")[0] or None


def locate_layer(resolved: ResolvedSource, *, session: HonuaSession | None = None) -> LayerLocator:
    """Return the service and layer id a resolved source names, or raise.

    A layer name is looked up in the service of the workspace. An explicit
    numeric id is returned as given; :func:`confirm_layer` checks it.
    """

    session = session or get_session()
    require_configured_server(resolved, session)
    source = resolved.source.strip()
    named = resolved.raw or source
    if source.startswith(OUTPUT_SOURCE_PREFIX):
        raise HonuaGpResolveError(
            named,
            hint=(
                "It is the inline result of a completed GP job, not a server layer. "
                "Layer-aware processes, Describe and ListFields need a "
                "honua://services/<service>/<layer> input; persist the output through "
                "an authorized server write contract first."
            ),
        )
    match = _LAYER_URI_RE.fullmatch(source) or _SERVICE_LAYER_PATH_RE.fullmatch(source)
    if match is not None:
        return LayerLocator(match["service"], int(match["layer"]))
    if source.startswith("honua://"):
        raise HonuaGpResolveError(
            named,
            hint=(
                "A honua:// layer needs a service and a numeric layer id, "
                "for example honua://services/transport/0."
            ),
        )
    service_id = _workspace_service_id(resolved.workspace or session.workspace)
    if service_id is None:
        raise HonuaGpResolveError(
            named,
            hint=(
                "No service is known for this name. Pass honua://services/<service>/<layerId>, a FeatureServer "
                "layer URL or '<service>/<layerId>'; or set env.workspace to honua://services/<service>, or map "
                "the name via HONUA_GP_PATH_MAP."
            ),
        )
    return LayerLocator(service_id, _workspace_layer_id(source, service_id, session=session))


def confirm_layer(resolved: ResolvedSource, *, session: HonuaSession | None = None) -> LayerLocator:
    """Return the located layer once the server's own layer list contains it."""

    session = session or get_session()
    locator = locate_layer(resolved, session=session)
    named = resolved.raw or resolved.source
    if locator.layer_id not in _service_layers(named, locator.service_id, session=session).ids:
        session.forget_service_layers(locator.service_id)
        known = _service_layers(named, locator.service_id, session=session).ids
        if locator.layer_id not in known:
            raise HonuaGpResolveError(
                named,
                hint=(
                    f"Service {locator.service_id!r} has no layer or table with id {locator.layer_id}; "
                    f"it has {sorted(known)}."
                ),
            )
    return locator


def descriptor_mapping(resolved: ResolvedSource, *, session: HonuaSession | None = None) -> dict[str, Any]:
    """Project a source onto the ``SourceDescriptor`` mapping ``HonuaClient.source`` accepts."""

    locator = locate_layer(resolved, session=session)
    return {
        "id": resolved.source,
        "protocol": "geoservices-feature-service",
        "locator": {"serviceId": locator.service_id, "layerId": locator.layer_id},
    }


def is_layer_id(path: Any) -> bool:
    """True for a bare layer id, which names no service."""

    if isinstance(path, str):
        return _LAYER_ID_RE.fullmatch(path.strip()) is not None
    return isinstance(path, int) and not isinstance(path, bool)


def resolve_layer_id(path: Any, *, session: HonuaSession | None = None) -> int:
    """Project a workspace path / layer alias onto a honua-server ``layerId``.

    honua-server's layer-aware geoprocessing operations address their input by
    a numeric ``layerId``. Accepts a non-negative integer, a numeric string, or
    anything :func:`confirm_layer` accepts. A layer the server does not list
    raises :class:`HonuaGpResolveError`.
    """

    if isinstance(path, int) and not isinstance(path, bool):
        if path < 0:
            raise HonuaGpResolveError(
                str(path),
                hint="Layer-aware geoprocessing requires a non-negative integer layer id.",
            )
        return path

    session = session or get_session()
    resolved = resolve(path, session=session)
    if _LAYER_ID_RE.fullmatch(resolved.source.strip()):
        return int(resolved.source)
    return confirm_layer(resolved, session=session).layer_id


__all__ = [
    "LayerLocator",
    "ResolvedSource",
    "confirm_layer",
    "descriptor_mapping",
    "is_layer_id",
    "locate_layer",
    "require_configured_server",
    "resolve",
    "resolve_layer_id",
    "resolve_or_register_output",
]
