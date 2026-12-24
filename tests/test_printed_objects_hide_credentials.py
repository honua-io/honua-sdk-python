"""Printing a configuration, a request or a description never shows a credential."""

from __future__ import annotations

import dataclasses
import importlib
import pkgutil
import re
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

import honua_admin
import honua_sdk
from honua_sdk._cog_window import WindowPlan
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._feature_reference import CoordinateSystem

_SECRET = "hunter2hunter2"
_ADDRESS = f"https://user:{_SECRET}@data.example.test/tiles?token={_SECRET}&f=json"
_MAPPINGS = re.compile(
    r"headers$|params$|^form_fields$|^additional_parameters$|_config$|^raw(?:_response|_manifest)?$|^json_body$|^links$|^(?:inline_)?results$|^base_map$"
    r"|_style$|^metadata$|^annotations$|^details$|^arguments|^(?:in|out)puts$|^query_map$|^helper_services$|^payload$"
)
# These hold rows of the caller, whose names and values are data.
_ROWS = {"ApplyEditsResult", "EditOperationResult", "Feature", "FeatureSet", "H3AggregationResult", "QueryFeature"} | {
    "LocalEditDraft",
    "PendingLocalEdit",
    "ReplicaConflictRecord",
    "Result",
    "UnknownStreamEvent",
    "_CursorEdit",
}
_CREDENTIALS = re.compile(r"^(?:api_key|bearer_token|confirmation_token|password|secret|auth_provider)$")
_ADDRESSES = re.compile(r"(?<!crs)(?:^|_)(?:url|href)$|^(?:target_)?uri$|^(?:tiles|result_artifacts|destination|channels|last_error|diff|raw_xml)$")


def _modules() -> Iterator[Any]:
    for package in (honua_sdk, honua_admin):
        for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            try:
                yield importlib.import_module(module.name)
            except ImportError:
                continue


def _dataclasses() -> list[type[Any]]:
    found = {
        value
        for module in _modules()
        for value in vars(module).values()
        if isinstance(value, type) and dataclasses.is_dataclass(value) and value.__module__.startswith("honua_")
    } - {CoordinateSystem, WindowPlan}
    return sorted(found, key=lambda each: (each.__module__, each.__qualname__))


def _poison(field: dataclasses.Field[Any]) -> Any:
    if field.name.endswith("metadata") and re.search(r"Metadata|Sequence|tuple\[", str(field.type)):
        return [("x-api-key", _SECRET), ("x-functions-key", _SECRET)]
    if _MAPPINGS.search(field.name):
        gateway = {"Ocp-Apim-Subscription-Key": _SECRET} if field.name.endswith("headers") else {}
        signed = {"X-Goog-Signature": _SECRET, "sig": _SECRET, "nested": [{"X-Amz-Signature": _SECRET}]}
        form = {"code": _SECRET, "code_verifier": _SECRET, "device_code": _SECRET} if field.name == "form_fields" else {}
        return {"X-API-Key": _SECRET, "token": _SECRET, **gateway, **signed, **form}
    if _CREDENTIALS.search(field.name):
        return _SECRET
    return _ADDRESS if _ADDRESSES.search(field.name) else None


_AT_RISK = [
    each
    for each in _dataclasses()
    if each.__name__ not in _ROWS and any(_poison(field) is not None for field in dataclasses.fields(each))
]


def test_the_sweep_finds_the_configurations() -> None:
    names = {each.__name__ for each in _AT_RISK}

    assert {"McpClientConfig", "FeatureStreamConfig", "SourceInspection", "RawClientOptions"} <= names


@pytest.mark.parametrize("kind", _AT_RISK, ids=lambda each: f"{each.__module__}.{each.__qualname__}")
def test_no_credential_is_printed(kind: type[Any]) -> None:
    printed = object.__new__(kind)
    for field in dataclasses.fields(kind):
        object.__setattr__(printed, field.name, _poison(field))

    assert _SECRET not in repr(printed)


def test_an_address_object_is_printed_without_its_credential() -> None:
    @print_without_credentials
    @dataclasses.dataclass
    class Target:
        base_url: httpx.URL

    assert _SECRET not in repr(Target(httpx.URL(_ADDRESS)))
