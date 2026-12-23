"""The one check that an agent's tool call passes before anything is sent."""

from __future__ import annotations

import difflib
import json
import math
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

from ._safety import CONFIRMATION_ARGUMENT, AgentSafetyPolicy
from ._schemas import ToolSpec

_KEYWORDS_THAT_DECLARE_MORE_ARGUMENTS = (
    "patternProperties",
    "allOf",
    "anyOf",
    "oneOf",
    "if",
    "$ref",
    "$dynamicRef",
    "dependentSchemas",
    "propertyNames",
)
_LONGEST_TEXT_TO_INTERPRET = 200


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_float(value: Any) -> bool:
    return isinstance(value, float) and math.isfinite(value)


_MATCHES_TYPE: Mapping[str, Callable[[Any], bool]] = {
    "string": lambda value: isinstance(value, str),
    "boolean": lambda value: isinstance(value, bool),
    "integer": _is_integer,
    "number": lambda value: _is_integer(value) or _is_finite_float(value),
    "array": lambda value: isinstance(value, Sequence) and not isinstance(value, (str, bytes)),
    "object": lambda value: isinstance(value, Mapping),
    "null": lambda value: value is None,
}


def authorize_call(policy: AgentSafetyPolicy, spec: ToolSpec, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Return the arguments to run *spec* with, once *policy* permits the call and they match its schema.

    Raises :class:`ValueError` that names every wrong argument. A person is asked to confirm a
    call only after its arguments are known to be valid.
    """
    policy._require_permitted(spec)
    _require_valid_arguments(spec, arguments)
    return policy.authorize(spec, arguments)


def _require_valid_arguments(spec: ToolSpec, arguments: Mapping[str, Any]) -> None:
    sent = {str(name): value for name, value in arguments.items() if name != CONFIRMATION_ARGUMENT}
    schema = spec.input_schema
    problems = [*_member_problems("", schema, sent)]
    if _lists_every_argument(schema):
        problems += _unknown_member_problems("", schema, sent)
    if problems:
        raise ValueError(f"{' '.join(problems)} {_describe_arguments(spec)}")


def _lists_every_argument(schema: Mapping[str, Any]) -> bool:
    """Return whether an undeclared argument is a mistake.

    Many servers leave ``additionalProperties`` out, so the declared arguments count as the
    complete list unless the schema says otherwise.
    """
    if "additionalProperties" in schema:
        return _is_closed(schema)
    return bool(_properties(schema)) and not any(key in schema for key in _KEYWORDS_THAT_DECLARE_MORE_ARGUMENTS)


def _is_closed(schema: Mapping[str, Any]) -> bool:
    return schema.get("additionalProperties") is False and "patternProperties" not in schema


def _properties(schema: Mapping[str, Any]) -> Mapping[str, Any]:
    properties = schema.get("properties")
    return properties if isinstance(properties, Mapping) else {}


def _required_names(schema: Mapping[str, Any]) -> list[str]:
    required = schema.get("required")
    return list(required) if isinstance(required, (list, tuple)) else []


def _member_problems(prefix: str, schema: Mapping[str, Any], members: Mapping[str, Any]) -> Iterator[str]:
    """Report missing and mistyped members. An optional member sent as null counts as left out."""
    properties = _properties(schema)
    for name in _required_names(schema):
        accepts_null = name in members and not any(_value_problems(name, properties.get(name), None))
        if members.get(name) is None and not accepts_null:
            yield f"Argument {prefix + name!r} is required."
    for name, value in members.items():
        if value is not None:
            yield from _value_problems(prefix + name, properties.get(name, schema.get("additionalProperties")), value)


def _unknown_member_problems(prefix: str, schema: Mapping[str, Any], members: Mapping[str, Any]) -> Iterator[str]:
    properties = _properties(schema)
    for name in members:
        if name not in properties:
            closest = _closest_name(name, properties)
            suggestion = f" Did you mean {prefix + closest!r}?" if closest is not None else ""
            yield f"Unknown argument {prefix + name!r}.{suggestion}"


def _value_problems(path: str, schema: Any, value: Any) -> Iterator[str]:
    if not isinstance(schema, Mapping):
        return
    choices = schema.get("enum")
    if not _has_declared_type(schema, value):
        expected = " or ".join(_declared_types(schema))
        yield f"Argument {path!r} must be of type {expected}.{_suggest_value(schema, value)}"
    elif isinstance(choices, (list, tuple)) and value not in choices:
        yield f"Argument {path!r} must be one of {json.dumps(list(choices))}.{_suggest_choice(choices, value)}"
    elif isinstance(value, Mapping):
        yield from _member_problems(f"{path}.", schema, value)
        if _is_closed(schema):
            yield from _unknown_member_problems(f"{path}.", schema, value)
    elif _MATCHES_TYPE["array"](value):
        for index, item in enumerate(value):
            yield from _value_problems(f"{path}[{index}]", schema.get("items"), item)
    elif _MATCHES_TYPE["number"](value):
        yield from _range_problems(path, schema, value)


def _accept_anything(_value: Any) -> bool:
    return True


def _has_declared_type(schema: Mapping[str, Any], value: Any) -> bool:
    types = _declared_types(schema)
    return not types or any(_MATCHES_TYPE.get(name, _accept_anything)(value) for name in types)


def _declared_types(schema: Mapping[str, Any]) -> list[str]:
    declared = schema.get("type")
    if isinstance(declared, str):
        return [declared]
    return [str(name) for name in declared] if isinstance(declared, (list, tuple)) else []


def _range_problems(path: str, schema: Mapping[str, Any], value: float) -> Iterator[str]:
    minimum, maximum = schema.get("minimum"), schema.get("maximum")
    if isinstance(minimum, (int, float)) and value < minimum:
        yield f"Argument {path!r} must be at least {minimum}."
    if isinstance(maximum, (int, float)) and value > maximum:
        yield f"Argument {path!r} must be at most {maximum}."


def _closest_name(name: str, properties: Mapping[str, Any]) -> str | None:
    """Return the declared argument that is spelled like *name*, or else the one whose description uses the word."""
    similar = difflib.get_close_matches(name.lower(), list(properties), n=1)
    if similar:
        return similar[0]
    word = re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE)
    described = (
        declared
        for declared, definition in properties.items()
        if isinstance(definition, Mapping) and word.search(str(definition.get("description", "")))
    )
    return next(described, None)


def _suggest_value(schema: Mapping[str, Any], value: Any) -> str:
    for candidate in _other_readings(value):
        if _has_declared_type(schema, candidate) and not any(_value_problems("", schema, candidate)):
            return f" Did you mean {json.dumps(candidate)}?"
    return ""


def _other_readings(value: Any) -> Iterator[Any]:
    """Yield what the sender of a mistyped *value* may have meant."""
    if isinstance(value, (int, float)):
        yield json.dumps(value)
    elif isinstance(value, str) and len(value) <= _LONGEST_TEXT_TO_INTERPRET:
        for text in (value, value.lower()):
            try:
                yield json.loads(text)
            except ValueError:
                continue
        yield [value]


def _suggest_choice(choices: Sequence[Any], value: Any) -> str:
    similar = difflib.get_close_matches(str(value), [choice for choice in choices if isinstance(choice, str)], n=1)
    return f" Did you mean {json.dumps(similar[0])}?" if similar else ""


def _describe_arguments(spec: ToolSpec) -> str:
    required = _required_names(spec.input_schema)
    names = [f"{name} (required)" if name in required else name for name in _properties(spec.input_schema)]
    if not names:
        return f"Tool {spec.name!r} takes no arguments."
    return f"Valid arguments of {spec.name!r}: {', '.join(names)}."


__all__ = ["authorize_call"]
