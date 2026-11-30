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
from dataclasses import dataclass, field
from typing import Any

from ._audit import AuditWriter, default_writer
from ._errors import HonuaGpConfigurationError
from ._output_artifact import OutputArtifact


@dataclass
class LayerAlias:
    """In-process layer/table alias created by MakeFeatureLayer / MakeTableView."""

    name: str
    source: str
    where: str | None = None
    field_info: Any | None = None
    selection: dict[str, Any] = field(default_factory=dict)
    workspace: str | None = None
    kind: str = "layer"
    output: OutputArtifact | None = None
    """Inline job output a layer-aware GP tool bound to this name; ``None``
    for aliases backed by a server layer."""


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
    _layers: dict[str, LayerAlias] = field(default_factory=dict, repr=False)
    _unbound_outputs: dict[str, str] = field(default_factory=dict, repr=False)
    _service_layer_ids: dict[str, dict[str, int]] = field(default_factory=dict, repr=False)
    _audit_writer: AuditWriter | None = field(default=None, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    # Bootstrap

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
        """Configure the session.

        Any of ``client``, ``admin_client``, ``processes_client`` can be
        passed in for testing or to wire pre-authenticated clients. When
        omitted, the session lazily constructs sync clients from
        ``base_url`` + auth using ``honua_sdk.HonuaClient`` and
        ``honua_admin.HonuaAdminClient``.

        When the connection settings (``base_url``, ``api_key``,
        ``bearer_token``, or extra ``**client_kwargs``) change, any
        previously cached clients are dropped so the next ``client()``
        / ``admin_client()`` / ``processes_client()`` accessor rebuilds
        against the new settings. Explicit ``client=`` / ``admin_client=``
        / ``processes_client=`` arguments are applied *after* this
        invalidation, so they still win in the same call.
        """

        with self._lock:
            connection_changed = False
            if base_url is not None and base_url != self.base_url:
                self.base_url = base_url
                connection_changed = True
            if api_key is not None and api_key != self.api_key:
                self.api_key = api_key
                connection_changed = True
            if bearer_token is not None and bearer_token != self.bearer_token:
                self.bearer_token = bearer_token
                connection_changed = True
            if client_kwargs:
                extra_client_options = {**self.extra_client_options, **client_kwargs}
                if extra_client_options != self.extra_client_options:
                    self.extra_client_options = extra_client_options
                    connection_changed = True
            if connection_changed:
                # Connection settings shifted; drop cached clients so the next
                # accessor call rebuilds against the new endpoint / auth.
                # Without this, a previously-built client keeps using the
                # old base_url / api_key after a reconfigure.
                self._client = None
                self._admin = None
                self._processes = None
            if client is not None:
                self._client = client
                self._processes = None  # rebuild from client
            if admin_client is not None:
                self._admin = admin_client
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
            return self._client

    def admin_client(self) -> Any:
        with self._lock:
            if self._admin is None:
                self._admin = self._build_admin_client()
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
        resolve to a workspace dataset or layer 0.
        """

        with self._lock:
            self._unbound_outputs[name] = reason

    def unbound_output_reason(self, name: str) -> str | None:
        with self._lock:
            return self._unbound_outputs.get(name)

    def service_layer_ids(self, service_id: str) -> dict[str, int]:
        """Return ``{casefolded layer name: layer id}`` for a FeatureServer service.

        Read once per service from ``client().feature_server(service_id).metadata()``
        (its ``layers`` and ``tables``) and cached until :meth:`reset`.
        """

        with self._lock:
            cached = self._service_layer_ids.get(service_id)
        if cached is not None:
            return cached
        # Read outside the lock so a slow server does not block other session use.
        metadata = self.client().feature_server(service_id).metadata()
        index: dict[str, int] = {}
        for key in ("layers", "tables"):
            for entry in metadata.get(key) or ():
                name, layer_id = entry.get("name"), entry.get("id")
                if isinstance(name, str) and isinstance(layer_id, int) and not isinstance(layer_id, bool):
                    index.setdefault(name.strip().casefold(), layer_id)
        with self._lock:
            return self._service_layer_ids.setdefault(service_id, index)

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
            self._client = None
            self._admin = None
            self._processes = None
            self._layers = {}
            self._unbound_outputs = {}
            self._service_layer_ids = {}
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
    "get_session",
]
