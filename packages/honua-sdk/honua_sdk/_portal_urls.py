"""URL normalization, service resolution, and shared non-I/O base for Portal clients."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from ._arguments import time_limit
from ._call_options import apply_call_options
from ._http import (
    _ensure_same_origin_continuation,
    _has_control_character,
    encode_path_segment,
    encode_request_path,
    ensure_secure_credential_transport,
    join_base_path,
    merge_request_headers,
    normalize_base_url,
    sticky_timeout,
    under_base_path,
    validate_auth_configuration,
    validate_external_client_auth_configuration,
)
from ._masked_printing import print_without_credentials
from ._portal_models import (
    PortalClientConfig,
    PortalFeatureServiceRef,
    PortalItem,
    PortalRequestOptions,
    PortalSearchOptions,
    PortalTokenCredential,
    PortalTokenOptions,
)
from ._redaction import is_credential_header
from .auth import AuthProvider, StaticAuthProvider
from .errors import HonuaInvalidArgumentError
from .models import ServiceAddress

_SHARING_REST_SUFFIX = "/sharing/rest"
_FEATURE_SERVER_RE = re.compile(
    r"^(?P<prefix>.*?)/rest/services/(?P<service>.+?)/FeatureServer(?:/(?P<layer>\d+))?$",
    re.IGNORECASE,
)


@print_without_credentials
@dataclass(frozen=True)
class _PortalHttpRequest:
    method: str
    endpoint: str
    params: "Mapping[str, Any] | None" = None
    data: "Mapping[str, Any] | None" = None
    request: "PortalRequestOptions | None" = None
    attach_token: bool = True


def _split_portal_urls(portal_url: str) -> tuple[str, str]:
    """Validate and split a Honua root or ``/sharing/rest`` URL into ``(root_url, sharing_rest_url)``."""
    if not isinstance(portal_url, str):
        raise HonuaInvalidArgumentError("Portal URL must be text.")
    candidate = portal_url.strip()
    if not candidate or _has_control_character(candidate):
        raise HonuaInvalidArgumentError("Portal URL must be a non-empty URL without control characters.")
    try:
        parts = urlsplit(candidate)
    except ValueError:
        raise HonuaInvalidArgumentError("Portal URL is malformed.") from None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise HonuaInvalidArgumentError("Portal URL must be an absolute http:// or https:// URL.")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise HonuaInvalidArgumentError("Portal URL must not include credentials, query parameters, or a fragment.")
    try:
        port = parts.port
    except ValueError:
        raise HonuaInvalidArgumentError("Portal URL contains an invalid port.") from None
    if port is not None and port <= 0:
        raise HonuaInvalidArgumentError("Portal URL requires a valid port.")

    path = parts.path.rstrip("/")
    root_path = path[: -len(_SHARING_REST_SUFFIX)] if path.casefold().endswith(_SHARING_REST_SUFFIX) else path
    scheme = parts.scheme.lower()
    root_url = urlunsplit((scheme, parts.netloc, root_path, "", "")).rstrip("/")
    return root_url, f"{root_url}{_SHARING_REST_SUFFIX}"


def normalize_portal_url(portal_url: str) -> str:
    """Normalize a Honua root URL or ``/sharing/rest`` URL to ``.../sharing/rest``."""
    _, sharing_rest_url = _split_portal_urls(portal_url)
    return sharing_rest_url


def _portal_origin(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme.lower(), parts.netloc, "", "", ""))


def resolve_feature_service_url(url: str, *, portal_root_url: str | None = None) -> PortalFeatureServiceRef:
    """Parse a Feature Service item URL into its Honua base URL and ``ServiceAddress``."""
    candidate = url.strip()
    if not candidate or _has_control_character(candidate):
        raise ValueError("Feature Service URL must be a non-empty string without control characters.")
    if candidate.startswith("/") and not candidate.startswith("//"):
        if not portal_root_url:
            raise ValueError("A root-relative Feature Service URL requires a portal_root_url.")
        root = httpx.URL(normalize_base_url(portal_root_url))
        candidate = urljoin(str(root), under_base_path(candidate, root))

    try:
        parts = urlsplit(candidate)
    except ValueError:
        raise ValueError("Feature Service URL is malformed.") from None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("Feature Service URL must be an absolute http:// or https:// URL.")
    if parts.username is not None or parts.password is not None or parts.query or parts.fragment:
        raise ValueError("Feature Service URL must not include credentials, query parameters, or a fragment.")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("Feature Service URL contains an invalid port.") from None
    if port is not None and port <= 0:
        raise ValueError("Feature Service URL requires a valid port.")

    match = _FEATURE_SERVER_RE.match(parts.path.rstrip("/"))
    if match is None:
        raise ValueError(f"URL does not target a GeoServices FeatureServer endpoint: {url!r}.")

    scheme = parts.scheme.lower()
    prefix = match.group("prefix").rstrip("/")
    service_id = match.group("service").strip("/")
    layer_text = match.group("layer")
    base_url = urlunsplit((scheme, parts.netloc, prefix, "", "")).rstrip("/")
    service_url = urlunsplit((scheme, parts.netloc, f"{prefix}/rest/services/{service_id}/FeatureServer", "", ""))
    return PortalFeatureServiceRef(
        base_url=base_url,
        service_id=service_id,
        service_url=service_url,
        service_address=ServiceAddress(service_url),
        layer_id=int(layer_text) if layer_text is not None else None,
    )


_SKIPPED_DEFAULT_HEADERS = frozenset({"host", "content-length"})


def copy_supplied_client_defaults(
    source: httpx.Client | httpx.AsyncClient,
    target: httpx.Client | httpx.AsyncClient,
) -> None:
    """Carry timeout and non-credential default headers from a supplied HTTP client onto *target*."""
    target.timeout = source.timeout
    existing = {name.lower() for name in target.headers}
    for name, value in source.headers.items():
        lowered = name.lower()
        if lowered in _SKIPPED_DEFAULT_HEADERS or lowered in existing or is_credential_header(name):
            continue
        target.headers[name] = value


def _build_token_form(
    username: str,
    password: str,
    options: PortalTokenOptions | None,
) -> tuple[dict[str, str], str | None]:
    if not username.strip() or not password:
        raise ValueError("username and password must be non-empty.")
    opts = options or PortalTokenOptions()
    effective_client = opts.client or ("referer" if opts.referer else "requestip")
    form: dict[str, str] = {"username": username, "password": password, "client": effective_client, "f": "json"}
    if opts.expiration_minutes is not None:
        if opts.expiration_minutes <= 0:
            raise ValueError("expiration_minutes must be greater than zero.")
        form["expiration"] = str(opts.expiration_minutes)
    return form, opts.referer


def _normalize_search_options(query: str | PortalSearchOptions | None, *, start: int, num: int) -> PortalSearchOptions:
    return query if isinstance(query, PortalSearchOptions) else PortalSearchOptions(q=query or "", start=start, num=num)


def _build_search_params(options: PortalSearchOptions) -> dict[str, Any]:
    if options.start < 1:
        raise ValueError("start must be greater than or equal to 1.")
    if options.num < 1:
        raise ValueError("num must be greater than or equal to 1.")
    params: dict[str, Any] = {"f": "json", "start": options.start, "num": options.num}
    if options.q:
        params["q"] = options.q
    if options.sort_field:
        params["sortField"] = options.sort_field
    if options.sort_order:
        params["sortOrder"] = options.sort_order
    return params


def _build_portal_request_kwargs(
    sharing_rest_base: httpx.URL,
    spec: _PortalHttpRequest,
    held_token: str | None,
) -> dict[str, Any]:
    req_opts = spec.request or PortalRequestOptions()
    headers: dict[str, str] | None = None
    if spec.attach_token:
        effective_token = req_opts.token or held_token
        if effective_token:
            headers = {"Authorization": f"Bearer {effective_token}"}
    merged_headers = merge_request_headers(headers, req_opts.extra_headers, None)
    raw_path = join_base_path(sharing_rest_base, spec.endpoint)
    url = sharing_rest_base.copy_with(raw_path=encode_request_path(raw_path))
    kwargs: dict[str, Any] = {
        "method": spec.method,
        "url": url,
        "params": spec.params,
        "headers": merged_headers,
    }
    if spec.data is not None:
        kwargs["data"] = spec.data
    return kwargs


class _PortalClientBase:
    """Pure state, URL/request builders, and properties shared by sync and async Portal clients."""

    def _init_portal_state(
        self,
        portal_url: str,
        *,
        token: str | None,
        config: PortalClientConfig | None,
    ) -> PortalClientConfig:
        cfg = config or PortalClientConfig()
        if cfg.client is not None and cfg.transport is not None:
            raise ValueError("Provide either `client` or `transport`, not both.")
        validate_auth_configuration(api_key=cfg.api_key, bearer_token=token, auth_provider=cfg.auth_provider)
        cfg = replace(cfg, timeout=time_limit(cfg.timeout))
        validate_external_client_auth_configuration(
            client=cfg.client, api_key=cfg.api_key, bearer_token=None, auth_provider=cfg.auth_provider
        )
        root_url, sharing_rest_url = _split_portal_urls(portal_url)
        has_creds = bool(token) or bool(cfg.api_key) or cfg.auth_provider is not None
        ensure_secure_credential_transport(
            sharing_rest_url, has_credentials=has_creds, allow_insecure_http=cfg.allow_insecure_http
        )
        self._root_url = root_url
        self._sharing_rest_url = sharing_rest_url
        self._sharing_rest_base = httpx.URL(normalize_base_url(sharing_rest_url))
        self._token: str | None = token or None
        self._credential: PortalTokenCredential | None = None
        self._config = cfg
        self._owns_client = cfg.client is None
        self._init_allow_insecure_http = cfg.allow_insecure_http
        self._options_timeout: float | None = None
        self._options_max_retries: int | None = None
        return cfg

    @staticmethod
    def _parent_client_config(parent: Any) -> PortalClientConfig:
        return PortalClientConfig(
            timeout=sticky_timeout(parent),
            follow_redirects=parent._init_follow_redirects,
            client=parent._client,
            max_retries=parent._init_max_retries,
            allow_insecure_http=parent._init_allow_insecure_http,
        )

    @property
    def root_url(self) -> str:
        """Normalized Honua server root URL (without trailing slash)."""
        return self._root_url

    @property
    def sharing_rest_url(self) -> str:
        """Normalized ``.../sharing/rest`` base URL."""
        return self._sharing_rest_url

    @property
    def token(self) -> str | None:
        """Currently held Portal token, if any."""
        return self._token

    @property
    def credential(self) -> PortalTokenCredential | None:
        """Most recent credential returned by :meth:`generate_token`, if any."""
        return self._credential

    def _prepare_token_request(
        self,
        username: str,
        password: str,
        options: PortalTokenOptions | None,
    ) -> _PortalHttpRequest:
        ensure_secure_credential_transport(
            self._sharing_rest_url,
            has_credentials=True,
            allow_insecure_http=self._config.allow_insecure_http,
        )
        form, explicit_referer = _build_token_form(username, password, options)
        if form["client"].casefold() == "referer":
            form["referer"] = explicit_referer or _portal_origin(self._sharing_rest_url)
        elif explicit_referer:
            form["referer"] = explicit_referer
        opts = options or PortalTokenOptions()
        return _PortalHttpRequest(
            method="POST",
            endpoint="/generateToken",
            data=form,
            request=PortalRequestOptions(timeout=opts.timeout, extra_headers=opts.extra_headers),
            attach_token=False,
        )

    def _store_credential(self, payload: Mapping[str, Any]) -> PortalTokenCredential:
        credential = PortalTokenCredential.from_dict(payload)
        self._token = credential.token
        self._credential = credential
        return credential

    def _prepare_search_request(
        self,
        query: str | PortalSearchOptions | None,
        *,
        start: int,
        num: int,
    ) -> _PortalHttpRequest:
        opts = _normalize_search_options(query, start=start, num=num)
        params = _build_search_params(opts)
        req_opts = PortalRequestOptions(token=opts.token, timeout=opts.timeout, extra_headers=opts.extra_headers)
        return _PortalHttpRequest("GET", "/search", params=params, request=req_opts)

    def _prepare_search_base(self, query: str | PortalSearchOptions | None, *, page_size: int) -> PortalSearchOptions:
        if page_size < 1:
            raise ValueError("page_size must be greater than or equal to 1.")
        if isinstance(query, PortalSearchOptions):
            return replace(query, num=page_size)
        return PortalSearchOptions(q=query or "", start=1, num=page_size)

    def _prepare_item_request(self, item_id: str, request: PortalRequestOptions | None) -> _PortalHttpRequest:
        segment = encode_path_segment(item_id)
        return _PortalHttpRequest("GET", f"/content/items/{segment}", params={"f": "json"}, request=request)

    def _prepare_item_data_request(self, item_id: str, request: PortalRequestOptions | None) -> _PortalHttpRequest:
        segment = encode_path_segment(item_id)
        return _PortalHttpRequest("GET", f"/content/items/{segment}/data", params={"f": "json"}, request=request)

    def _resolve_item_target(
        self,
        resolved_item: PortalItem,
        request: PortalRequestOptions | None,
    ) -> tuple[PortalFeatureServiceRef, str | None]:
        if not resolved_item.url:
            raise ValueError(f"Portal item {resolved_item.id!r} has no service URL.")
        service_ref = resolve_feature_service_url(resolved_item.url, portal_root_url=self._root_url)
        _ensure_same_origin_continuation(httpx.URL(service_ref.service_url), self._sharing_rest_base)
        effective_token = (request.token if request and request.token else None) or self._token
        return service_ref, effective_token

    def _build_request_kwargs(self, spec: _PortalHttpRequest) -> dict[str, Any]:
        kwargs = _build_portal_request_kwargs(self._sharing_rest_base, spec, self._token)
        apply_call_options(kwargs, self, spec.request.timeout if spec.request is not None else None)
        return kwargs

    def _service_client_auth(self, effective_token: str | None) -> tuple[str | None, AuthProvider | None]:
        if effective_token is not None:
            return None, StaticAuthProvider({"Authorization": f"Bearer {effective_token}"})
        return self._config.api_key, self._config.auth_provider


__all__ = [
    "normalize_portal_url",
    "resolve_feature_service_url",
]
