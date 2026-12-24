"""The seeded server, the fault proxy and the scenario list that one conformance run uses."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import urllib.request
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ENVIRONMENT_VARIABLE = "SDK_CONFORMANCE_ENVIRONMENT"
RESULTS_VARIABLE = "SDK_CONFORMANCE_RESULTS"
SDK_KEY = "python"


class ControlPort:
    """The control requests of the fault proxy or of the second origin."""

    def __init__(self, url: str) -> None:
        self._url = url

    def _send(self, method: str, path: str, body: Any = None) -> Any:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"{self._url}{path}", data=data, method=method)
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = response.read()
        return json.loads(payload) if payload else None

    def arm(self, kind: str, *, times: int | str = 1, match: Mapping[str, str] | None = None, **options: Any) -> None:
        self._send("POST", "/faults", {"id": kind, "kind": kind, "times": times, "match": dict(match or {}), **options})

    def armed(self, kind: str) -> list[dict[str, Any]]:
        """Return the faults of one kind that the proxy lists."""
        return [fault for fault in self._send("GET", "/faults") if fault["kind"] == kind]

    def fired(self, kind: str) -> int:
        """Return how often the armed faults of one kind acted."""
        return sum(fault["fired"] for fault in self.armed(kind))

    def clear_faults(self) -> None:
        self._send("DELETE", "/faults")

    def clear_log(self) -> None:
        self._send("DELETE", "/log")

    def log(self) -> list[dict[str, Any]]:
        """What the proxy saw: a request when it arrives and its response before the last byte leaves."""
        entries: list[dict[str, Any]] = self._send("GET", "/log")
        return entries

    def requests(self, *, method: str | None = None, path: str = "") -> list[dict[str, Any]]:
        return [
            entry
            for entry in self.log()
            if entry["event"] == "request"
            and method in (None, entry["method"])
            and re.search(path, entry["path"], re.IGNORECASE)
        ]

    def accepted(self, method: str, path: str) -> int:
        """Return how many requests the server itself answered with a 2xx status."""
        return sum(
            entry["event"] == "response"
            and entry["method"] == method
            and re.search(path, entry["path"]) is not None
            and entry["upstreamStatus"] in range(200, 300)
            for entry in self.log()
        )


@dataclass(frozen=True)
class Environment:
    """Addresses and files of a running conformance environment."""

    values: Mapping[str, Any]
    answers: Mapping[str, Any]
    scenarios: Mapping[str, Any]

    @classmethod
    def load(cls, path: Path) -> Environment:
        values = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            values=values,
            answers=json.loads(Path(values["expectedPath"]).read_text(encoding="utf-8")),
            scenarios=json.loads(Path(values["scenariosPath"]).read_text(encoding="utf-8")),
        )

    @classmethod
    def from_process(cls) -> Environment | None:
        path = os.environ.get(ENVIRONMENT_VARIABLE)
        return cls.load(Path(path)) if path else None

    @property
    def service(self) -> str:
        return str(self.scenarios["service"])

    @property
    def grpc_target(self) -> str:
        return urlsplit(self.values["proxyUrl"]).netloc

    @property
    def proxy(self) -> ControlPort:
        return ControlPort(self.values["proxyControlUrl"])

    @property
    def second_origin(self) -> ControlPort:
        return ControlPort(self.values["secondOriginControlUrl"])

    @property
    def tests_a_published_package(self) -> bool:
        return bool(self.values["tier"] == "candidate")

    def layer_id(self, name: str) -> int:
        return next(int(layer["id"]) for layer in self.scenarios["layers"] if layer["name"] == name)

    def change_data(self, command: str) -> None:
        subprocess.run([self.values["dataCommand"], command], check=True, capture_output=True, timeout=120)

    def _suite_module(self, name: str) -> Any:
        suite_directory = str(Path(self.values["scenariosPath"]).parent)
        if suite_directory not in sys.path:
            sys.path.insert(0, suite_directory)
        return importlib.import_module(name)

    def applicable_cases(self) -> list[Any]:
        """Every combination the suite requires of this SDK at the tier of the environment, exceptions left out."""
        catalog = self._suite_module("cases")
        suite_directory = Path(self.values["scenariosPath"]).parent
        sdks = json.loads((suite_directory / "sdks.v1.json").read_text(encoding="utf-8"))["sdks"]
        suite = catalog.Suite(self.scenarios, sdks, [])
        return [
            case for case in catalog.cases_for(suite, SDK_KEY) if catalog.is_required(case, self.values["tier"])
        ]

    def broken_assertions(self, case: Any, observations: Mapping[str, Any]) -> list[Any]:
        assertions = self._suite_module("assertions")
        run = assertions.ScenarioRun(case.parameters, observations, self.answers)
        return list(assertions.failures(case.scenario, run))


class Attempt:
    """Keeps the error of a step that may fail, of any type, so that the run can record it."""

    error: Exception | None = None

    def __enter__(self) -> Attempt:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, traceback: object) -> bool:
        if not isinstance(error, Exception):
            return False
        self.error = error
        return True


@dataclass
class ScenarioRun:
    """One combination of a scenario, a transport and parameter values, with what was observed."""

    environment: Environment
    transport: str
    parameters: Mapping[str, Any]
    work_directory: Path
    observations: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def answer(self, key: str) -> Any:
        value: Any = self.environment.answers
        for part in key.split("."):
            value = value[int(part)] if isinstance(value, list) else value[part]
        return value

    @contextmanager
    def loading_the_reader(self) -> Iterator[None]:
        """Record whether the reader of an exported file loads. An error other than a failed import decides nothing."""
        try:
            yield
        except ImportError:
            self.observations["readerLoaded"] = False
            raise
        self.observations["readerLoaded"] = True


def sha256_of(values: Iterable[Any]) -> str:
    return hashlib.sha256(",".join(str(value) for value in values).encode()).hexdigest()


def id_hash(ids: Iterable[int]) -> str:
    return sha256_of(sorted(ids))
