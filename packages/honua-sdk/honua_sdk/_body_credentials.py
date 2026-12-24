"""Whether the body of a request holds a credential."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from ._foreign_redirects import is_position_in_list, takes_feature_data
from ._json_parse_errors import JSON_PARSE_ERRORS
from ._redaction import authorizes_a_request, is_credential_name

#: Names such as ``secretReference`` and ``credentialMode``, which say where a credential is kept or what kind it is.
_DESCRIBES_A_CREDENTIAL = re.compile(
    r"(?:references?|refs?|ids?|names?|types?|modes?|kinds?|providers?|sources?|stores?|status|url|endpoint|at|utc)$"
)
_FEATURE_DATA = frozenset({"attributes", "properties"})


def body_holds_credential(request: Mapping[str, Any], path: str) -> bool:
    """Return whether the JSON document in *request*, the arguments of an HTTP call, holds a credential.

    *path* is the path of the call below the base URL of the client. A credential is a field
    with the name of one, or a web address that carries one. The attributes of a feature are
    the caller's data, whatever their names. The ``token`` in a search is the position at
    which its next page starts.
    """
    if takes_feature_data(path):
        return False
    pending = [_without_position(request.get("json"), path), _without_position(_parsed(request.get("content")), path)]
    while pending:
        value = pending.pop()
        if isinstance(value, Mapping):
            is_feature = value.get("type") == "Feature"
            for name, member in value.items():
                if is_feature and name in _FEATURE_DATA:
                    continue
                if _has_text(member) and _holds_credential(str(name)):
                    return True
                pending.append(member)
        elif isinstance(value, list | tuple):
            pending.extend(value)
        elif isinstance(value, str) and _is_address_with_credential(value):
            return True
    return False


def _is_address_with_credential(text: str) -> bool:
    if not text.lower().startswith(("https://", "http://")):
        return False
    try:
        address = urlsplit(text)
    except ValueError:
        return False
    return "@" in address.netloc or any(authorizes_a_request(name) for name, _ in parse_qsl(address.query))


def _without_position(document: Any, path: str) -> Any:
    if not isinstance(document, Mapping):
        return document
    return {name: member for name, member in document.items() if not is_position_in_list(str(name), path)}


def _has_text(value: Any) -> bool:
    texts = value if isinstance(value, list | tuple) else [value]
    return any(isinstance(text, str) and text for text in texts)


def _holds_credential(name: str) -> bool:
    joined = re.sub(r"[^a-z]", "", name.lower())
    return is_credential_name(name) and _DESCRIBES_A_CREDENTIAL.search(joined) is None


def _parsed(content: Any) -> Any:
    """The document in *content*, or ``None`` when it is not JSON that has fields."""
    if not isinstance(content, str | bytes) or content.lstrip()[:1] not in ("{", "[", b"{", b"["):
        return None
    try:
        return json.loads(content)
    except JSON_PARSE_ERRORS:
        return None


__all__ = ["body_holds_credential"]
