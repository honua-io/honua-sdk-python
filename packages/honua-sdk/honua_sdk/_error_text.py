"""What the server explained in an error body, as text for an exception."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

from ._redaction import redact_text


def error_details(body: object) -> tuple[str, ...]:
    """Return every explanation that an error body gives besides its message, with credentials masked."""
    if not isinstance(body, Mapping):
        return ()
    error = body.get("error")
    source = error if isinstance(error, Mapping) else body
    errors = source.get("errors") or body.get("errors")
    texts = [
        *_text_items(source.get("details")),
        *_text_items(source.get("detail")),
        *_field_texts(errors),
        *_text_items(errors),
    ]
    return tuple(redact_text(text) for text in texts)


def explained_message(message: str, details: tuple[str, ...]) -> str:
    """Return *message* followed by each of *details* that it does not already contain."""
    unsaid = [detail for detail in details if detail not in message]
    if not unsaid:
        return message
    separator = " " if message.endswith((".", "!", "?")) else ": "
    return f"{message}{separator}{' '.join(unsaid)}"


def _field_texts(errors: object) -> Iterator[str]:
    if isinstance(errors, Mapping):
        for field, messages in errors.items():
            yield from _placed_texts(str(field), messages)
    elif isinstance(errors, list):
        for failure in errors:
            if isinstance(failure, Mapping):
                places = [*_text_items(failure.get("path")), *_text_items(failure.get("fieldId")), ""]
                yield from _placed_texts(places[0], failure.get("message"))


def _placed_texts(place: str, messages: object) -> Iterator[str]:
    for message in _text_items(messages):
        # Masked before the place goes in front: a place such as "api_key" would
        # otherwise take the first word of the message as its value and end the search.
        masked = redact_text(message)
        yield f"{place}: {masked}" if place else masked


def _text_items(value: object) -> list[str]:
    items = value if isinstance(value, list) else [value]
    return [item for item in items if isinstance(item, str) and item]
