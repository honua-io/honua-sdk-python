"""gRPC clients for Honua FeatureService."""
from __future__ import annotations

import re
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypedDict, Unpack

import grpc

from honua_sdk._arguments import read_limit
from honua_sdk._http import (
    _resolve_dynamic_auth_headers_async,
    build_sensitive_auth_headers,
    validate_auth_configuration,
)
from honua_sdk.auth import AuthProvider, normalize_auth_headers
from honua_sdk.errors import (
    HonuaGrpcAuthError,
    HonuaGrpcError,
    HonuaGrpcNotFoundError,
    HonuaGrpcRateLimitError,
    HonuaGrpcTimeoutError,
    HonuaGrpcTransportError,
)
from honua_sdk.telemetry import get_telemetry

from . import _models as models
from . import _proto_adapter as adapter
from ._edits import ApplyEditsRequest, ApplyEditsResponse, from_proto_edits, to_proto_edits
from ._message_limit import messages_within, messages_within_async
from ._proxy import proxy_channel_options
from ._web import AsyncGrpcWebChannel, GrpcWebChannel, grpc_web_base_url

_GRPC_FEATURE_SERVICE = "geospatial.v1.FeatureService"

GrpcTransport = Literal["grpc", "grpc-web"]
"""``grpc`` opens a native HTTP/2 channel; ``grpc-web`` works through HTTP/1.1 proxies and CDNs."""


def _rpc_metadata(error: grpc.RpcError, attribute: str) -> dict[str, list[object]]:
    """Copy available gRPC metadata without allowing metadata access to mask the RPC failure."""
    accessor = getattr(error, attribute, None)
    if accessor is None:
        return {}
    try:
        entries = accessor()
    except (grpc.RpcError, RuntimeError):
        return {}
    copied: dict[str, list[object]] = {}
    for key, value in entries or ():
        copied.setdefault(str(key), []).append(value)
    return copied


#: Default maximum inbound gRPC message size (64 MiB), replacing grpcio's 4 MiB cap.
DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH = 64 * 1024 * 1024

_ERRORS_BY_STATUS: dict[grpc.StatusCode, type[HonuaGrpcError]] = {
    grpc.StatusCode.UNAUTHENTICATED: HonuaGrpcAuthError,
    grpc.StatusCode.PERMISSION_DENIED: HonuaGrpcAuthError,
    grpc.StatusCode.NOT_FOUND: HonuaGrpcNotFoundError,
    grpc.StatusCode.RESOURCE_EXHAUSTED: HonuaGrpcRateLimitError,
    grpc.StatusCode.UNAVAILABLE: HonuaGrpcTransportError,
    grpc.StatusCode.DEADLINE_EXCEEDED: HonuaGrpcTimeoutError,
}


#: gRPC makes up a status for a call that ended without one from the server, and says so in these words.
_ENDED_WITHOUT_STATUS = re.compile(
    r"No status received|Stream removed \(.*\)|.*Received RST_STREAM with error code.*", re.DOTALL
)


def _grpc_error(error: grpc.RpcError) -> HonuaGrpcError:
    message = error.details() or str(error)
    code = grpc.StatusCode.UNAVAILABLE if _ENDED_WITHOUT_STATUS.fullmatch(message) else error.code()
    error_type = _ERRORS_BY_STATUS.get(code, HonuaGrpcError)
    return error_type(
        code, message,
        initial_metadata=_rpc_metadata(error, "initial_metadata"),
        trailing_metadata=_rpc_metadata(error, "trailing_metadata"),
    )


def build_grpc_metadata(
    *,
    api_key: str | None = None,
    bearer_token: str | None = None,
    auth_provider: AuthProvider | None = None,
    extra_metadata: Mapping[str, str] | None = None,
) -> list[tuple[str, str]]:
    """Build gRPC metadata entries from SDK auth options.

    When ``auth_provider`` is supplied its headers are resolved synchronously
    *once*, so the returned list is a static snapshot. Refreshable providers
    are renewed per call only when the provider is passed to the gRPC client
    (see :meth:`HonuaGrpcClient` / :meth:`HonuaGrpcAsyncClient`), which consult
    it on every RPC. An async-only provider (one exposing ``auth_headers_async``
    but no synchronous ``auth_headers``) cannot be resolved here and raises a
    clear ``ValueError`` rather than an opaque ``AttributeError``.
    """
    validate_auth_configuration(api_key=api_key, bearer_token=bearer_token, auth_provider=auth_provider)
    headers = build_sensitive_auth_headers(api_key=api_key, bearer_token=bearer_token)
    if auth_provider is not None:
        for name, value in _provider_auth_headers_sync(auth_provider).items():
            headers.setdefault(name, value)
    metadata = {name.lower(): value for name, value in headers.items()}
    metadata.update({name.lower(): value for name, value in (extra_metadata or {}).items()})
    return list(metadata.items())


def _provider_auth_headers_sync(auth_provider: AuthProvider) -> dict[str, str]:
    """Resolve an auth provider's headers synchronously, rejecting async-only ones."""
    sync_getter = getattr(auth_provider, "auth_headers", None)
    if sync_getter is None:
        raise ValueError(
            "auth_provider exposes only `auth_headers_async`; it cannot be resolved "
            "on the synchronous gRPC path. Use a synchronous AuthProvider here, or "
            "construct the client via the AsyncHonuaClient.grpc() surface, which "
            "resolves async providers per call without blocking the event loop."
        )
    return normalize_auth_headers(sync_getter())


def _merge_provider_metadata(
    static_metadata: list[tuple[str, str]],
    provider_headers: Mapping[str, str],
) -> list[tuple[str, str]]:
    """Merge per-call provider headers under static metadata (static wins on dupes).

    Mirrors the ``setdefault`` precedence of :func:`build_grpc_metadata`: the
    static api-key/bearer/``extra_metadata`` entries take precedence, and the
    refreshable provider only fills metadata keys not already present.
    """
    if not provider_headers:
        return static_metadata
    present = {name for name, _ in static_metadata}
    merged = list(static_metadata)
    for name, value in provider_headers.items():
        lowered = name.lower()
        if lowered not in present:
            merged.append((lowered, value))
    return merged


class GrpcAuthOptions(TypedDict, total=False):
    """Optional shorthand authentication, interceptor, and limit kwargs accepted by gRPC clients."""

    api_key: str | None
    bearer_token: str | None
    interceptors: Sequence[Any] | None
    max_receive_message_length: int | None


@dataclass(frozen=True, slots=True)
class _ChannelOptions:
    credentials: grpc.ChannelCredentials | None = None
    insecure: bool = False
    compression: grpc.Compression | None = grpc.Compression.Gzip
    interceptors: tuple[Any, ...] = ()
    transport: GrpcTransport = "grpc"
    path_prefix: str = ""
    #: Connections that a gRPC-Web channel shares instead of opening its own.
    web_transport: Any = None
    max_receive_message_length: int | None = DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH


def _validate_native_target(target: str) -> None:
    stripped = target.strip()
    if not stripped:
        raise ValueError("gRPC target must be a non-empty host:port address.")
    if "://" in stripped and not stripped.startswith("dns://"):
        raise ValueError(
            f"Native gRPC target {target!r} must be a host:port address without a URL scheme or path; "
            "use transport='grpc-web' for HTTP URLs."
        )
    if "/" in stripped and not stripped.startswith("dns://"):
        raise ValueError(
            f"Native gRPC target {target!r} must not contain a path; pass host:port "
            "or use transport='grpc-web' for path-prefixed endpoints."
        )


def _receive_message_limit_arg(options: _ChannelOptions) -> tuple[str, int]:
    limit = -1 if options.max_receive_message_length is None else options.max_receive_message_length
    if isinstance(limit, bool) or not isinstance(limit, int) or limit == 0 or limit < -1:
        raise ValueError("max_receive_message_length must be a positive integer or None (unlimited).")
    return ("grpc.max_receive_message_length", limit)


def _plaintext_channel_args(target: str, options: _ChannelOptions) -> tuple[tuple[str, str | int], ...]:
    return (*proxy_channel_options(target, plaintext=True), _receive_message_limit_arg(options))


def _tls_channel_args(target: str, options: _ChannelOptions) -> tuple[tuple[str, str | int], ...]:
    return (*proxy_channel_options(target, plaintext=False), _receive_message_limit_arg(options))


def _resolve_initial_metadata(
    metadata: list[tuple[str, str]] | None,
    auth_provider: AuthProvider | None,
    auth_options: GrpcAuthOptions,
) -> list[tuple[str, str]]:
    unexpected = sorted(set(auth_options) - {"api_key", "bearer_token", "interceptors", "max_receive_message_length"})
    if unexpected:
        raise TypeError(f"Unexpected keyword argument {unexpected[0]!r}")
    api_key = auth_options.get("api_key")
    bearer_token = auth_options.get("bearer_token")
    base = list(metadata or ())
    if api_key is None and bearer_token is None:
        return base
    validate_auth_configuration(api_key=api_key, bearer_token=bearer_token, auth_provider=auth_provider)
    auth_meta = build_grpc_metadata(api_key=api_key, bearer_token=bearer_token)
    present = {name for name, _ in base}
    for name, value in auth_meta:
        if name not in present:
            base.append((name, value))
    return base


def _build_stub(channel: Any) -> Any:
    from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2_grpc

    return feature_service_pb2_grpc.FeatureServiceStub(channel)  # type: ignore[no-untyped-call]


class _BaseGrpcClient:
    """Shared initialization state for sync and async gRPC FeatureService clients."""

    _metadata: list[tuple[str, str]]
    _auth_provider: AuthProvider | None
    _timeout: float | None
    _owns_channel: bool
    _channel: Any
    _stub: Any

    @staticmethod
    def _open_channel(target: str, options: _ChannelOptions) -> Any:
        raise NotImplementedError

    def _init_client(self, target: str, config: Mapping[str, Any]) -> None:
        self._metadata = _resolve_initial_metadata(
            config["metadata"], config["auth_provider"], config["auth_options"]
        )
        self._auth_provider = config["auth_provider"]
        self._timeout = read_limit(config["timeout"])
        channel = config["channel"]
        interceptors = tuple(config["auth_options"].get("interceptors") or ())
        self._owns_channel = channel is None
        if channel is not None:
            self._channel = channel
            stub_channel = self._wrap_external_channel(channel, interceptors)
        else:
            self._channel = self._open_channel(
                target,
                _ChannelOptions(
                    credentials=config["credentials"],
                    insecure=config["insecure"],
                    compression=config["compression"],
                    interceptors=interceptors,
                    max_receive_message_length=config["auth_options"].get(
                        "max_receive_message_length", DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH
                    ),
                ),
            )
            stub_channel = self._channel
        self._stub = _build_stub(stub_channel)

    @staticmethod
    def _wrap_external_channel(channel: Any, interceptors: tuple[Any, ...]) -> Any:
        return channel


def _grpc_web_base_url(target: str, options: _ChannelOptions) -> str:
    if options.credentials is not None or options.interceptors:
        raise ValueError(
            "`credentials` and `interceptors` apply to native gRPC channels; "
            "the grpc-web transport uses HTTPS and per-call metadata."
        )
    return grpc_web_base_url(target, "http" if options.insecure else "https")


def _resolve_channel_credentials(options: _ChannelOptions) -> grpc.ChannelCredentials | None:
    if options.insecure and options.credentials is not None:
        raise ValueError("Pass either `credentials` or `insecure=True`, not both.")
    if options.insecure:
        return None
    return options.credentials if options.credentials is not None else grpc.ssl_channel_credentials()


class HonuaGrpcClient(_BaseGrpcClient):
    """Synchronous gRPC client for Honua FeatureService.

    ``timeout`` is the number of seconds that a unary call may take. For a
    stream it limits the wait for each message, not the length of the read.
    ``None`` sets no limit.
    """

    @staticmethod
    def _open_channel(target: str, options: _ChannelOptions) -> grpc.Channel | GrpcWebChannel:
        if options.transport == "grpc-web":
            channel = GrpcWebChannel(_grpc_web_base_url(target, options), transport=options.web_transport)
            channel.allow_insecure_http = options.insecure
            return channel
        _validate_native_target(target)
        creds = _resolve_channel_credentials(options)
        raw_channel = (
            grpc.insecure_channel(
                target, options=_plaintext_channel_args(target, options), compression=options.compression
            )
            if creds is None
            else grpc.secure_channel(
                target, creds, options=_tls_channel_args(target, options), compression=options.compression
            )
        )
        if options.interceptors:
            return grpc.intercept_channel(raw_channel, *options.interceptors)
        return raw_channel

    @staticmethod
    def _wrap_external_channel(channel: Any, interceptors: tuple[Any, ...]) -> Any:
        if not interceptors:
            return channel
        return grpc.intercept_channel(channel, *interceptors)

    def __init__(
        self,
        target: str,
        *,
        channel: grpc.Channel | GrpcWebChannel | None = None,
        credentials: grpc.ChannelCredentials | None = None,
        insecure: bool = False,
        metadata: list[tuple[str, str]] | None = None,
        auth_provider: AuthProvider | None = None,
        timeout: float | None = 30.0,
        compression: grpc.Compression | None = grpc.Compression.Gzip,
        **auth_options: Unpack[GrpcAuthOptions],
    ) -> None:
        self._init_client(
            target,
            {
                "channel": channel, "credentials": credentials, "insecure": insecure,
                "metadata": metadata, "auth_provider": auth_provider, "timeout": timeout,
                "compression": compression, "auth_options": auth_options,
            },
        )

    def __enter__(self) -> HonuaGrpcClient:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying channel if owned by this client."""
        if self._owns_channel:
            self._channel.close()

    def _request_metadata(self) -> list[tuple[str, str]]:
        """Resolve per-call metadata, re-consulting any auth provider each RPC.

        Resolving the provider on every call means a refreshable bearer token is
        renewed when it nears expiry instead of being frozen at channel-creation
        time (the static-snapshot behaviour of a bare ``metadata=`` list).
        """
        if self._auth_provider is None:
            return self._metadata
        return _merge_provider_metadata(
            self._metadata, _provider_auth_headers_sync(self._auth_provider)
        )

    def apply_edits(self, request: ApplyEditsRequest) -> ApplyEditsResponse:
        """Execute native edits once, preserving batch and per-feature errors.

        Unsupported RPCs raise HonuaGrpcError; cancellation propagates to gRPC.
        No mutation retry or REST fallback is performed.
        """
        proto_request = to_proto_edits(request)
        with get_telemetry().observe_grpc_call(
            _GRPC_FEATURE_SERVICE, "ApplyEdits", metadata=self._request_metadata()
        ) as observation:
            try:
                response = self._stub.ApplyEdits(
                    proto_request, metadata=observation.metadata, timeout=self._timeout,
                )
            except grpc.RpcError as error:
                raise _grpc_error(error) from error
        return from_proto_edits(response)

    def query_features(
        self, request: models.QueryFeaturesRequest
    ) -> models.QueryFeaturesResponse:
        """Execute a unary feature query and return the full response."""
        proto_request = adapter.to_proto_request(request)
        with get_telemetry().observe_grpc_call(
            _GRPC_FEATURE_SERVICE, "QueryFeatures", metadata=self._request_metadata()
        ) as observation:
            try:
                proto_response = self._stub.QueryFeatures(
                    proto_request,
                    metadata=observation.metadata,
                    timeout=self._timeout,
                )
            except grpc.RpcError as e:
                raise _grpc_error(e) from e
        return adapter.from_proto_response(proto_response)

    def query_features_stream(
        self, request: models.QueryFeaturesRequest
    ) -> Iterator[models.FeaturePage]:
        """Yield pages and release the RPC when the iterator finishes or is closed."""
        proto_request = adapter.to_proto_request(request)
        stream = None
        with get_telemetry().observe_grpc_call(
            _GRPC_FEATURE_SERVICE, "QueryFeaturesStream", metadata=self._request_metadata()
        ) as observation:
            try:
                stream = self._stub.QueryFeaturesStream(proto_request, metadata=observation.metadata)
                for page in messages_within(stream, self._timeout):
                    yield adapter.from_proto_page(page)
                    if page.is_last_page:
                        break
            except grpc.RpcError as e:
                raise _grpc_error(e) from e
            finally:
                if stream is not None:
                    stream.cancel()


class HonuaGrpcAsyncClient(_BaseGrpcClient):
    """Async gRPC client for Honua FeatureService.

    ``timeout`` is the number of seconds that a unary call may take. For a
    stream it limits the wait for each message, not the length of the read.
    ``None`` sets no limit.
    """

    @staticmethod
    def _open_channel(target: str, options: _ChannelOptions) -> grpc.aio.Channel | AsyncGrpcWebChannel:
        if options.transport == "grpc-web":
            channel = AsyncGrpcWebChannel(_grpc_web_base_url(target, options), transport=options.web_transport)
            channel.allow_insecure_http = options.insecure
            return channel
        _validate_native_target(target)
        creds = _resolve_channel_credentials(options)
        channel_args = (
            _plaintext_channel_args(target, options) if creds is None else _tls_channel_args(target, options)
        )
        extra_kwargs: dict[str, Any] = {"options": channel_args}
        if options.interceptors:
            extra_kwargs["interceptors"] = list(options.interceptors)
        if creds is None:
            return grpc.aio.insecure_channel(target, compression=options.compression, **extra_kwargs)
        return grpc.aio.secure_channel(target, creds, compression=options.compression, **extra_kwargs)

    @staticmethod
    def _wrap_external_channel(channel: Any, interceptors: tuple[Any, ...]) -> Any:
        if interceptors:
            raise ValueError(
                "Cannot pass `interceptors` alongside a pre-built async `channel`; "
                "attach interceptors when creating the grpc.aio channel instead."
            )
        return channel

    def __init__(
        self,
        target: str,
        *,
        channel: grpc.aio.Channel | AsyncGrpcWebChannel | None = None,
        credentials: grpc.ChannelCredentials | None = None,
        insecure: bool = False,
        metadata: list[tuple[str, str]] | None = None,
        auth_provider: AuthProvider | None = None,
        timeout: float | None = 30.0,
        compression: grpc.Compression | None = grpc.Compression.Gzip,
        **auth_options: Unpack[GrpcAuthOptions],
    ) -> None:
        self._init_client(
            target,
            {
                "channel": channel, "credentials": credentials, "insecure": insecure,
                "metadata": metadata, "auth_provider": auth_provider, "timeout": timeout,
                "compression": compression, "auth_options": auth_options,
            },
        )

    async def __aenter__(self) -> HonuaGrpcAsyncClient:
        return self

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the underlying channel if owned by this client."""
        if self._owns_channel:
            await self._channel.close()

    async def _request_metadata(self) -> list[tuple[str, str]]:
        """Resolve per-call metadata without blocking the event loop.

        Prefers an awaitable ``auth_headers_async`` (an async-only provider
        works here) and re-consults the provider each RPC, so a refreshable
        bearer token is renewed near expiry rather than frozen at channel
        creation.
        """
        if self._auth_provider is None:
            return self._metadata
        provider_headers = await _resolve_dynamic_auth_headers_async(self._auth_provider)
        return _merge_provider_metadata(self._metadata, provider_headers)

    async def apply_edits(self, request: ApplyEditsRequest) -> ApplyEditsResponse:
        """Execute native edits once, preserving batch and per-feature errors.

        Unsupported RPCs raise HonuaGrpcError; cancellation propagates to gRPC.
        No mutation retry or REST fallback is performed.
        """
        proto_request = to_proto_edits(request)
        metadata = await self._request_metadata()
        with get_telemetry().observe_grpc_call(
            _GRPC_FEATURE_SERVICE, "ApplyEdits", metadata=metadata
        ) as observation:
            try:
                response = await self._stub.ApplyEdits(
                    proto_request, metadata=observation.metadata, timeout=self._timeout,
                )
            except grpc.aio.AioRpcError as error:
                raise _grpc_error(error) from error
        return from_proto_edits(response)

    async def query_features(
        self, request: models.QueryFeaturesRequest
    ) -> models.QueryFeaturesResponse:
        """Execute a unary feature query and return the full response."""
        proto_request = adapter.to_proto_request(request)
        metadata = await self._request_metadata()
        with get_telemetry().observe_grpc_call(
            _GRPC_FEATURE_SERVICE, "QueryFeatures", metadata=metadata
        ) as observation:
            try:
                proto_response = await self._stub.QueryFeatures(
                    proto_request,
                    metadata=observation.metadata,
                    timeout=self._timeout,
                )
            except grpc.aio.AioRpcError as e:
                raise _grpc_error(e) from e
        return adapter.from_proto_response(proto_response)

    async def query_features_stream(
        self, request: models.QueryFeaturesRequest
    ) -> AsyncIterator[models.FeaturePage]:
        """Yield pages and release the RPC when the iterator finishes or is closed."""
        proto_request = adapter.to_proto_request(request)
        metadata = await self._request_metadata()
        stream = messages = None
        with get_telemetry().observe_grpc_call(
            _GRPC_FEATURE_SERVICE, "QueryFeaturesStream", metadata=metadata
        ) as observation:
            try:
                stream = self._stub.QueryFeaturesStream(proto_request, metadata=observation.metadata)
                messages = messages_within_async(stream, self._timeout)
                async for page in messages:
                    yield adapter.from_proto_page(page)
                    if page.is_last_page:
                        break
            except grpc.aio.AioRpcError as e:
                raise _grpc_error(e) from e
            finally:
                if stream is not None:
                    await _close_stream(stream, messages)


async def _close_stream(stream: Any, messages: Any) -> None:
    """End the call, and close its iterator, which would otherwise hold the call and its connection."""
    cancel = getattr(stream, "cancel", None)
    if cancel is not None:
        cancel()
    close_messages = getattr(messages, "aclose", None)
    if close_messages is not None:
        await close_messages()


#: Idiomatic alias matching ``AsyncHonuaClient`` / ``AsyncHonuaAdminClient``.
AsyncHonuaGrpcClient = HonuaGrpcAsyncClient
