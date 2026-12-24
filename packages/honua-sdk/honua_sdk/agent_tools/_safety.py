"""Safety policy enforcement, origin validation, and redaction for agent tools."""

from __future__ import annotations

import hmac
import ipaddress
import json
import re
import socket
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any, Protocol
from urllib.parse import SplitResult, urlsplit

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._redaction import redact_document_around_features
from honua_sdk.errors import HonuaError

DEFAULT_MAX_FEATURES = 1000
DEFAULT_MAX_RESPONSE_BYTES = 1_048_576
_HTTPS_DEFAULT_PORT = 443
_HTTP_DEFAULT_PORT = 80
CONFIRMATION_ARGUMENT = "confirmation_token"
LIMIT_ARGUMENTS = ("limit", "result_record_count", "num", "max_features")
_BLOCKED_HOST_SUFFIXES = (".local", ".localhost", ".internal", ".arpa")
_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)
_BLOCKED_IPV6_NETWORKS: tuple[ipaddress.IPv6Network, ...] = (
    ipaddress.IPv6Network("64:ff9b::/96"),
    ipaddress.IPv6Network("64:ff9b:1::/48"),
    ipaddress.IPv6Network("100::/64"),
    ipaddress.IPv6Network("2002::/16"),
    ipaddress.IPv6Network("::/96"),
    ipaddress.IPv6Network("::ffff:0:0/96"),
    ipaddress.IPv6Network("::ffff:0:0:0/96"),
)
_NUMERIC_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|[0-9]+)$")

class ToolEffect(StrEnum):
    """Side-effect category for an agent-callable tool."""

    READ = "read"
    MUTATION = "mutation"
    JOB = "job"


class SafetyViolationCode(StrEnum):
    """Stable machine-readable codes for agent safety refusals."""

    MUTATION_DISABLED = "agent.safety.mutation_disabled"
    TOOL_DENIED = "agent.safety.tool_denied"
    TOOL_NOT_ALLOWED = "agent.safety.tool_not_allowed"
    CONFIRMATION_REQUIRED = "agent.safety.confirmation_required"
    CONFIRMATION_REJECTED = "agent.safety.confirmation_rejected"
    ORIGIN_NOT_ALLOWED = "agent.safety.origin_not_allowed"
    SSRF_BLOCKED = "agent.safety.ssrf_blocked"
    RESPONSE_TOO_LARGE = "agent.safety.response_too_large"
    INVALID_ARGUMENT = "agent.safety.invalid_argument"


class ToolPolicyTarget(Protocol):
    """Minimal tool metadata evaluated by :class:`AgentSafetyPolicy`."""

    @property
    def name(self) -> str: ...

    @property
    def effect(self) -> ToolEffect: ...

    @property
    def mutating(self) -> bool: ...


@print_without_credentials
@dataclass(frozen=True, slots=True)
class SafetyViolationInfo:
    """Structured details carried by :class:`AgentSafetyViolation`."""

    code: SafetyViolationCode
    message: str
    tool_name: str
    guidance: str
    retryable: bool = False
    details: Mapping[str, Any] = field(default_factory=dict)


class AgentSafetyViolation(HonuaError):
    """Deterministic refusal raised when a tool call violates :class:`AgentSafetyPolicy`."""

    def __init__(self, info: SafetyViolationInfo) -> None:
        super().__init__(info.message)
        self.info = info
        self.code = info.code.value
        self.message = info.message
        self.tool_name = info.tool_name
        self.guidance = info.guidance
        self.retryable = info.retryable
        self.details = dict(info.details)


@print_without_credentials
@dataclass(frozen=True, slots=True)
class ConfirmationRequest:
    """Payload passed to a confirmation callback before a mutating tool executes."""

    tool_name: str
    effect: ToolEffect
    arguments: Mapping[str, Any]
    confirmation_token: str | None = None


ConfirmationCallback = Callable[[ConfirmationRequest], bool]
DnsResolver = Callable[[str], Iterable[str]]


@dataclass(frozen=True, slots=True)
class _OriginCheck:
    parts: SplitResult
    origin: str
    allowed: frozenset[str] | None
    tool_name: str


def _normalize_origin(raw_url: str) -> str:
    parts = urlsplit(raw_url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower().rstrip(".")
    if not scheme or not host:
        raise ValueError(f"URL {raw_url!r} must include scheme and host.")
    port = parts.port
    default_port = (scheme == "https" and port == _HTTPS_DEFAULT_PORT) or (
        scheme == "http" and port == _HTTP_DEFAULT_PORT
    )
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not default_port:
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}"


def _is_private_or_reserved_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.scope_id is not None or any(addr in network for network in _BLOCKED_IPV6_NETWORKS):
            return True
        if addr.ipv4_mapped is not None:
            addr = addr.ipv4_mapped
    return bool(
        not addr.is_global
        or addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _is_non_canonical_ipv4_literal(normalized: str) -> bool:
    labels = normalized.split(".")
    if labels and all(_NUMERIC_LABEL_RE.fullmatch(label) for label in labels):
        return True
    try:
        socket.inet_aton(normalized)
    except OSError:
        return False
    return True


def _is_private_or_reserved_host(host: str) -> bool:
    normalized = host.strip().strip("[]").rstrip(".").lower()
    if not normalized or "%" in normalized:
        return True
    if ":" not in normalized and not normalized.isascii():
        try:
            normalized = normalized.encode("idna").decode("ascii").rstrip(".").lower()
        except UnicodeError:
            return True
    if not normalized or normalized in _BLOCKED_HOSTNAMES:
        return True
    if any(normalized.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        return True
    try:
        addr = ipaddress.ip_address(normalized)
    except ValueError:
        return _is_non_canonical_ipv4_literal(normalized)
    return _is_private_or_reserved_ip(addr)


def _ssrf_violation(tool_name: str, message: str, guidance: str) -> AgentSafetyViolation:
    return AgentSafetyViolation(
        SafetyViolationInfo(
            code=SafetyViolationCode.SSRF_BLOCKED,
            tool_name=tool_name,
            message=message,
            guidance=guidance,
        )
    )


def _validate_resolved_ips(host: str, tool_name: str, resolver: DnsResolver) -> None:
    try:
        resolved = list(resolver(host))
    except (OSError, ValueError) as exc:
        raise _ssrf_violation(
            tool_name,
            f"DNS resolution failed for host {host!r}.",
            "Verify DNS configuration or allow the origin explicitly in AgentSafetyPolicy.",
        ) from exc
    if not resolved:
        raise _ssrf_violation(
            tool_name,
            f"DNS resolver returned no IP addresses for host {host!r}.",
            "Use a resolvable public Honua origin.",
        )
    for raw_ip in resolved:
        try:
            addr = ipaddress.ip_address(raw_ip.strip().strip("[]"))
        except ValueError as exc:
            raise _ssrf_violation(
                tool_name,
                f"DNS resolver returned invalid IP address for host {host!r}.",
                "Return canonical IP literals from AgentSafetyPolicy.dns_resolver.",
            ) from exc
        if _is_private_or_reserved_ip(addr):
            raise _ssrf_violation(
                tool_name,
                f"Host {host!r} resolved to a private, loopback, or non-global IP address.",
                "Use a public Honua origin, or opt in with allow_private_networks=True for local dev.",
            )


def sanitize_data(value: Any) -> Any:
    """Return *value* with credentials masked and feature attributes untouched."""
    return redact_document_around_features(value).value


def _intersection(first: frozenset[str] | None, second: frozenset[str] | None) -> frozenset[str] | None:
    """Combine two allowlists, where ``None`` allows everything."""
    if first is None or second is None:
        return second if first is None else first
    return first & second


def measure_json_bytes(payload: Any) -> int:
    """Return the UTF-8 byte length of *payload* encoded as compact JSON."""
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    return len(encoded.encode("utf-8"))


@print_without_credentials
@dataclass(frozen=True, slots=True)
class AgentSafetyPolicy:
    """Guardrails applied before and after every agent tool invocation.

    Defaults to strict read-only operation (``allow_mutations=False``),
    bounded row and response-byte budgets, and SSRF origin protection.

    Note:
        Static origin checks alone do not prevent DNS rebinding or redirect-based
        SSRF. Configure ``dns_resolver`` to validate resolved IP addresses before
        requests are issued, and ensure underlying HTTP clients keep
        ``follow_redirects=False`` (enforced automatically by ``HonuaAgentToolkit``).
    """

    allow_mutations: bool = False
    allowed_tools: frozenset[str] | None = None
    denied_tools: frozenset[str] = frozenset()
    max_features: int = DEFAULT_MAX_FEATURES
    max_response_bytes: int = DEFAULT_MAX_RESPONSE_BYTES
    require_confirmation_for_mutations: bool = True
    confirmation_token: str | None = None
    confirmation_callback: ConfirmationCallback | None = None
    allowed_origins: frozenset[str] | None = None
    allow_private_networks: bool = False
    dns_resolver: DnsResolver | None = None

    def __post_init__(self) -> None:
        if self.max_features < 1:
            raise ValueError("max_features must be >= 1.")
        if self.max_response_bytes < 1:
            raise ValueError("max_response_bytes must be >= 1.")

    def is_tool_permitted(self, spec: ToolPolicyTarget) -> bool:
        """Return whether *spec* is eligible to be advertised under this policy."""
        if spec.name in self.denied_tools:
            return False
        if self.allowed_tools is not None and spec.name not in self.allowed_tools:
            return False
        return not (self._is_mutating(spec) and not self.allow_mutations)

    def _narrowed_by(self, other: AgentSafetyPolicy) -> AgentSafetyPolicy:
        """Return a policy that permits a call only when both policies permit it."""
        return replace(
            self,
            allow_mutations=self.allow_mutations and other.allow_mutations,
            allowed_tools=_intersection(self.allowed_tools, other.allowed_tools),
            denied_tools=self.denied_tools | other.denied_tools,
            max_features=min(self.max_features, other.max_features),
            max_response_bytes=min(self.max_response_bytes, other.max_response_bytes),
            **self._confirmation_combined_with(other),
        )

    def _confirmation_combined_with(self, other: AgentSafetyPolicy) -> dict[str, Any]:
        """Return the settings that ask every policy requiring confirmation, and never replace this gate."""
        both_gates_apply = (
            self.require_confirmation_for_mutations
            and other.require_confirmation_for_mutations
            and self._can_confirm
            and other._can_confirm
            and self._confirmation_gate != other._confirmation_gate
        )
        if both_gates_apply:
            return {
                "require_confirmation_for_mutations": True,
                "confirmation_token": None,
                "confirmation_callback": lambda request: (
                    self._is_confirmed(request) and other._is_confirmed(request)
                ),
            }
        gate_owner = self if self.require_confirmation_for_mutations else other
        return {
            "require_confirmation_for_mutations": gate_owner.require_confirmation_for_mutations,
            "confirmation_token": gate_owner.confirmation_token,
            "confirmation_callback": gate_owner.confirmation_callback,
        }

    @property
    def _confirmation_gate(self) -> ConfirmationCallback | str | None:
        return self.confirmation_token if self.confirmation_callback is None else self.confirmation_callback

    @property
    def _can_confirm(self) -> bool:
        return self._confirmation_gate is not None

    def _is_confirmed(self, request: ConfirmationRequest) -> bool:
        if self.confirmation_callback is not None:
            return bool(self.confirmation_callback(request))
        return (
            self.confirmation_token is not None
            and request.confirmation_token is not None
            and hmac.compare_digest(request.confirmation_token, self.confirmation_token)
        )

    def validate_origin(self, url: str, tool_name: str = "") -> str:
        """Validate a target URL against scheme, SSRF, and origin allowlist rules."""
        parts = urlsplit(url.strip())
        if parts.username is not None or parts.password is not None or "@" in parts.netloc:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.SSRF_BLOCKED,
                    tool_name=tool_name,
                    message="Target URL must not embed userinfo credentials.",
                    guidance="Remove embedded credentials from the base URL and use AuthProvider or api_key.",
                )
            )
        try:
            origin = _normalize_origin(url)
        except ValueError as exc:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.ORIGIN_NOT_ALLOWED,
                    tool_name=tool_name,
                    message=str(exc),
                    guidance="Configure the client with a valid https:// base URL.",
                )
            ) from exc
        allowed = self._normalized_allowed_origins()
        if allowed is not None and origin not in allowed:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.ORIGIN_NOT_ALLOWED,
                    tool_name=tool_name,
                    message=f"Origin {origin!r} is not in AgentSafetyPolicy.allowed_origins.",
                    guidance="Use an approved Honua origin or add this origin explicitly to allowed_origins.",
                )
            )
        self._check_scheme_and_network(_OriginCheck(parts, origin, allowed, tool_name))
        return origin

    def authorize(self, spec: ToolPolicyTarget, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Authorize a tool call and return sanitized, limit-bounded arguments."""
        self._require_permitted(spec)
        raw_token = arguments.get(CONFIRMATION_ARGUMENT)
        provided_token = raw_token if isinstance(raw_token, str) else None
        cleaned_args = {key: value for key, value in arguments.items() if key != CONFIRMATION_ARGUMENT}
        if self._is_mutating(spec) and self.require_confirmation_for_mutations:
            request = ConfirmationRequest(
                tool_name=spec.name,
                effect=spec.effect,
                arguments=sanitize_data(cleaned_args),
                confirmation_token=provided_token,
            )
            self._verify_confirmation(request)
        return self._clamp_limits(spec.name, cleaned_args)

    def enforce_response_budget(self, tool_name: str, payload: Any) -> int:
        """Verify *payload* fits within ``max_response_bytes`` and return its byte size."""
        size = measure_json_bytes(payload)
        if size > self.max_response_bytes:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.RESPONSE_TOO_LARGE,
                    tool_name=tool_name,
                    message=(
                        f"Tool {tool_name!r} response ({size} bytes) exceeds "
                        f"policy limit ({self.max_response_bytes} bytes)."
                    ),
                    guidance="Narrow the query using a selective where clause, fewer out_fields, or a smaller limit.",
                    details={"response_bytes": size, "max_response_bytes": self.max_response_bytes},
                )
            )
        return size

    def _is_mutating(self, spec: ToolPolicyTarget) -> bool:
        return spec.mutating or spec.effect is not ToolEffect.READ

    def _normalized_allowed_origins(self) -> frozenset[str] | None:
        if self.allowed_origins is None:
            return None
        return frozenset(_normalize_origin(item) for item in self.allowed_origins)

    def _check_scheme_and_network(self, check: _OriginCheck) -> None:
        explicitly_allowed = check.allowed is not None and check.origin in check.allowed
        scheme = check.parts.scheme.lower()
        http_blocked = scheme != "https" and not self.allow_private_networks and not explicitly_allowed
        if scheme not in {"https", "http"} or http_blocked:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.SSRF_BLOCKED,
                    tool_name=check.tool_name,
                    message=f"Scheme {scheme!r} is blocked by AgentSafetyPolicy.",
                    guidance="Use an https:// Honua server URL or explicitly allow the origin in AgentSafetyPolicy.",
                )
            )
        host = check.parts.hostname or ""
        if not self.allow_private_networks and not explicitly_allowed:
            if _is_private_or_reserved_host(host):
                raise AgentSafetyViolation(
                    SafetyViolationInfo(
                        code=SafetyViolationCode.SSRF_BLOCKED,
                        tool_name=check.tool_name,
                        message=f"Host {host!r} targets a private, loopback, or link-local network address.",
                        guidance="Use a public Honua origin, or opt in with allow_private_networks=True for local dev.",
                    )
                )
            if self.dns_resolver is not None:
                _validate_resolved_ips(host, check.tool_name, self.dns_resolver)

    def _require_permitted(self, spec: ToolPolicyTarget) -> None:
        """Raise unless the tool lists and ``allow_mutations`` permit *spec*, whatever its arguments are."""
        if spec.name in self.denied_tools:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.TOOL_DENIED,
                    tool_name=spec.name,
                    message=f"Tool {spec.name!r} is explicitly denied by policy.",
                    guidance="Choose an allowed read-only tool or update AgentSafetyPolicy.denied_tools.",
                )
            )
        if self.allowed_tools is not None and spec.name not in self.allowed_tools:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.TOOL_NOT_ALLOWED,
                    tool_name=spec.name,
                    message=f"Tool {spec.name!r} is not in AgentSafetyPolicy.allowed_tools.",
                    guidance="Inspect available tools with list_tools() or add the tool to allowed_tools.",
                )
            )
        if self._is_mutating(spec) and not self.allow_mutations:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.MUTATION_DISABLED,
                    tool_name=spec.name,
                    message=f"Tool {spec.name!r} is mutating while allow_mutations is False.",
                    guidance="Enable AgentSafetyPolicy(allow_mutations=True) with confirmation.",
                )
            )

    def _verify_confirmation(self, request: ConfirmationRequest) -> None:
        if self._is_confirmed(request):
            return
        if self.confirmation_callback is not None:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.CONFIRMATION_REJECTED,
                    tool_name=request.tool_name,
                    message=f"Confirmation callback rejected mutating tool {request.tool_name!r}.",
                    guidance="Obtain explicit user approval before retrying this mutating tool.",
                )
            )
        if self.confirmation_token is not None:
            raise AgentSafetyViolation(
                SafetyViolationInfo(
                    code=SafetyViolationCode.CONFIRMATION_REJECTED,
                    tool_name=request.tool_name,
                    message=f"Missing or invalid confirmation_token for mutating tool {request.tool_name!r}.",
                    guidance="Supply the approved confirmation_token from the host confirmation flow.",
                )
            )
        raise AgentSafetyViolation(
            SafetyViolationInfo(
                code=SafetyViolationCode.CONFIRMATION_REQUIRED,
                tool_name=request.tool_name,
                message=f"Mutating tool {request.tool_name!r} requires confirmation_callback or confirmation_token.",
                guidance="Configure confirmation_callback or confirmation_token on AgentSafetyPolicy.",
            )
        )

    def _clamp_limits(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        bounded = dict(arguments)
        for key in LIMIT_ARGUMENTS:
            if key not in bounded or bounded[key] is None:
                continue
            raw_val = bounded[key]
            if isinstance(raw_val, bool) or not isinstance(raw_val, int) or raw_val < 1:
                raise AgentSafetyViolation(
                    SafetyViolationInfo(
                        code=SafetyViolationCode.INVALID_ARGUMENT,
                        tool_name=tool_name,
                        message=f"Argument {key!r} must be a positive integer.",
                        guidance=f"Provide an integer between 1 and {self.max_features} for {key!r}.",
                    )
                )
            if raw_val > self.max_features:
                bounded[key] = self.max_features
        return bounded
