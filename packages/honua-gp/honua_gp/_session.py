"""Module-global session shared by the shim functions and ``env``.

The session carries:

* The configured Honua / Admin / OGC Processes clients.
* The mirrored ``env`` attributes (``workspace``, ``outputCoordinateSystem``,
  ``overwriteOutput``, ``parallelProcessingFactor``, ``scratchWorkspace``).
* A cache of ``MakeFeatureLayer`` / ``MakeTableView`` aliases.
* The active ``AuditWriter`` instance.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlsplit

from honua_sdk._masked_printing import print_without_credentials

from ._audit import AuditWriter, default_writer
from ._errors import HonuaGpConfigurationError
from ._output_artifact import OutputArtifact


@print_without_credentials
@dataclass
class LayerAlias:
    """In-process layer/table alias created by MakeFeatureLayer / MakeTableView."""

    name: str
    source: str
    where: str | None = None
    """The layer's own filter, from MakeFeatureLayer / MakeTableView."""
    workspace: str | None = None
    server_url: str | None = None
    """The server named by the full address the layer was made from; ``None``
    when it was made from a name that belongs to the connected server."""
    kind: str = "layer"
    output: OutputArtifact | None = None
    """Inline job output a layer-aware GP tool bound to this name; ``None``
    for aliases backed by a server layer."""
    member_ids: frozenset[int] | None = None
    """Object ids the layer was limited to when it was made from a layer with
    a selection; ``None`` when only ``where`` limits it."""
    selection: frozenset[int] | None = None
    """Object ids of the selected features; ``None`` without a selection."""

    @property
    def visible_ids(self) -> frozenset[int] | None:
        """The features a tool or cursor sees; ``None`` when only ``where`` limits them."""

        return self.member_ids if self.selection is None else self.selection


@dataclass(frozen=True)
class ServiceLayers:
    """The layers and tables a FeatureServer service reports."""

    names: tuple[tuple[str, int], ...]
    ids: frozenset[int]

    @classmethod
    def from_metadata(cls, metadata: Any) -> ServiceLayers:
        entries = [
            entry
            for key in ("layers", "tables")
            for entry in (metadata.get(key) if isinstance(metadata, Mapping) else None) or ()
            if isinstance(entry, Mapping) and type(entry.get("id")) is int
        ]
        return cls(
            names=tuple(
                (entry["name"].strip(), entry["id"]) for entry in entries if isinstance(entry.get("name"), str)
            ),
            ids=frozenset(entry["id"] for entry in entries),
        )

    def matching_ids(self, name: str) -> list[int]:
        """Ids of the layers called ``name``: an exact match, else one that ignores case."""

        wanted = name.strip()
        exact = [layer_id for known, layer_id in self.names if known == wanted]
        return exact or [layer_id for known, layer_id in self.names if known.casefold() == wanted.casefold()]


def server_key(url: str) -> tuple[str, str, int | None, str]:
    """Identity of a server root; two spellings of one address share a key."""

    split = urlsplit(url.strip())
    scheme = split.scheme.lower()
    try:
        port = split.port
    except ValueError:
        port = None
    if port is None:
        port = {"http": 80, "https": 443}.get(scheme)
    return scheme, (split.hostname or "").lower(), port, unquote(split.path).rstrip("/").lower()


@print_without_credentials
@dataclass
class HonuaSession:
    """Session-scoped runtime state."""

    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    bearer_token: str | None = field(default=None, repr=False)
    workspace: str | None = None
    overwrite_output: bool = False
    output_coordinate_system: Any | None = None
    parallel_processing_factor: str | None = None
    scratch_workspace: str | None = None
    extra_client_options: dict[str, Any] = field(default_factory=dict)
    """Extra ``**kwargs`` to forward into the underlying ``HonuaClient`` /
    ``HonuaAdminClient`` constructors. Populated only by
    ``configure(..., **client_kwargs)``; the env proxy stashes unknown
    ``env`` attributes in :attr:`extra_env_options` so they never
    reach the SDK constructor."""

    extra_env_options: dict[str, Any] = field(default_factory=dict)
    """Spillover bag for unknown ``env.*`` writes (e.g.
    ``env.extent``). These are accepted to keep legacy scripts
    importing without ``AttributeError`` but never forwarded to
    ``HonuaClient`` / ``HonuaAdminClient`` -- those constructors have a
    closed keyword signature and would raise ``TypeError`` on unknown
    arguments."""

    _client: Any = field(default=None, repr=False)
    _admin: Any = field(default=None, repr=False)
    _processes: Any = field(default=None, repr=False)
    _owns_client: bool = field(default=False, repr=False)
    _owns_admin: bool = field(default=False, repr=False)
    _layers: dict[str, LayerAlias] = field(default_factory=dict, repr=False)
    _unbound_outputs: dict[str, str] = field(default_factory=dict, repr=False)
    _service_layers: dict[str, ServiceLayers] = field(default_factory=dict, repr=False)
    _audit_writer: AuditWriter | None = field(default=None, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def __enter__(self) -> HonuaSession:
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close any SDK/admin clients owned by this session."""

        with self._lock:
            self._close_clients_locked()

    # Bootstrap

    def _close_clients_locked(self) -> None:
        client = self._client if self._owns_client else None
        admin = self._admin if self._owns_admin else None
        self._client = None
        self._admin = None
        self._processes = None
        self._owns_client = False
        self._owns_admin = False
        self._service_layers = {}
        try:
            _close_resource(client)
        finally:
            _close_resource(admin)

    def _forget_layers_locked(self) -> None:
        self._layers = {}
        self._unbound_outputs = {}
        self._service_layers = {}

    def _start_clean_session_locked(self) -> None:
        self._close_clients_locked()
        self._forget_layers_locked()
        self.api_key = None
        self.bearer_token = None
        self.extra_client_options = {}

    def _is_other_server_locked(self, address: str | None) -> bool:
        """True unless ``address`` names the server this session already talks to."""

        current = connected_address(self)
        if self._client is None and current is None:
            return False
        return current is None or address is None or server_key(address) != server_key(current)

    def _apply_connection_settings_locked(
        self,
        settings: dict[str, str | None],
        client_kwargs: dict[str, Any],
    ) -> bool:
        changed = False
        for attr, value in settings.items():
            if value is not None and value != getattr(self, attr):
                setattr(self, attr, value)
                changed = True
        if settings.get("api_key") is not None and self.bearer_token is not None:
            self.bearer_token = None
            changed = True
        if settings.get("bearer_token") is not None and self.api_key is not None:
            self.api_key = None
            changed = True
        if client_kwargs:
            merged = {**self.extra_client_options, **client_kwargs}
            if merged != self.extra_client_options:
                self.extra_client_options = merged
                changed = True
        return changed

    def _set_injected_client_locked(self, client: Any) -> None:
        if client is not self._client and self._is_other_server_locked(_client_address(client)):
            self._forget_layers_locked()
        previous = self._client if self._owns_client and self._client is not client else None
        self._client = client
        self._owns_client = False
        self._processes = None
        _close_resource(previous)

    def _set_injected_admin_locked(self, admin_client: Any) -> None:
        previous = self._admin if self._owns_admin and self._admin is not admin_client else None
        self._admin = admin_client
        self._owns_admin = False
        _close_resource(previous)

    def configure(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        bearer_token: str | None = None,
        client: Any | None = None,
        admin_client: Any | None = None,
        processes_client: Any | None = None,
        **client_kwargs: Any,
    ) -> None:
        """Configure the session, closing owned clients when connection settings change.

        A ``base_url`` or ``client`` for another server starts a clean session: the previous
        clients, sign-in details, client options and layer names are dropped, so
        pass the new server's sign-in details in the same call or a later one.
        """

        with self._lock:
            if api_key is not None and bearer_token is not None:
                raise HonuaGpConfigurationError("configure() accepts api_key or bearer_token, not both.")
            address = _client_address(client) or base_url
            if base_url is not None and address is not None and server_key(base_url) != server_key(address):
                raise HonuaGpConfigurationError(
                    f"configure() was given base_url={base_url!r} and a client for {address!r}; pass one server."
                )
            if address is not None and self._is_other_server_locked(address):
                self._start_clean_session_locked()
                base_url = address
            settings = {"base_url": base_url, "api_key": api_key, "bearer_token": bearer_token}
            if self._apply_connection_settings_locked(settings, client_kwargs):
                self._close_clients_locked()
            if client is not None:
                self._set_injected_client_locked(client)
            if admin_client is not None:
                self._set_injected_admin_locked(admin_client)
            if processes_client is not None:
                self._processes = processes_client

    def configure_from_env(self) -> None:
        """Pick up ``HONUA_BASE_URL`` / ``HONUA_API_KEY`` / ``HONUA_BEARER_TOKEN``."""

        base_url = os.environ.get("HONUA_BASE_URL")
        api_key = os.environ.get("HONUA_API_KEY")
        bearer = os.environ.get("HONUA_BEARER_TOKEN")
        if base_url:
            self.configure(base_url=base_url, api_key=api_key, bearer_token=bearer)

    def _bootstrap_from_env(self) -> None:
        """Apply the documented environment to a session that has no ``base_url``.

        Runs on the first lazy client build so ``import honua_gp`` followed
        directly by a tool call honours ``HONUA_BASE_URL`` (geoprocessing scripts do
        not call a configure step). Unlike :meth:`configure_from_env`, it only
        fills settings the caller left unset: an explicit ``api_key`` /
        ``bearer_token`` wins over the environment, and injected clients are
        kept because no connection setting they were built from changes.
        """

        with self._lock:
            if self.base_url:
                return
            base_url = os.environ.get("HONUA_BASE_URL")
            if not base_url:
                return
            self.base_url = base_url
            if self.api_key is None and self.bearer_token is None:
                self.api_key = os.environ.get("HONUA_API_KEY") or None
                self.bearer_token = os.environ.get("HONUA_BEARER_TOKEN") or None

    # Client accessors (lazy)

    def client(self) -> Any:
        with self._lock:
            if self._client is None:
                self._client = self._build_client()
                self._owns_client = True
            return self._client

    def admin_client(self) -> Any:
        with self._lock:
            if self._admin is None:
                self._admin = self._build_admin_client()
                self._owns_admin = True
            return self._admin

    def processes_client(self) -> Any:
        with self._lock:
            if self._processes is None:
                client = self.client()
                if not hasattr(client, "ogc_processes"):
                    raise HonuaGpConfigurationError(
                        "Configured Honua client does not expose OGC Processes."
                    )
                self._processes = client.ogc_processes()
            return self._processes

    def audit_writer(self) -> AuditWriter:
        return self._audit_writer or default_writer()

    def set_audit_writer(self, writer: AuditWriter | None) -> None:
        self._audit_writer = writer

    # Layer aliases

    def register_layer(self, alias: LayerAlias) -> LayerAlias:
        with self._lock:
            if not self.overwrite_output and alias.name in self._layers:
                raise HonuaGpConfigurationError(
                    f"Layer alias {alias.name!r} already exists; set env.overwriteOutput = True to replace."
                )
            self._layers[alias.name] = alias
            self._unbound_outputs.pop(alias.name, None)
            return alias

    def replace_layer(self, alias: LayerAlias) -> LayerAlias:
        """Bind or replace an alias in-place (used by Near / Append / CalculateField)."""
        with self._lock:
            self._layers[alias.name] = alias
            self._unbound_outputs.pop(alias.name, None)
            return alias

    def get_layer(self, name: str) -> LayerAlias | None:
        with self._lock:
            return self._layers.get(name)

    def mark_unbound_output(self, name: str, reason: str) -> None:
        """Record a GP output name that has no result binding.

        Set when a layer-aware tool reserves a name that has no prior alias;
        cleared when the name is registered. Until then the name must not
        resolve to a workspace layer.
        """

        with self._lock:
            self._unbound_outputs[name] = reason

    def unbound_output_reason(self, name: str) -> str | None:
        with self._lock:
            return self._unbound_outputs.get(name)

    def forget_service_layers(self, service_id: str) -> None:
        """Read the service's layer list again the next time it is needed."""

        with self._lock:
            self._service_layers.pop(service_id, None)

    def service_layers(self, service_id: str) -> ServiceLayers:
        """Return the layers and tables a FeatureServer service reports.

        Read from ``client().feature_server(service_id).metadata()`` and kept
        until the client changes.
        """

        with self._lock:
            cached = self._service_layers.get(service_id)
        if cached is not None:
            return cached
        # Read outside the lock so a slow server does not block other session use.
        client = self.client()
        layers = ServiceLayers.from_metadata(client.feature_server(service_id).metadata())
        with self._lock:
            if self._client is client:
                self._service_layers[service_id] = layers
        return layers

    def resolve_layer_or_source(self, name: str) -> str:
        """Return the underlying source string for an alias, or the input if none registered."""

        alias = self.get_layer(name)
        if alias is None:
            return name
        return alias.source

    def remove_layer(self, name: str) -> bool:
        with self._lock:
            return self._layers.pop(name, None) is not None

    def list_layers(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._layers))

    def reset(self) -> None:
        with self._lock:
            self._close_clients_locked()
            self.base_url = None
            self.api_key = None
            self.bearer_token = None
            self.workspace = None
            self.overwrite_output = False
            self.output_coordinate_system = None
            self.parallel_processing_factor = None
            self.scratch_workspace = None
            self.extra_client_options = {}
            self.extra_env_options = {}
            self._forget_layers_locked()
            self._audit_writer = None

    # Internal builders

    def _build_client(self) -> Any:
        self._bootstrap_from_env()
        if not self.base_url:
            raise HonuaGpConfigurationError(
                "honua_gp is not configured; call honua_gp.configure(base_url=...) "
                "or set the HONUA_BASE_URL environment variable."
            )
        from honua_sdk import HonuaClient  # local import: keeps shim importable without an env

        kwargs: dict[str, Any] = dict(self.extra_client_options)
        if self.api_key is not None:
            kwargs.setdefault("api_key", self.api_key)
        if self.bearer_token is not None:
            kwargs.setdefault("bearer_token", self.bearer_token)
        _ensure_secure_transport(self.base_url, kwargs)
        return HonuaClient(self.base_url, **kwargs)

    def _build_admin_client(self) -> Any:
        self._bootstrap_from_env()
        if not self.base_url:
            raise HonuaGpConfigurationError(
                "honua_gp is not configured; call honua_gp.configure(base_url=...) "
                "or set the HONUA_BASE_URL environment variable."
            )
        from honua_admin import HonuaAdminClient

        # Mirror ``_build_client``: start from ``extra_client_options`` so
        # ``configure(..., transport=..., timeout=..., auth_provider=...,
        # follow_redirects=..., max_retries=...)`` reaches both the data and
        # admin clients. Without this, the admin client silently dropped every
        # kwarg the docs promised would forward.
        kwargs: dict[str, Any] = dict(self.extra_client_options)
        if self.api_key is not None:
            kwargs.setdefault("api_key", self.api_key)
        if self.bearer_token is not None:
            kwargs.setdefault("bearer_token", self.bearer_token)
        _ensure_secure_transport(self.base_url, kwargs)
        return HonuaAdminClient(self.base_url, **kwargs)


def connected_address(session: HonuaSession) -> str | None:
    """The server the session's client talks to, or will talk to once it is built."""

    return _client_address(session._client) or session.base_url


def _client_address(client: Any) -> str | None:
    address = getattr(client, "base_url", None)
    return str(address) if address else None


def _close_resource(resource: Any) -> None:
    if resource is None:
        return
    close_fn = getattr(resource, "close", None)
    if callable(close_fn):
        close_fn()


def _ensure_secure_transport(base_url: str, kwargs: dict[str, Any]) -> None:
    """Refuse credentials over non-loopback plain HTTP before building a client.

    Applies the SDK rule (``honua_sdk.http.ensure_secure_credential_transport``)
    to the session's ``HONUA_BASE_URL`` / ``HONUA_API_KEY`` /
    ``HONUA_BEARER_TOKEN`` configuration, raising the shim's own
    configuration error. Opt in with ``configure(..., allow_insecure_http=True)``
    or ``HONUA_ALLOW_INSECURE_HTTP=1``.
    """

    from honua_sdk.http import ensure_secure_credential_transport

    try:
        ensure_secure_credential_transport(
            base_url,
            has_credentials=bool(kwargs.get("api_key"))
            or bool(kwargs.get("bearer_token"))
            or kwargs.get("auth_provider") is not None,
            allow_insecure_http=bool(kwargs.get("allow_insecure_http", False)),
        )
    except ValueError as exc:
        raise HonuaGpConfigurationError(str(exc)) from exc


_SESSION = HonuaSession()


def get_session() -> HonuaSession:
    return _SESSION


__all__ = [
    "HonuaSession",
    "LayerAlias",
    "ServiceLayers",
    "get_session",
    "server_key",
]
