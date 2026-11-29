"""Live write roundtrip against a compatible native gRPC FeatureService."""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from urllib.parse import urlsplit

import grpc
import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.conformance,
]

_TRUTHY = frozenset({"1", "true", "yes"})
_FALSY = frozenset({"0", "false", "no"})


@dataclass(frozen=True)
class GrpcEditConfig:
    target: str
    service: str
    layer: int
    api_key: str
    use_tls: bool


def _first_env(*names: str) -> str | None:
    for name in names:
        value = os.environ.get(name)
        if value is not None and value.strip():
            return value.strip()
    return None


def _parse_use_tls() -> bool:
    raw = os.environ.get("HONUA_GRPC_USE_TLS")
    if raw is None or not raw.strip():
        return True
    normalized = raw.strip().lower()
    if normalized in _TRUTHY:
        return True
    if normalized in _FALSY:
        return False
    raise ValueError(
        f"HONUA_GRPC_USE_TLS must be a boolean ('true' or 'false'), got {raw!r}"
    )


def _is_loopback_target(target: str) -> bool:
    parsed = urlsplit(f"//{target}")
    host = parsed.hostname
    if not host:
        return False
    normalized = host.rstrip(".").lower()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


def _must_fail_closed() -> bool:
    return (
        os.environ.get("HONUA_CERTIFICATION_TIER", "").strip().lower() == "release"
        or bool(_first_env("HONUA_GRPC_TARGET", "HONUA_GRPC_EDIT_TARGET"))
    )


def load_grpc_edit_config() -> GrpcEditConfig | None:
    """Resolve gRPC edit target config, failing closed when conformance/release is active."""
    target = _first_env("HONUA_GRPC_EDIT_TARGET", "HONUA_GRPC_TARGET")
    service = _first_env("HONUA_GRPC_EDIT_SERVICE", "HONUA_SERVICE_ID")
    api_key = _first_env("HONUA_GRPC_EDIT_API_KEY", "HONUA_API_KEY")

    missing = [
        name
        for name, value in (
            ("HONUA_GRPC_EDIT_TARGET / HONUA_GRPC_TARGET", target),
            ("HONUA_GRPC_EDIT_SERVICE / HONUA_SERVICE_ID", service),
            ("HONUA_GRPC_EDIT_API_KEY / HONUA_API_KEY", api_key),
        )
        if not value
    ]
    if missing:
        detail = f"missing gRPC edit configuration: {', '.join(missing)}"
        if _must_fail_closed():
            raise ValueError(detail)
        return None

    assert target is not None and service is not None and api_key is not None
    raw_layer = _first_env("HONUA_GRPC_EDIT_LAYER_ID", "HONUA_GRPC_EDIT_LAYER", "HONUA_LAYER_ID") or "0"
    try:
        layer = int(raw_layer)
    except ValueError as exc:
        raise ValueError(
            "HONUA_GRPC_EDIT_LAYER_ID / HONUA_GRPC_EDIT_LAYER / HONUA_LAYER_ID "
            f"must be an integer, got {raw_layer!r}"
        ) from exc

    use_tls = _parse_use_tls()
    if not use_tls and not _is_loopback_target(target):
        raise ValueError(
            f"Refusing plaintext gRPC edits (HONUA_GRPC_USE_TLS=false) to non-loopback target {target!r}"
        )

    return GrpcEditConfig(
        target=target,
        service=service,
        layer=layer,
        api_key=api_key,
        use_tls=use_tls,
    )


def _open_client(config: GrpcEditConfig):
    from honua_sdk.grpc import HonuaGrpcClient, build_grpc_metadata

    metadata = build_grpc_metadata(api_key=config.api_key)
    if config.use_tls:
        return HonuaGrpcClient(
            config.target,
            credentials=grpc.ssl_channel_credentials(),
            metadata=metadata,
        )
    return HonuaGrpcClient(
        config.target,
        insecure=True,
        metadata=metadata,
    )


def test_native_edit_roundtrip() -> None:
    try:
        config = load_grpc_edit_config()
    except ValueError as exc:
        pytest.fail(str(exc), pytrace=False)

    if config is None:
        pytest.skip(
            "set HONUA_GRPC_EDIT_TARGET (or HONUA_GRPC_TARGET), "
            "HONUA_GRPC_EDIT_SERVICE (or HONUA_SERVICE_ID) and "
            "HONUA_GRPC_EDIT_API_KEY (or HONUA_API_KEY)"
        )

    try:
        import honua_sdk.grpc as sdk_grpc
    except ImportError as exc:
        if _must_fail_closed():
            pytest.fail(f"honua_sdk.grpc is unavailable: {exc}", pytrace=False)
        pytest.skip(f"honua_sdk.grpc is unavailable: {exc}")

    if not hasattr(sdk_grpc, "ApplyEditsRequest"):
        if os.environ.get("HONUA_CERTIFICATION_TIER", "").strip().lower() == "release":
            pytest.fail(
                "installed honua-sdk lacks native gRPC edits required for release certification",
                pytrace=False,
            )
        pytest.skip("installed honua-sdk predates native gRPC edits")

    from honua_sdk.grpc import ApplyEditsRequest, Feature

    with _open_client(config) as client:
        added = client.apply_edits(ApplyEditsRequest(
            service_id=config.service,
            layer_id=config.layer,
            adds=[Feature(attributes={"name": "SDK native edit smoke"}, geometry={"x": 0.0, "y": 0.0})],
        ))
        assert added.error is None and len(added.add_results) == 1
        item = added.add_results[0]
        assert item.success and item.error is None
        try:
            updated = client.apply_edits(ApplyEditsRequest(
                service_id=config.service,
                layer_id=config.layer,
                updates=[Feature(id=item.object_id, attributes={"name": "SDK native edit updated"})],
            ))
            assert updated.error is None and len(updated.update_results) == 1
            assert updated.update_results[0].success and updated.update_results[0].error is None
        finally:
            deleted = client.apply_edits(ApplyEditsRequest(
                service_id=config.service,
                layer_id=config.layer,
                deletes=[item.object_id],
            ))
            assert deleted.error is None and len(deleted.delete_results) == 1
            assert deleted.delete_results[0].success and deleted.delete_results[0].error is None
