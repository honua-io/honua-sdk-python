"""Shared request builders and response parsers for batch geocoding."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from ._geocoding_models import (
    BatchGeocodeLocation,
    BatchGeocodeOptions,
    BatchGeocodeRecord,
    BatchGeocodeResult,
    _extract_location_xy,
)
from ._http import build_response_error, encode_path_segment, encode_request_path, join_base_path, to_http_error
from ._responses import parse_json_response_body, required_rows
from .errors import HonuaInvalidArgumentError

_HTTP_ERROR_STATUS = 400

_STRUCTURED_FIELDS: tuple[tuple[str, str], ...] = (
    ("address", "Address"),
    ("city", "City"),
    ("region", "Region"),
    ("postal", "Postal"),
    ("country_code", "CountryCode"),
)


def _validate_wkid(wkid: int) -> int:
    if isinstance(wkid, bool) or not isinstance(wkid, int) or wkid <= 0:
        raise ValueError("spatial_reference_wkid must be a positive integer WKID.")
    return wkid


def _normalize_csv_tokens(value: str | Sequence[str], field_name: str) -> list[str]:
    raw_items = value.split(",") if isinstance(value, str) else list(value)
    tokens: list[str] = []
    for item in raw_items:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"{field_name} entries must be non-empty strings.")
        tokens.append(item.strip())
    if not tokens:
        raise ValueError(f"{field_name} must contain at least one non-empty entry.")
    return tokens


def _serialize_record(
    entry: str | BatchGeocodeRecord,
    default_id: int,
) -> tuple[int, str, dict[str, Any]]:
    if isinstance(entry, str):
        return default_id, entry, {"attributes": {"OBJECTID": default_id, "SingleLine": entry}}
    if not isinstance(entry, BatchGeocodeRecord):
        raise TypeError("addresses entries must be str or BatchGeocodeRecord instances.")

    object_id = default_id if entry.object_id is None else entry.object_id
    if isinstance(object_id, bool) or not isinstance(object_id, int):
        raise ValueError("BatchGeocodeRecord.object_id must be an integer.")

    attrs: dict[str, Any] = {"OBJECTID": object_id}
    if entry.single_line is not None:
        attrs["SingleLine"] = entry.single_line
    parts: list[str] = []
    for attr_name, wire_name in _STRUCTURED_FIELDS:
        field_val = getattr(entry, attr_name)
        if field_val is not None:
            attrs[wire_name] = field_val
            if field_val.strip():
                parts.append(field_val.strip())

    display = entry.single_line if entry.single_line is not None else ", ".join(parts)
    return object_id, display, {"attributes": attrs}


def build_batch_geocode_form(
    addresses: Sequence[str | BatchGeocodeRecord],
    options: BatchGeocodeOptions,
) -> tuple[dict[str, str], tuple[tuple[int, str], ...]]:
    """Build the form payload and ordered ``(object_id, input_address)`` index."""
    wkid = _validate_wkid(options.spatial_reference_wkid)
    records: list[dict[str, Any]] = []
    expected: list[tuple[int, str]] = []
    seen_ids: set[int] = set()

    for idx, entry in enumerate(addresses, start=1):
        object_id, display, record_obj = _serialize_record(entry, idx)
        if object_id in seen_ids:
            raise ValueError(f"Duplicate batch geocode object_id: {object_id}.")
        seen_ids.add(object_id)
        records.append(record_obj)
        expected.append((object_id, display))
    _refuse_ids_that_read_as_positions([object_id for object_id, _ in expected])

    form: dict[str, str] = {
        "f": "json",
        "addresses": json.dumps({"records": records}, separators=(",", ":")),
        "outSR": str(wkid),
    }
    _apply_optional_batch_params(form, options)
    return form, tuple(expected)


def _refuse_ids_that_read_as_positions(object_ids: list[int]) -> None:
    """Refuse the positions 0, 1, 2 and so on in another order.

    A server that numbers its results by position would answer with the same ids for other addresses.
    """
    positions = list(range(len(object_ids)))
    if object_ids != positions and sorted(object_ids) == positions:
        raise HonuaInvalidArgumentError(
            "The object_id values of the records are the positions from 0 in another order, so a result cannot be "
            "told apart from one that the server numbered by position. "
            "Number the records from 1, or leave object_id out."
        )


def _apply_optional_batch_params(form: dict[str, str], options: BatchGeocodeOptions) -> None:
    if options.country_codes is not None:
        tokens = _normalize_csv_tokens(options.country_codes, "country_codes")
        key = "countryCode" if len(tokens) == 1 else "countryCodes"
        form[key] = ",".join(tokens)

    if options.out_fields is not None:
        tokens = _normalize_csv_tokens(options.out_fields, "out_fields")
        form["outFields"] = ",".join(tokens)

    if options.provider is not None:
        if not options.provider.strip():
            raise ValueError("provider must be a non-empty string when supplied.")
        form["provider"] = options.provider.strip()


def build_batch_geocode_url(base_url: httpx.URL, locator_name: str) -> httpx.URL:
    """Build the encoded ``GeocodeServer/geocodeAddresses`` request URL."""
    locator_segment = encode_path_segment(locator_name)
    raw_path = join_base_path(base_url, f"/rest/services/{locator_segment}/GeocodeServer/geocodeAddresses")
    return base_url.copy_with(raw_path=encode_request_path(raw_path))


def empty_batch_result(options: BatchGeocodeOptions) -> BatchGeocodeResult:
    """Return an empty :class:`BatchGeocodeResult` after validating options."""
    wkid = _validate_wkid(options.spatial_reference_wkid)
    return BatchGeocodeResult(locations=(), spatial_reference_wkid=wkid, raw={})


def prepare_batch_call(
    target: tuple[httpx.URL, str],
    addresses: Sequence[str | BatchGeocodeRecord],
    options: BatchGeocodeOptions,
) -> tuple[dict[str, Any], tuple[tuple[int, str], ...]]:
    """Build ``httpx`` request kwargs and ordered ``(object_id, input_address)`` pairs."""
    base_url, locator_name = target
    form, expected = build_batch_geocode_form(addresses, options)
    url = build_batch_geocode_url(base_url, locator_name)
    return build_batch_geocode_kwargs(url, form, options), expected


def build_batch_geocode_kwargs(
    url: httpx.URL,
    form: Mapping[str, str],
    options: BatchGeocodeOptions,
) -> dict[str, Any]:
    """Assemble ``httpx`` request keyword arguments for a batch POST."""
    headers = dict(options.extra_headers) if options.extra_headers else None
    kwargs: dict[str, Any] = {
        "method": "POST",
        "url": url,
        "data": form,
        "headers": headers,
    }
    return kwargs


def parse_batch_http_response(response: httpx.Response) -> dict[str, Any]:
    """Check HTTP status and parse the GeocodeServer JSON envelope."""
    if response.status_code >= _HTTP_ERROR_STATUS:
        raise to_http_error(response)
    return parse_json_response_body(response)


def parse_batch_response(
    expected_inputs: Sequence[tuple[int, str]],
    response: httpx.Response,
    default_wkid: int,
) -> BatchGeocodeResult:
    """Validate an HTTP response and parse its ``geocodeAddresses`` JSON body."""
    payload = parse_batch_http_response(response)
    try:
        locations = _locations_by_id(expected_inputs, required_rows(payload, "locations"))
    except _UnknownInputError as unknown:
        raise build_response_error(response, str(unknown), payload) from None
    return BatchGeocodeResult(
        locations=tuple(
            locations.get(object_id) or _unmatched_location(object_id, input_address)
            for object_id, input_address in expected_inputs
        ),
        spatial_reference_wkid=_extract_response_wkid(payload, default_wkid),
        raw=payload,
    )


def _flatten_attributes(raw_attrs: Any) -> dict[str, str | None]:
    if not isinstance(raw_attrs, Mapping):
        return {}
    return {str(key): (None if value is None else str(value)) for key, value in raw_attrs.items()}


def _coerce_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def _stated_result_id(item: Mapping[str, Any], attrs: Mapping[str, str | None]) -> int | None:
    for candidate in (
        item.get("resultId"),
        item.get("ResultID"),
        attrs.get("ResultID"),
        attrs.get("OBJECTID"),
    ):
        parsed = _coerce_int(candidate)
        if parsed is not None:
            return parsed
    return None


def _parse_location_item(item: Mapping[str, Any], result_id: int, input_address: str) -> BatchGeocodeLocation:
    attrs = _flatten_attributes(item.get("attributes"))
    status = attrs.get("Status")
    coords = _extract_location_xy(item.get("location"))
    matched = coords is not None and (status is None or status.upper() != "U")
    longitude, latitude = (coords if matched and coords is not None else (None, None))
    raw_score = item.get("score", 0.0)
    score = float(raw_score) if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool) else 0.0
    raw_addr = item.get("address")
    address = str(raw_addr) if raw_addr is not None else ""
    return BatchGeocodeLocation(
        result_id=result_id,
        input_address=input_address,
        matched=matched,
        address=address,
        latitude=latitude,
        longitude=longitude,
        score=score,
        status=status,
        attributes=attrs,
    )


class _UnknownInputError(Exception):
    """A result does not say which input it is for."""


def _refuse_ids_that_may_be_positions(object_ids: list[int], rows: Sequence[Any]) -> None:
    """Refuse an answer with missing results whose ids are inputs and also positions of other inputs."""
    positions = range(len(object_ids))
    stated = [
        _stated_result_id(item, _flatten_attributes(item.get("attributes")))
        for item in rows
        if isinstance(item, Mapping)
    ]
    may_be_positions = bool(stated) and all(result_id in positions for result_id in stated)
    if may_be_positions and any(object_ids[result_id] != result_id for result_id in stated if result_id is not None):
        raise _UnknownInputError(
            "Some batch geocoding results are missing, and the ids of the others may be positions, "
            "so they cannot be matched to their inputs."
        )


def _locations_by_id(
    expected_inputs: Sequence[tuple[int, str]], rows: Sequence[Any]
) -> dict[int, BatchGeocodeLocation]:
    """Return each result under the id of its input. Results without an id count by position when none is missing."""
    input_lookup = dict(expected_inputs)
    is_one_per_input = sum(isinstance(item, Mapping) for item in rows) == len(rows) == len(expected_inputs)
    by_id: dict[int, BatchGeocodeLocation] = {}
    if not is_one_per_input:
        _refuse_ids_that_may_be_positions(list(input_lookup), rows)
    for position, item in enumerate(rows):
        if not isinstance(item, Mapping):
            continue
        result_id = _stated_result_id(item, _flatten_attributes(item.get("attributes")))
        if result_id is None and is_one_per_input:
            result_id = expected_inputs[position][0]
        if result_id is None:
            raise _UnknownInputError("A batch geocoding result has no id, and some results are missing.")
        if result_id not in input_lookup:
            raise _UnknownInputError(
                f"A batch geocoding result has the id {result_id}, which no input was sent with. "
                "The server may number its results by position; "
                "use a server version that returns the OBJECTID it was sent."
            )
        if result_id in by_id:
            raise _UnknownInputError(f"Two batch geocoding results have the id {result_id}.")
        by_id[result_id] = _parse_location_item(item, result_id, input_lookup[result_id])
    return by_id


def _extract_response_wkid(payload: Mapping[str, Any], default_wkid: int) -> int | None:
    sr = payload.get("spatialReference")
    if isinstance(sr, Mapping):
        for key in ("wkid", "latestWkid"):
            wkid = _coerce_int(sr.get(key))
            if wkid is not None:
                return wkid
    return default_wkid


def _unmatched_location(object_id: int, input_address: str) -> BatchGeocodeLocation:
    return BatchGeocodeLocation(
        result_id=object_id,
        input_address=input_address,
        matched=False,
        address="",
        latitude=None,
        longitude=None,
        score=0.0,
        status=None,
        attributes={},
    )
