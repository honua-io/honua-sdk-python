"""Evaluate a SQL ``where`` clause against the columns of one row."""

from __future__ import annotations

import operator
import re
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

Condition = Callable[[Mapping[str, Any]], bool | None]
_Operand = Callable[[Mapping[str, Any]], Any]

_TOKEN = re.compile(
    r"""\s*(?:
        (?P<text>'(?:[^']|'')*')
      | (?P<number>[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
      | (?P<quoted>"[^"]+")
      | (?P<word>[^\W\d]\w*)
      | (?P<symbol><>|!=|<=|>=|=|<|>|\(|\)|,)
    )""",
    re.VERBOSE,
)
_COMPARISONS: Mapping[str, Callable[[Any, Any], bool]] = {
    "=": operator.eq,
    "<>": operator.ne,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
_CONSTANTS = {"NULL": None, "TRUE": True, "FALSE": False}
_KEYWORDS = frozenset({"AND", "OR", "NOT", "IN", "IS", "LIKE", "BETWEEN", *_CONSTANTS})


def column_value(row: Mapping[str, Any], name: str) -> Any:
    """Return the value of a column, whose name is matched without regard to case; a missing value is ``None``."""
    if name not in row:
        folded = name.casefold()
        matches = [column for column in row if column.casefold() == folded]
        if len(matches) != 1:
            raise ValueError(f"The file has no column {name!r}. Its columns are {', '.join(map(str, row))}.")
        name = matches[0]
    value = row[name]
    return None if _is_missing(value) else value


def _is_missing(value: Any) -> bool:
    """Whether a value is null, which a data frame writes as a number or a time that differs from itself."""
    if value is None:
        return True
    try:
        return bool(operator.ne(value, value))
    except TypeError:
        return True


def as_instant(value: Any) -> datetime:
    """Return a date, an ISO 8601 text or Unix milliseconds as a time with an offset; without one it is UTC."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("/", "-"))
        except ValueError:
            raise ValueError(f"{value!r} is not a time.") from None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{value!r} is not a time.")
    return datetime.fromtimestamp(value / 1000, UTC)


def _compare(compare: Callable[[Any, Any], bool], left: Any, right: Any) -> bool | None:
    if left is None or right is None:
        return None
    if isinstance(left, date) or isinstance(right, date):
        left, right = as_instant(left), as_instant(right)
    if isinstance(left, str) != isinstance(right, str):
        raise ValueError(f"Cannot compare {left!r} with {right!r}.")
    if isinstance(left, float) or isinstance(right, float):
        left, right = _decimal_as_float(left), _decimal_as_float(right)
    return bool(compare(left, right))


def _decimal_as_float(value: Any) -> Any:
    return float(value) if isinstance(value, Decimal) else value


def _negated(condition: Condition) -> Condition:
    def evaluate(row: Mapping[str, Any]) -> bool | None:
        value = condition(row)
        return None if value is None else not value

    return evaluate


def _any_of(conditions: list[Condition]) -> Condition:
    def evaluate(row: Mapping[str, Any]) -> bool | None:
        values = [condition(row) for condition in conditions]
        return True if True in values else None if None in values else False

    return evaluate


def _all_of(conditions: list[Condition]) -> Condition:
    return _negated(_any_of([_negated(condition) for condition in conditions]))


def _comparison(symbol: str, left: _Operand, right: _Operand) -> Condition:
    return lambda row: _compare(_COMPARISONS[symbol], left(row), right(row))


def _like(value: _Operand, pattern: _Operand) -> Condition:
    def matches(text: Any, wildcard: Any) -> bool:
        if not isinstance(text, str) or not isinstance(wildcard, str):
            raise ValueError(f"LIKE needs text, not {text!r} and {wildcard!r}.")
        expression = "".join({"%": ".*", "_": "."}.get(character, re.escape(character)) for character in wildcard)
        return re.fullmatch(expression, text, re.DOTALL) is not None

    return lambda row: _compare(matches, value(row), pattern(row))


class _Parser:
    def __init__(self, clause: str) -> None:
        self._clause = clause
        self._tokens = self._tokenize(clause)
        self._next = 0

    def parse(self) -> Condition:
        condition = self._disjunction()
        if self._next < len(self._tokens):
            raise self._unreadable()
        return condition

    def _tokenize(self, clause: str) -> list[tuple[str, str]]:
        tokens: list[tuple[str, str]] = []
        position, end = 0, len(clause.rstrip())
        while position < end:
            token = _TOKEN.match(clause, position)
            if token is None:
                raise self._unreadable()
            kind = str(token.lastgroup)
            word = token[kind]
            is_keyword = kind == "word" and word.upper() in _KEYWORDS
            tokens.append(("keyword", word.upper()) if is_keyword else (kind, word))
            position = token.end()
        return tokens

    def _unreadable(self) -> ValueError:
        return ValueError(
            f"Cannot read the filter {self._clause!r}. Use comparisons, IN, BETWEEN, LIKE and IS NULL "
            "between columns and values, joined by AND, OR and NOT."
        )

    def _take(self, *expected: str) -> str | None:
        """Consume the next keyword or symbol when it is one of the expected ones."""
        if self._next < len(self._tokens):
            kind, word = self._tokens[self._next]
            if kind in {"keyword", "symbol"} and word in expected:
                self._next += 1
                return word
        return None

    def _require(self, *expected: str) -> str:
        word = self._take(*expected)
        if word is None:
            raise self._unreadable()
        return word

    def _disjunction(self) -> Condition:
        conditions = [self._conjunction()]
        while self._take("OR"):
            conditions.append(self._conjunction())
        return conditions[0] if len(conditions) == 1 else _any_of(conditions)

    def _conjunction(self) -> Condition:
        conditions = [self._negation()]
        while self._take("AND"):
            conditions.append(self._negation())
        return conditions[0] if len(conditions) == 1 else _all_of(conditions)

    def _negation(self) -> Condition:
        if self._take("NOT"):
            return _negated(self._negation())
        if self._take("("):
            condition = self._disjunction()
            self._require(")")
            return condition
        return self._predicate()

    def _predicate(self) -> Condition:
        value = self._operand()
        if self._take("IS"):
            is_not = self._take("NOT")
            self._require("NULL")
            return lambda row: (value(row) is None) != bool(is_not)
        if symbol := self._take(*_COMPARISONS):
            return _comparison(symbol, value, self._operand())
        is_not = self._take("NOT")
        condition = self._set_predicate(self._require("IN", "BETWEEN", "LIKE"), value)
        return _negated(condition) if is_not else condition

    def _set_predicate(self, keyword: str, value: _Operand) -> Condition:
        if keyword == "LIKE":
            return _like(value, self._operand())
        if keyword == "BETWEEN":
            low = self._operand()
            self._require("AND")
            return _all_of([_comparison(">=", value, low), _comparison("<=", value, self._operand())])
        self._require("(")
        members = [self._operand()]
        while self._take(","):
            members.append(self._operand())
        self._require(")")
        return _any_of([_comparison("=", value, member) for member in members])

    def _operand(self) -> _Operand:
        if constant := self._take(*_CONSTANTS):
            return lambda row: _CONSTANTS[constant]
        if self._next == len(self._tokens):
            raise self._unreadable()
        kind, word = self._tokens[self._next]
        self._next += 1
        if kind == "text":
            text = word[1:-1].replace("''", "'")
            return lambda row: text
        if kind == "number":
            number = int(word) if word.lstrip("+-").isdigit() else Decimal(word)
            return lambda row: number
        if kind == "word" and word.upper() in {"DATE", "TIMESTAMP"} and self._next_is_text():
            instant = as_instant(self._operand()({}))
            return lambda row: instant
        if kind in {"word", "quoted"}:
            column = word.strip('"')
            return lambda row: column_value(row, column)
        raise self._unreadable()

    def _next_is_text(self) -> bool:
        return self._next < len(self._tokens) and self._tokens[self._next][0] == "text"


def parse_where(clause: str) -> Condition:
    """Return the test that a ``where`` clause makes of a row: true, false, or ``None`` when a null decides it."""
    return _Parser(clause).parse()
