"""A refused file import surfaces the server's problem response."""

from __future__ import annotations

import json

import httpx
import pytest

from honua_admin import DatasetImportRequest, FileImportSource
from honua_sdk.errors import HonuaHttpError

from .test_import_export import _run_client


_ROW_PROBLEM = {
    "type": "https://honua.io/problems/admin",
    "title": "Unprocessable Entity",
    "status": 422,
    "detail": "Every row failed validation.",
    "code": "import.all_rows_failed",
    "errors": [
        {
            "code": "import.geometry_missing",
            "severity": "error",
            "path": "/features/3",
            "message": "Feature has no geometry.",
            "fieldId": "geometry",
        },
        {"code": "import.warning", "severity": "warning", "message": "2 records were skipped."},
    ],
}


def _problem_response(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        422,
        content=json.dumps(_ROW_PROBLEM).encode(),
        headers={"content-type": "application/problem+json"},
    )


def _assert_import_problem(error: HonuaHttpError) -> None:
    assert error.status_code == 422
    assert error.message == "Every row failed validation."
    assert error.machine_code == "import.all_rows_failed"
    row, warning = error.field_errors
    assert (row.code, row.path, row.field_id, row.message) == (
        "import.geometry_missing",
        "/features/3",
        "geometry",
        "Feature has no geometry.",
    )
    assert (warning.code, warning.severity, warning.message) == (
        "import.warning",
        "warning",
        "2 records were skipped.",
    )


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_upload_file_refused_import_raises_with_code_rows_and_warnings(mode: str) -> None:
    with pytest.raises(HonuaHttpError) as raised:
        _run_client(
            mode,
            _problem_response,
            lambda c: c.upload_file(b'{"type":"FeatureCollection"}', filename="parcels.geojson", table_name="parcels"),
        )
    _assert_import_problem(raised.value)


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_import_dataset_refused_import_raises_with_code_rows_and_warnings(mode: str) -> None:
    req = DatasetImportRequest(source=FileImportSource(b"id,wkt\n1,BAD", filename="bad.csv"), table_name="bad")
    with pytest.raises(HonuaHttpError) as raised:
        _run_client(mode, _problem_response, lambda c: c.import_dataset(req))
    _assert_import_problem(raised.value)
