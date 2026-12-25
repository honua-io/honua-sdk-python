"""The one definition of what a credential looks like and how every Honua package masks it.

Exceptions, logs, diagnostics, scene errors, agent tools and the ``honua-gp`` audit log all
redact through this module, so a credential is masked the same way wherever it could appear.
Masking always leaves :data:`REDACTED` in place of the value; :func:`redact_document` also
returns the names of the masked fields.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from functools import reduce
from typing import Any, NamedTuple
from urllib.parse import quote, unquote, urlsplit

from ._custom_credential_headers import is_marked_credential_header

REDACTED = "[REDACTED]"

_CREDENTIAL_PHRASE = re.compile(
    r"passw(?:or)?d|passphrase|credential|cookie|bearer|authorization|token|secret(?!ar[yi])"
    r"|(?:api|access|private|auth)key|connection(?:string|uri)"
)
_CREDENTIAL_WORD = re.compile(r"^dsn|dsn$|pwd$")
_ORDINARY_TOKEN_USE = re.compile(
    r"(?:^tokens|tokenendpoint|tokens?counts?|(?:max|min|total|prompt|completion|input|output)tokens"
    r"|(?:change|continuation|cursor|delta|next|page|resume|resumption|skip|start|sync)tokens?)$"
)
_SIGN_IN_WORD = re.compile(r"auth(?!or(?!i[sz]))")
_SIGN_IN_DESCRIPTION = re.compile(r"(?:auth(?:entication)?(?:methods?|mode|schemes?|type)|authenticat(?:e|ed|ion))$")
_SIGNATURE_PARAMETERS = frozenset(
    {
        "sig",
        "signature",
        "xamzcredential",
        "xamzsecuritytoken",
        "xamzsignature",
        "xgoogcredential",
        "xgoogsignature",
    }
)
_NAME_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")

_TRAILING_PUNCTUATION = ")]}.,;:!\\"
_USERINFO = re.compile(r"(?<![\w+.-])([a-z][a-z0-9+.-]*+://)[^/\s?#'\"<>]+@", re.IGNORECASE)
_TEXT_PARAMETER = re.compile(r"([?&#])([\w.~%-]++)=([^&#\s'\"`<>]+)")
_URL_PARAMETER = re.compile(r"([?&#])([^=&#]*+)=([^&#]+)")
_AUTHORIZATION = re.compile(
    r"(?<![\w-])((?:proxy-)?authorization\\?[\"']?\s*[:=]\s*\\?[\"']?)"
    r"(?:((?:digest|aws4-hmac-sha256)[ \t]+)[^\r\n]+"
    r"|((?:basic|bearer|api-?key|negotiate|token)[ \t]+\\?[\"'`<]?)([^\s'\"`<>]+)"
    r"|([^\s'\"`<>]+(?:[ \t]+[^\s'\"`<>]+)*+))",
    re.IGNORECASE,
)
_COOKIE = re.compile(r"(?<![\w-])((?:set-)?cookie\s*:\s*)([^\r\n'\"]+)", re.IGNORECASE)
_SCHEME_TOKEN = re.compile(r"\b(bearer|basic)(\s+\\?[\"'`<]?)(?![\w-]+=[\"'])([^\s'\"`<>,;]+)", re.IGNORECASE)
_ASSIGNED_NAME = re.compile(r"(?<![\w.-])([a-z_][\w.-]*+)\\?[\"']?\s*[:=]\s*", re.IGNORECASE)
_ASSIGNED_VALUE = re.compile(
    r"(?P<quote>[\"'`])(?:(?!(?P=quote))[^\\\r\n]|\\.)*+(?P<closing>(?P=quote))?"
    r"|(?P<escaped_quote>\\[\"'])(?:\\\\\\[\"']|(?!(?P=escaped_quote))[^\r\n])*+(?P<escaped_closing>(?P=escaped_quote))?"
    r"|(?!(?:bearer|basic)\s)(?:[^\s&'\"`<>;]|'(?=[^\s&'\"`<>;,.:)}\]]))+",
    re.IGNORECASE,
)
_SELF_IDENTIFYING_CREDENTIAL = re.compile(
    r"(?<![0-9A-Za-z])(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Za-z])|\beyJ[\w-]{5,}+\.[\w-]{5,}+\.[\w-]++"
)
_FEATURE_DATA_MEMBERS = frozenset({"attributes", "properties", "geometry", "id"})
_MIN_ALPHABETIC_BEARER_LENGTH = 6
_MIN_BASIC_LENGTH = 4
_LONG_BEARER_LENGTH = 20
_MAX_PASSES = 20


class RedactedDocument(NamedTuple):
    """A masked copy of a document and the names of the fields that were masked."""

    value: Any
    masked_fields: tuple[str, ...]


def is_credential_name(name: str) -> bool:
    """Return whether a field, header, or parameter called *name* holds a credential.

    A credential term counts wherever it stands in the name, so ``api_key``, ``dbPassword`` and
    ``authorization_header_value`` match. ``ROADSNAME`` and ``SECRETARY`` only share letters with
    a term. A name that ends as ``token_count``, ``nextPageToken``, ``token_endpoint`` or
    ``auth_type`` does holds a quantity, a position in a list, an address or a way to sign in.
    """
    words = [word.lower() for word in _NAME_WORD.findall(name)]
    joined = "".join(words)
    if is_marked_credential_header(name) or _CREDENTIAL_PHRASE.search(_ORDINARY_TOKEN_USE.sub("", joined)):
        return True
    if any(_CREDENTIAL_WORD.search(word) for word in words):
        return True
    return _SIGN_IN_DESCRIPTION.search(joined) is None and any(_SIGN_IN_WORD.search(word) for word in words)


def is_credential_header(name: str) -> bool:
    """Return whether a header called *name* holds a credential.

    Gateways take keys under many names, so every header that ends in ``-Key`` or names a
    session counts, apart from ``Idempotency-Key`` and the keys of caches.
    """
    lowered = name.lower()
    is_key = lowered.endswith("-key") and lowered not in {"idempotency-key", "surrogate-key", "x-cache-key"}
    return is_key or "session" in lowered or is_credential_name(name)


def is_signature_parameter(name: str) -> bool:
    """Return whether *name* is a query parameter that authorizes a pre-signed URL."""
    return re.sub(r"[^a-z]", "", name.lower()) in _SIGNATURE_PARAMETERS


def redact_text(text: str, secrets: Sequence[str] = ()) -> str:
    """Mask credentials in free text, plus each caller-known value in *secrets*."""
    known_values = [form for secret in secrets if secret for form in (secret, quote(secret, safe=""))]
    return _mask_until_stable(text, lambda current: _mask_text_once(reduce(_mask_known_value, known_values, current)))


def _mask_known_value(text: str, secret: str) -> str:
    """Replace *secret* wherever it stands, but never a part of a marker."""
    if REDACTED in secret:
        return text.replace(secret, REDACTED)
    return REDACTED.join(part.replace(secret, REDACTED) for part in text.split(REDACTED))


def _mask_until_stable(text: str, mask_once: Callable[[str], str]) -> str:
    """Apply *mask_once* until it changes nothing, so that masking the result again changes nothing.

    Text that is still changing after :data:`_MAX_PASSES` is masked whole, which bounds the time.
    """
    for _ in range(_MAX_PASSES):
        masked = mask_once(text)
        if masked == text:
            return text
        text = masked
    return REDACTED


def _mask_text_once(text: str) -> str:
    redacted = _USERINFO.sub(rf"\1{REDACTED}@", text)
    redacted = _TEXT_PARAMETER.sub(_mask_parameter, redacted)
    redacted = _AUTHORIZATION.sub(_mask_authorization, redacted)
    redacted = _COOKIE.sub(lambda match: match.group(1) + REDACTED, redacted)
    redacted = _mask_assignments(redacted)
    redacted = _SCHEME_TOKEN.sub(_mask_scheme_token, redacted)
    return _SELF_IDENTIFYING_CREDENTIAL.sub(REDACTED, redacted)


def redact_url(url: str) -> str:
    """Mask userinfo and credential parameters of a string known to be one URL."""
    return _mask_until_stable(url, lambda text: redact_text(_URL_PARAMETER.sub(_mask_whole_parameter, text)))


def contains_credential(text: str) -> bool:
    """Return whether :func:`redact_text` would mask anything in *text*."""
    return redact_text(text) != text


def redact_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Return *headers* without the ones that hold credentials, with the remaining values masked."""
    return {name: redact_text(value) for name, value in (headers or {}).items() if not is_credential_header(name)}


def text_leaf_masker(secrets: Sequence[str]) -> Callable[[Any], Any]:
    """Return a leaf masker for :func:`redact_document` that also masks caller-known *secrets*."""

    def mask_leaf(value: Any) -> Any:
        if isinstance(value, (bytes, bytearray, memoryview)):
            decoded = bytes(value).decode(errors="surrogateescape")
            encoded = redact_text(decoded, secrets).encode(errors="surrogateescape")
            return bytearray(encoded) if isinstance(value, bytearray) else encoded
        return redact_text(value, secrets) if isinstance(value, str) else value

    return mask_leaf


_mask_text_leaf = text_leaf_masker(())


def redact_document(document: Any, mask_leaf: Callable[[Any], Any] = _mask_text_leaf) -> RedactedDocument:
    """Mask credential fields and credentials embedded in strings anywhere in *document*.

    *mask_leaf* handles each value that is neither a mapping nor a list.
    """
    return _walk_document(document, _DocumentWalk(mask_leaf))


def redact_document_around_features(document: Any) -> RedactedDocument:
    """Mask *document* but return the attributes and geometry of its features untouched.

    Their names and values are the caller's data.
    """
    return _walk_document(document, _FeatureKeepingWalk(_mask_text_leaf))


def _walk_document(document: Any, walk: _DocumentWalk) -> RedactedDocument:
    try:
        return RedactedDocument(walk.visit(document, ""), tuple(walk.masked_fields))
    except RecursionError:
        return RedactedDocument("[nested too deeply to show]", tuple(walk.masked_fields))


class _DocumentWalk:
    def __init__(self, mask_leaf: Callable[[Any], Any]) -> None:
        self._mask_leaf = mask_leaf
        self.masked_fields: dict[str, None] = {}

    def visit(self, value: Any, path: str) -> Any:
        if isinstance(value, Mapping):
            return {redact_text(str(key)): self.visit_member(str(key), item, path) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.visit(item, f"{path}[]") for item in value]
        if isinstance(value, (set, frozenset)):
            return type(value)(self._visit_set_item(item, f"{path}[]") for item in value)
        masked = self._mask_leaf(value)
        if isinstance(value, (str, bytes, bytearray, memoryview)) and masked != value:
            self.masked_fields[path] = None
        return masked

    def _visit_set_item(self, value: Any, path: str) -> Any:
        if isinstance(value, tuple):
            return tuple(self._visit_set_item(item, f"{path}[]") for item in value)
        if isinstance(value, frozenset):
            return frozenset(self._visit_set_item(item, f"{path}[]") for item in value)
        if isinstance(value, (list, set)):
            return tuple(self._visit_set_item(item, f"{path}[]") for item in value)
        return self.visit(value, path)

    def visit_member(self, name: str, value: Any, parent: str) -> Any:
        safe_name = redact_text(name)
        path = f"{parent}.{safe_name}" if parent else safe_name
        if is_credential_name(name) and value is not None and value != "" and not isinstance(value, bool):
            self.masked_fields[path] = None
            return REDACTED
        return self.visit(value, path)


class _FeatureKeepingWalk(_DocumentWalk):
    def visit(self, value: Any, path: str) -> Any:
        if isinstance(value, Mapping) and value.get("type") == "Feature":
            return self._visit_feature(value, path)
        return super().visit(value, path)

    def visit_member(self, name: str, value: Any, parent: str) -> Any:
        if name != "features" or not isinstance(value, (list, tuple)):
            return super().visit_member(name, value, parent)
        path = f"{parent}.{name}[]" if parent else f"{name}[]"
        return [
            self._visit_feature(item, path) if isinstance(item, Mapping) else self.visit(item, path) for item in value
        ]

    def _visit_feature(self, feature: Mapping[Any, Any], path: str) -> dict[str, Any]:
        return {
            str(key): item if key in _FEATURE_DATA_MEMBERS else self.visit_member(str(key), item, path)
            for key, item in feature.items()
        }


def _mask(value: str) -> str:
    """Replace *value* with the marker, keeping punctuation that closes the surrounding text."""
    _, marker, unmasked = value.rpartition(REDACTED)
    credential = unmasked.rstrip(_TRAILING_PUNCTUATION)
    if not marker and not credential:
        return value
    return REDACTED + unmasked[len(credential) :]


def _mask_parameter(match: re.Match[str]) -> str:
    separator, name, value = match.groups()
    return f"{separator}{name}={_mask(value)}" if authorizes_a_request(name) else match.group(0)


def _mask_whole_parameter(match: re.Match[str]) -> str:
    separator, name, _ = match.groups()
    return f"{separator}{name}={REDACTED}" if authorizes_a_request(name) else match.group(0)


def authorizes_a_request(encoded_name: str) -> bool:
    """Return whether the query parameter *encoded_name* holds a credential or the signature of a pre-signed URL."""
    name = unquote(encoded_name)
    return is_credential_name(name) or is_signature_parameter(name)


def _mask_authorization(match: re.Match[str]) -> str:
    header, structured_scheme, scheme, credential, unknown_scheme = match.groups()
    if structured_scheme:
        return f"{header}{structured_scheme}{REDACTED}"
    if scheme:
        return f"{header}{scheme}{_mask(credential)}"
    return f"{header}{_mask(unknown_scheme)}"


def _mask_assignments(text: str) -> str:
    """Mask each ``name=value`` whose name is a credential, wherever it sits inside another value."""
    parts: list[str] = []
    position = 0
    while (name := _ASSIGNED_NAME.search(text, position)) is not None:
        parts.append(text[position : name.end()])
        position = name.end()
        if not is_credential_name(name.group(1)) or name.group(1).lower().endswith("authorization"):
            continue
        value = _ASSIGNED_VALUE.match(text, position)
        if value is not None:
            parts.append(_mask_assigned_value(value))
            position = value.end()
    return "".join((*parts, text[position:]))


def _mask_assigned_value(match: re.Match[str]) -> str:
    opening = match["quote"] or match["escaped_quote"]
    if opening is None:
        return _mask(match.group(0))
    return f"{opening}{REDACTED}{match['closing'] or match['escaped_closing'] or ''}"


def _mask_scheme_token(match: re.Match[str]) -> str:
    scheme, space, token = match.groups()
    credential = token.rstrip(_TRAILING_PUNCTUATION)
    if scheme.lower() == "bearer":
        is_ordinary_word = not re.search(r"\w", credential) or (
            credential.isalpha()
            and (
                len(credential) < _MIN_ALPHABETIC_BEARER_LENGTH
                or (len(credential) < _LONG_BEARER_LENGTH and credential.istitle())
            )
        )
    else:
        is_ordinary_word = len(credential) < _MIN_BASIC_LENGTH or (
            credential.isalpha() and (credential.islower() or credential.isupper() or credential.istitle())
        )
    return match.group(0) if is_ordinary_word else f"{scheme}{space}{_mask(token)}"


_LOCAL_FILE_EXTENSIONS = (
    ".csv", ".dbf", ".fgdb", ".gdb", ".geojson", ".gpkg", ".json", ".lyr",
    ".lyrx", ".sde", ".shp", ".tif", ".tiff", ".xlsx", ".zip",
)
_URL_SCHEMES = frozenset({"http", "https", "ftp", "s3", "gs", "az", "file", "postgres", "postgresql"})
_WINDOWS_ABSOLUTE_PATH = re.compile(r"^[a-zA-Z]:[\\/]")
_LOCAL_PATH = "<local-path>"
_SECRET_WORD = re.compile(r"secret|password", re.IGNORECASE)
_MASKED_ASSIGNMENT = re.compile(rf"[\w.~%-]++\\?[\"']?\s*[:=]\s*\\?[\"'`]?{re.escape(REDACTED)}")


def redact_audit_text(value: str) -> str:
    """Mask credentials in one audited argument and hide the directories of local paths."""
    return _mask_until_stable(value, _mask_audit_text_once)


def _mask_audit_text_once(value: str) -> str:
    if looks_like_url(value):
        parsed = urlsplit(value)
        if parsed.scheme.casefold() == "file":
            return f"file://{redact_local_path(parsed.path)}"
        return redact_url(value)
    redacted = redact_text(value)
    if _SECRET_WORD.search(_MASKED_ASSIGNMENT.sub("", redacted)):
        return REDACTED
    return redact_local_path(redacted) if looks_like_local_path(redacted) else redacted


def looks_like_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme.casefold() in _URL_SCHEMES and bool(parsed.netloc or parsed.scheme == "file")


def looks_like_local_path(value: str) -> bool:
    if not value or "\n" in value:
        return False
    normalized = value.replace("\\", "/").casefold()
    return (
        _is_absolute_path(value)
        or normalized.endswith(_LOCAL_FILE_EXTENSIONS)
        or any(f"{extension}/" in normalized for extension in _LOCAL_FILE_EXTENSIONS)
    )


def redact_local_path(value: str) -> str:
    """Keep only the file name, or the geodatabase and dataset names, of an absolute path."""
    if not _is_absolute_path(value):
        return value
    compact = value.replace("\\", "/").rstrip("/")
    lowered = compact.casefold()
    for extension in (".gdb", ".sde"):
        marker = f"{extension}/"
        if marker in lowered:
            start = lowered.rfind("/", 0, lowered.index(marker)) + 1
            return f"{_LOCAL_PATH}/{compact[start:]}"
    basename = compact.rsplit("/", maxsplit=1)[-1]
    return f"{_LOCAL_PATH}/{basename}" if basename else _LOCAL_PATH


def _is_absolute_path(value: str) -> bool:
    return value.startswith(("/", "\\")) or _WINDOWS_ABSOLUTE_PATH.match(value) is not None
