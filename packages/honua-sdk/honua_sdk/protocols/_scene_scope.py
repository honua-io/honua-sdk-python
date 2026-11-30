"""URL canonicalization, exact asset-scope matching, and redaction helpers for scenes."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit, urlunsplit

import httpx

_HTTP_DEFAULT_PORT = 80
_HTTPS_DEFAULT_PORT = 443
_MAX_TCP_PORT = 65535
_ASCII_CONTROL_LIMIT = 0x20
_ASCII_DEL = 0x7F
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_FORBIDDEN_ENCODED_PATH_SEQUENCES = ("%25", "%2e", "%2f", "%5c", "%00")
_REDACTED = "[REDACTED]"

_SENSITIVE_SCENE_HEADER_NAMES = frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authorization",
        "set-cookie",
        "x-api-key",
        "x-honua-token",
    }
)
_SENSITIVE_SCENE_QUERY_NAMES = frozenset(
    {"token", "api_key", "apikey", "access_token", "x-api-key", "x-honua-token"}
)
_SENSITIVE_QUERY_RE = re.compile(
    r"([?&](?:token|api_key|apikey|access_token|x-api-key|x-honua-token)=)[^&\s'\"\]\)]+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class HonuaSceneAssetScope:
    """Exact origin and canonical path-prefix boundary for scoped scene credentials."""

    scheme: str
    host: str
    port: int
    path_prefix: str


@dataclass(frozen=True)
class CanonicalSceneUrl:
    """Canonicalized HTTP(S) scene target used for exact scope evaluation."""

    scheme: str
    host: str
    port: int
    path: str

    def to_url(self, query: str = "") -> str:
        """Render the canonical absolute URL with normalized authority, path, and optional query."""
        host_part = f"[{self.host}]" if ":" in self.host else self.host
        is_default_port = (self.scheme == "https" and self.port == _HTTPS_DEFAULT_PORT) or (
            self.scheme == "http" and self.port == _HTTP_DEFAULT_PORT
        )
        netloc = host_part if is_default_port else f"{host_part}:{self.port}"
        return urlunsplit((self.scheme, netloc, self.path, query, ""))


def _has_control_or_backslash(value: str) -> bool:
    return "\\" in value or any(ord(ch) < _ASCII_CONTROL_LIMIT or ord(ch) == _ASCII_DEL for ch in value)


def _normalize_idna_host(host: str) -> str | None:
    stripped = host.strip().strip("[]")
    if not stripped or _has_control_or_backslash(stripped):
        return None
    probe = f"[{stripped}]" if ":" in stripped else stripped
    try:
        raw_host = httpx.URL(f"https://{probe}/").raw_host
    except httpx.InvalidURL:
        return None
    encoded = raw_host.decode("ascii").lower()
    return encoded or None


def _effective_port(scheme: str, port: int | None) -> int | None:
    if port is not None:
        return port if 1 <= port <= _MAX_TCP_PORT else None
    if scheme == "https":
        return _HTTPS_DEFAULT_PORT
    if scheme == "http":
        return _HTTP_DEFAULT_PORT
    return None


def _canonicalize_url_path(raw_path: str) -> str | None:
    path = raw_path or "/"
    lowered = raw_path.lower()
    if (
        _has_control_or_backslash(raw_path)
        or any(seq in lowered for seq in _FORBIDDEN_ENCODED_PATH_SEQUENCES)
        or not path.startswith("/")
    ):
        return None
    trailing_slash = path.endswith("/")
    segments: list[str] = []
    for segment in path.split("/")[1:]:
        decoded = unquote(segment)
        if (
            segment in {".", ".."}
            or decoded in {".", ".."}
            or "/" in decoded
            or "\\" in decoded
            or _has_control_or_backslash(decoded)
        ):
            return None
        if decoded == "":
            continue
        segments.append(segment)
    if not segments:
        return "/"
    normalized = "/" + "/".join(segments)
    return f"{normalized}/" if trailing_slash else normalized


def has_url_userinfo(url: str) -> bool:
    """Return True when *url* contains RFC 3986 user-info (``user@`` or ``user:pass@``)."""
    try:
        split = urlsplit(url)
    except ValueError:
        return True
    return split.username is not None or split.password is not None or "@" in split.netloc


def has_sensitive_query_params(url: str, extra_names: Iterable[str] = ()) -> bool:
    """Return True when *url* carries a sensitive credential query parameter."""
    try:
        split = urlsplit(url)
    except ValueError:
        return True
    if not split.query:
        return False
    blocked = _SENSITIVE_SCENE_QUERY_NAMES | {name.lower() for name in extra_names}
    return any(key.lower() in blocked for key, _ in parse_qsl(split.query, keep_blank_values=True))


def strip_credential_query_params(url: str, extra_names: Iterable[str] = ()) -> str:
    """Remove sensitive and session-advertised credential query parameters from *url*."""
    split = urlsplit(url)
    if not split.query:
        return url
    blocked = _SENSITIVE_SCENE_QUERY_NAMES | {name.lower() for name in extra_names}
    pairs = parse_qsl(split.query, keep_blank_values=True)
    kept = [(key, value) for key, value in pairs if key.lower() not in blocked]
    if len(kept) == len(pairs):
        return url
    rebuilt = "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in kept)
    return urlunsplit(split._replace(query=rebuilt))


def sanitize_scene_headers(
    headers: Mapping[str, str],
    extra_names: Iterable[str] = (),
) -> dict[str, str]:
    """Return a copy of *headers* with sensitive credential headers removed."""
    blocked = _SENSITIVE_SCENE_HEADER_NAMES | {name.lower() for name in extra_names}
    return {str(k): str(v) for k, v in headers.items() if str(k).lower() not in blocked}


def redact_sensitive_text(text: str, secret: str | None = None) -> str:
    """Scrub secret tokens and credential query values from error or diagnostic text."""
    result = _SENSITIVE_QUERY_RE.sub(rf"\1{_REDACTED}", text)
    if secret:
        result = result.replace(secret, _REDACTED)
        encoded = quote(secret, safe="")
        if encoded and encoded != secret:
            result = result.replace(encoded, _REDACTED)
    return result


def _split_safe_http_url(url: str) -> tuple[str, str, int | None, str] | None:
    if not url or _has_control_or_backslash(url):
        return None
    try:
        split = urlsplit(url)
        raw_port = split.port
    except ValueError:
        return None
    if split.username is not None or split.password is not None or "@" in split.netloc:
        return None
    scheme = split.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES or not split.hostname:
        return None
    return scheme, split.hostname, raw_port, split.path


def canonicalize_scene_url(url: str) -> CanonicalSceneUrl | None:
    """Canonicalize an absolute HTTP(S) URL for strict asset-scope validation."""
    parts = _split_safe_http_url(url)
    if parts is None:
        return None
    scheme, raw_host, raw_port, raw_path = parts
    host = _normalize_idna_host(raw_host)
    port = _effective_port(scheme, raw_port)
    path = _canonicalize_url_path(raw_path)
    if host is None or port is None or path is None:
        return None
    return CanonicalSceneUrl(scheme=scheme, host=host, port=port, path=path)


def canonicalize_scene_request_url(url: str, extra_query_names: Iterable[str] = ()) -> str | None:
    """Canonicalize *url* for wire transmission while stripping credential query parameters."""
    canonical = canonicalize_scene_url(url)
    if canonical is None:
        return None
    stripped = strip_credential_query_params(url, extra_query_names)
    return canonical.to_url(urlsplit(stripped).query)


def resolve_nested_scene_url(base_url: str, target_uri: str) -> str:
    """Resolve a nested scene asset URI against a resolved endpoint URL."""
    if not base_url or not base_url.strip():
        raise ValueError("Resolved endpoint base URL is required.")
    if not target_uri or not target_uri.strip():
        raise ValueError("Nested scene asset URI is required.")
    if _has_control_or_backslash(base_url) or _has_control_or_backslash(target_uri):
        raise ValueError("Scene asset URLs must not contain control characters or backslashes.")
    return urljoin(strip_credential_query_params(base_url.strip()), target_uri.strip())


def _canonicalize_scope_prefix(path_prefix: str) -> str | None:
    if not path_prefix or not path_prefix.startswith("/") or _has_control_or_backslash(path_prefix):
        return None
    return _canonicalize_url_path(path_prefix)


def _path_matches_prefix(target_path: str, scope_prefix: str) -> bool:
    if scope_prefix == "/":
        return target_path.startswith("/")
    if scope_prefix.endswith("/"):
        return target_path.startswith(scope_prefix)
    return target_path == scope_prefix or target_path.startswith(f"{scope_prefix}/")


def is_url_in_asset_scope(url: str, scopes: Sequence[HonuaSceneAssetScope]) -> bool:
    """Return True only when *url* matches one of the server-authored *scopes* exactly."""
    canonical = canonicalize_scene_url(url) if scopes else None
    if canonical is None:
        return False
    for scope in scopes:
        scope_scheme = scope.scheme.strip().lower()
        scope_host = _normalize_idna_host(scope.host)
        scope_prefix = _canonicalize_scope_prefix(scope.path_prefix)
        if scope_scheme not in _ALLOWED_SCHEMES or scope_host is None or scope_prefix is None:
            continue
        if (
            canonical.scheme == scope_scheme
            and canonical.host == scope_host
            and canonical.port == scope.port
            and _path_matches_prefix(canonical.path, scope_prefix)
        ):
            return True
    return False
