"""In-memory OpenTelemetry tracer, meter, and propagator fakes for unit tests."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any


@dataclass
class _FakeSpanContext:
    trace_id: int = 0x4BF92F3577B34DA6A3CE929D0E0E4736
    span_id: int = 0x00F067AA0BA902B7
    trace_flags: int = 1
    trace_state: Any = None


@dataclass
class _FakeSpan:
    name: str
    kind: Any
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    status: tuple[Any, str | None] | None = None
    context: _FakeSpanContext = field(default_factory=_FakeSpanContext)
    recording: bool = True

    def is_recording(self) -> bool:
        return self.recording

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value

    def add_event(self, name: str, attributes: Mapping[str, Any] | None = None) -> None:
        self.events.append((name, dict(attributes or {})))

    def set_status(self, status: Any, description: str | None = None) -> None:
        self.status = (status, description)

    def get_span_context(self) -> _FakeSpanContext:
        return self.context


class _FakeTracer:
    def __init__(self, *, context: _FakeSpanContext | None = None, recording: bool = True) -> None:
        self.spans: list[_FakeSpan] = []
        self._context = context or _FakeSpanContext()
        self._recording = recording

    @contextmanager
    def start_as_current_span(
        self,
        name: str,
        *,
        kind: Any = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Iterator[_FakeSpan]:
        span = _FakeSpan(
            name=name,
            kind=kind,
            attributes=dict(attributes or {}),
            context=self._context,
            recording=self._recording,
        )
        self.spans.append(span)
        yield span


class _FakeHistogram:
    def __init__(self, name: str, unit: str, description: str) -> None:
        self.name = name
        self.unit = unit
        self.description = description
        self.records: list[tuple[float, dict[str, Any]]] = []

    def record(self, value: float, attributes: Mapping[str, Any] | None = None) -> None:
        self.records.append((value, dict(attributes or {})))


class _FakeCounter:
    def __init__(self, name: str, unit: str, description: str) -> None:
        self.name = name
        self.unit = unit
        self.description = description
        self.adds: list[tuple[int, dict[str, Any]]] = []

    def add(self, amount: int, attributes: Mapping[str, Any] | None = None) -> None:
        self.adds.append((amount, dict(attributes or {})))


class _FakeMeter:
    def __init__(self) -> None:
        self.histograms: dict[str, _FakeHistogram] = {}
        self.counters: dict[str, _FakeCounter] = {}

    def create_histogram(self, name: str, *, unit: str = "", description: str = "") -> _FakeHistogram:
        hist = _FakeHistogram(name, unit, description)
        self.histograms[name] = hist
        return hist

    def create_counter(self, name: str, *, unit: str = "", description: str = "") -> _FakeCounter:
        counter = _FakeCounter(name, unit, description)
        self.counters[name] = counter
        return counter


class _FakePropagator:
    def __init__(
        self,
        traceparent: str = "00-11111111111111111111111111111111-2222222222222222-01",
        tracestate: str | None = None,
    ) -> None:
        self.traceparent = traceparent
        self.tracestate = tracestate
        self.calls = 0

    def inject(self, carrier: MutableMapping[str, str]) -> None:
        self.calls += 1
        carrier["traceparent"] = self.traceparent
        if self.tracestate is not None:
            carrier["tracestate"] = self.tracestate


class _TraceStateHeader:
    def __init__(self, header: str) -> None:
        self._header = header

    def to_header(self) -> str:
        return self._header
