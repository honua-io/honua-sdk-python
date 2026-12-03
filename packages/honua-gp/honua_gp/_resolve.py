"""Resolve workspace paths into Honua-friendly source identifiers.

Real customer scripts pass paths like ``r"C:\\GIS\\parcels.gdb\\Parcels"``,
``"in_memory\\layer1"``, ArcSDE connection strings, or
``env.workspace``-relative names. The shim cannot magically know what
the corresponding Honua resource ID is, so we provide:

* A documented ``HONUA_GP_PATH_MAP`` env-var override (JSON object).
* A ``honua://`` URI shape that maps directly to a ``SourceLocator``.
* Pass-through for plain identifiers (treated as service-relative names).

When a path cannot be classified we still return the input string so that
process payloads remain testable; resolution failures only raise when an
upstream call demands a concrete ``SourceDescriptor`` we cannot synthesize.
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
from ._session import HonuaSession, LayerAlias, get_session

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
    FeatureServer URL; ``None`` for relative paths and every other kind."""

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
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(key): str(value) for key, value in parsed.items()}


_SERVICE_LAYER_PARTS_MIN = 2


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
        )

    # A GP output name whose job never succeeded has no binding; falling
    # through would resolve it against the workspace (layer 0).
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


def _server_key(url: str) -> tuple[str, str, int | None, str]:
    split = urlsplit(url.strip())
    scheme = split.scheme.lower()
    try:
        port = split.port
    except ValueError:
        port = None
    if port is None:
        port = {"http": 80, "https": 443}.get(scheme)
    return scheme, (split.hostname or "").lower(), port, unquote(split.path).rstrip("/").lower()


def _require_configured_server(resolved: ResolvedSource, session: HonuaSession) -> None:
    """Reject an absolute FeatureServer URL that names a different server.

    The shim sends every request to the configured ``base_url`` (or the
    ``HONUA_BASE_URL`` the first client build picks up). Silently answering a
    URL for another host from the configured one would return that server's
    data under the wrong name, so a mismatch fails before any request.
    """

    if resolved.server_url is None:
        return
    configured = session.base_url or os.environ.get("HONUA_BASE_URL")
    if not configured:
        return
    if _server_key(resolved.server_url) != _server_key(configured):
        raise HonuaGpResolveError(
            resolved.raw or resolved.source,
            hint=(
                f"The URL names the server {resolved.server_url!r} but honua_gp is configured "
                f"for {configured!r}; point honua_gp.configure(base_url=...) or HONUA_BASE_URL "
                "at that server, or pass the relative rest/services/<service>/FeatureServer/<layer> path."
            ),
        )


def _workspace_layer_id(name: str, service_id: str, *, session: HonuaSession) -> int | None:
    """Resolve a name inside a ``honua://services/<service>`` workspace to its layer id.

    A numeric name is the layer id itself; any other name is looked up in the
    service's FeatureServer ``layers``/``tables`` metadata so the layer the
    script names is the one addressed. Returns ``None`` when the layer list
    cannot be read (no client, no ``feature_server``, an HTTP error, or an
    empty list); raises when the list is readable but lacks the name.
    """

    candidate = name.strip()
    if _LAYER_ID_RE.fullmatch(candidate):
        return int(candidate)
    try:
        layer_ids = session.service_layer_ids(service_id)
    except (HonuaError, HonuaGpConfigurationError, AttributeError, TypeError):
        return None
    if not layer_ids:
        return None
    layer_id = layer_ids.get(candidate.casefold())
    if layer_id is None:
        raise HonuaGpResolveError(
            name,
            hint=(
                f"Service {service_id!r} has no layer or table named {name!r}. Use one of "
                f"{sorted(layer_ids)!r}, a numeric layer id, or a HONUA_GP_PATH_MAP entry."
            ),
        )
    return layer_id


def _require_readable_workspace_layer(name: str, workspace: str, *, session: HonuaSession) -> None:
    """Refuse a workspace-relative process layer whose service layer list is unreadable."""

    service_id = workspace[len("honua://services/") :].strip("/").split("/")[0]
    if _workspace_layer_id(name, service_id, session=session) is None:
        raise HonuaGpResolveError(
            name,
            hint=(
                f"Could not read the layer list of service {service_id!r} to find "
                f"{name!r}; address it as honua://services/{service_id}/<layerId> "
                "or through HONUA_GP_PATH_MAP."
            ),
        )


def descriptor_mapping(
    resolved: ResolvedSource,
    *,
    session: HonuaSession | None = None,
) -> dict[str, Any]:
    """Project a :class:`ResolvedSource` onto a :class:`SourceDescriptor` mapping.

    ``HonuaClient.source(...)`` requires a ``SourceDescriptor`` or mapping;
    raw strings raise ``TypeError`` from the SDK coercion path. This helper
    converts the shim's resolved source (a string + workspace hint) into a
    mapping the real SDK accepts. It is best-effort: customers with non-
    trivial paths should declare them in ``HONUA_GP_PATH_MAP``.
    """

    session = session or get_session()
    _require_configured_server(resolved, session)
    source = resolved.source
    if source.startswith(OUTPUT_SOURCE_PREFIX):
        raise HonuaGpResolveError(
            resolved.raw or source,
            hint=(
                "It is the inline result of a completed GP job, not a server layer. "
                "Layer-aware processes, Describe and ListFields need a "
                "honua://services/<service>/<layer> input; persist the output through "
                "an authorized server write contract first."
            ),
        )
    workspace = resolved.workspace or session.workspace

    service_id: str | None = None
    layer_id: int | None = None

    if source.startswith("honua://services/"):
        rest = source[len("honua://services/") :]
        parts = [part for part in rest.split("/") if part]
        if parts:
            service_id = parts[0]
        if len(parts) >= _SERVICE_LAYER_PARTS_MIN:
            try:
                layer_id = int(parts[1])
            except ValueError as exc:
                raise HonuaGpResolveError(
                    source,
                    hint=(
                        "honua://services URIs must use a numeric layer id "
                        "(for example honua://services/transport/0); layer "
                        "name lookup is not implemented by the shim."
                    ),
                ) from exc
            if layer_id < 0:
                raise HonuaGpResolveError(
                    source,
                    hint="honua://services URIs must use a non-negative numeric layer id.",
                )
    elif isinstance(workspace, str) and workspace.startswith("honua://services/"):
        ws_parts = [part for part in workspace[len("honua://services/") :].split("/") if part]
        if ws_parts:
            service_id = ws_parts[0]
            # An unreadable layer list keeps the legacy layer 0 so read paths
            # surface their own not-found errors; resolve_layer_id refuses it.
            looked_up = _workspace_layer_id(source, service_id, session=session)
            layer_id = 0 if looked_up is None else looked_up
    else:
        service_id = source
        layer_id = 0

    locator: dict[str, Any] = {}
    if service_id is not None:
        locator["serviceId"] = service_id
    if layer_id is not None:
        locator["layerId"] = layer_id

    return {
        "id": resolved.source,
        "protocol": "geoservices-feature-service",
        "locator": locator,
    }


_SERVICE_LAYER_PATH_RE = re.compile(r"^[^/]+/(?P<layer>[0-9]+)$")
_LAYER_ID_RE = re.compile(r"[0-9]+")


def resolve_layer_id(path: Any, *, session: HonuaSession | None = None) -> int:
    """Project a workspace path / layer alias onto a honua-server ``layerId``.

    honua-server's layer-aware geoprocessing operations
    (``analytics.spatial-join``, ``generalization.dissolve``,
    ``conversion.feature-project``, ``data-management.*``) address their input
    by a numeric ``layerId``, not by a scripting-API feature-class path. This helper
    reuses :func:`resolve` + :func:`descriptor_mapping` so a single source of
    truth (alias map, ``honua://`` URIs, ``HONUA_GP_PATH_MAP``) drives both
    the source-facade descriptor and the process ``layerId``.

    Accepts a non-negative integer, a numeric string, a ``service/layerId``
    path, a FeatureServer layer URL, or a ``honua://services/<svc>/<n>`` URI
    (directly or via an alias / ``HONUA_GP_PATH_MAP``). Unresolved bare layer
    names raise :class:`HonuaGpResolveError` instead of silently defaulting to
    ``layerId = 0``.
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
    source = resolved.source.strip()
    workspace = resolved.workspace or session.workspace
    service_layer_match = _SERVICE_LAYER_PATH_RE.match(source)
    if service_layer_match is not None:
        return int(service_layer_match.group("layer"))
    if source.startswith("honua://services/") or (
        isinstance(workspace, str) and workspace.startswith("honua://services/")
    ):
        if not source.startswith("honua://services/") and not _LAYER_ID_RE.fullmatch(source):
            _require_readable_workspace_layer(source, str(workspace), session=session)
        descriptor = descriptor_mapping(resolved, session=session)
        layer_id = descriptor.get("locator", {}).get("layerId")
        if not isinstance(layer_id, int) or isinstance(layer_id, bool) or layer_id < 0:
            raise HonuaGpResolveError(
                str(path),
                hint=(
                    "Layer-aware geoprocessing requires a numeric layer id. Point "
                    "the input at a honua://services/<service>/<layerId> URI (or a "
                    "HONUA_GP_PATH_MAP entry that resolves to one) so the shim "
                    "can address the honua-server process by layerId."
                ),
            )
        return layer_id

    if _LAYER_ID_RE.fullmatch(source):
        return int(source)

    raise HonuaGpResolveError(
        str(path),
        hint=(
            "Layer-aware geoprocessing requires an explicit numeric layer id. "
            "Pass a honua://services/<service>/<layerId> URI, a FeatureServer "
            "layer URL, a '<service>/<layerId>' path, an integer layer id, or "
            "map the layer name via HONUA_GP_PATH_MAP."
        ),
    )


__all__ = [
    "ResolvedSource",
    "descriptor_mapping",
    "resolve",
    "resolve_layer_id",
    "resolve_or_register_output",
]
