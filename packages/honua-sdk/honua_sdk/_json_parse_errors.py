"""What a JSON parser raises for text that came from outside."""

from __future__ import annotations

#: Text that is not JSON, and JSON that is nested more deeply than Python can follow.
JSON_PARSE_ERRORS = (ValueError, RecursionError)

__all__ = ["JSON_PARSE_ERRORS"]
