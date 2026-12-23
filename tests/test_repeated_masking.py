"""Masking a value again changes nothing, whatever the value holds, and ends for any text."""

from __future__ import annotations

from collections.abc import Callable
from itertools import product

import pytest

from honua_sdk import _redaction
from honua_sdk._redaction import REDACTED, redact_audit_text, redact_text, redact_url

_SECRET = "s3cr3t-V9"
_NAMES_BEFORE_A_VALUE = ("password", "?token", "#Authorization", "Cookie", "Authorization: Bearer", "/srv/a.shp?api_key")
_SEPARATORS = ("=", ": ", ':"', "='", '=\\"')
_VALUE_PARTS = (_SECRET, REDACTED, "&", "'", '"', "`", ";", ")", "]", "\\", " ", "\n", ">", "/", "AKIA0123456789ABCDEF")


@pytest.mark.parametrize("mask", [redact_text, redact_url, redact_audit_text])
def test_masking_any_masked_value_changes_nothing(mask: Callable[[str], str]) -> None:
    values = ["".join(parts) for length in (1, 2, 3) for parts in product(_VALUE_PARTS, repeat=length)]
    texts = map("".join, product(_NAMES_BEFORE_A_VALUE, _SEPARATORS, values))
    changed = {text: masked for text in texts if mask(masked := mask(text)) != masked}
    assert dict(list(changed.items())[:10]) == {}


@pytest.mark.parametrize("value", [f"key-{REDACTED}", f"{REDACTED}{REDACTED}", f"\\{REDACTED}"])
def test_a_marker_inside_a_value_keeps_its_own_bracket(value: str) -> None:
    assert redact_text(f"[api_key: {value}]") == f"[api_key: {REDACTED}]"


@pytest.mark.parametrize("secret", ["[REDACTED", "REDACTED", "RED", REDACTED, "]"])
def test_a_credential_that_resembles_the_marker_leaves_the_marker_whole(secret: str) -> None:
    masked = redact_text(f"rejected {secret}", [secret])
    assert masked == f"rejected {REDACTED}"
    assert redact_text(masked, [secret]) == masked


@pytest.mark.parametrize("secret", [f"top{REDACTED}secret", f"{REDACTED}{REDACTED}"])
def test_a_credential_that_contains_the_marker_is_masked(secret: str) -> None:
    assert redact_text(f"rejected {secret}", [secret]) == f"rejected {REDACTED}"


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        ("Authorization: " + "a " * 5000, f"Authorization: {REDACTED} "),
        ("Cookie: " + "token=password: 'password: '" * 5000, REDACTED),
    ],
    ids=["unknown-scheme", "nested-assignments"],
)
def test_masking_long_text_takes_a_bounded_number_of_passes(
    text: str, masked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    passes: list[int] = []
    mask_once = _redaction._mask_text_once
    monkeypatch.setattr(_redaction, "_mask_text_once", lambda current: passes.append(1) or mask_once(current))
    assert redact_text(text) == masked
    assert len(passes) <= _redaction._MAX_PASSES


def test_a_second_authorization_on_the_line_is_masked() -> None:
    text = f"Authorization: Bearer {_SECRET} then Authorization: Bearer {_SECRET}"
    assert redact_text(text) == f"Authorization: Bearer {REDACTED} then Authorization: Bearer {REDACTED}"
