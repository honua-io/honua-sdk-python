"""An SDK error can be copied and pickled, so it reaches the caller from a worker process."""

from __future__ import annotations

import copy
import importlib
import pickle
import pkgutil
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor

import httpx
import pytest

import honua_admin
import honua_sdk
from honua_sdk import HonuaClient, HonuaError, HonuaHttpError


def _error_types() -> Iterator[type[HonuaError]]:
    for package in (honua_sdk, honua_admin):
        for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            if "_generated" not in module.name and not module.name.endswith("__main__"):
                importlib.import_module(module.name)
    pending = [HonuaError]
    while pending:
        error_type = pending.pop()
        yield error_type
        pending += error_type.__subclasses__()


@pytest.mark.parametrize("error_type", sorted(set(_error_types()), key=lambda item: (item.__module__, item.__name__)))
def test_every_error_type_survives_a_copy(error_type: type[HonuaError]) -> None:
    error = error_type.__new__(error_type, "Something failed.")
    error.added_detail = "a value that its constructor does not take"

    for restored in (pickle.loads(pickle.dumps(error)), copy.copy(error), copy.deepcopy(error)):  # noqa: S301
        assert type(restored) is error_type
        assert restored.args == error.args
        assert vars(restored) == vars(error)


def _read_missing_layer(_: int) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(404, json={"title": "No such layer"}))
    with HonuaClient("https://gis.example.test", transport=transport) as client:
        client.list_services()


def test_an_error_of_a_worker_process_reaches_the_caller() -> None:
    with ProcessPoolExecutor(max_workers=1) as pool:
        for _ in range(2):
            with pytest.raises(HonuaHttpError, match="No such layer") as caught:
                pool.submit(_read_missing_layer, 0).result(timeout=60)
            assert caught.value.status_code == 404
