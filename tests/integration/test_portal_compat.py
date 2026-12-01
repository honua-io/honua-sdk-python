"""Opt-in live proof for the Portal facade against ``honua-server`` ``tests/seed/portal-compat.yaml``."""

from __future__ import annotations

import os
from dataclasses import dataclass

import pytest

from honua_sdk import HonuaHttpError
from honua_sdk.compat import AsyncHonuaPortalClient, HonuaPortalClient, PortalItem

pytestmark = [pytest.mark.integration]

_MIN_UNIX_MS = 1_000_000_000_000


@dataclass(frozen=True)
class _PortalLiveEnv:
    portal_url: str
    required: bool
    username: str | None
    password: str | None
    admin_username: str | None
    admin_password: str | None


def _load_portal_live_env() -> _PortalLiveEnv:
    portal_url = os.environ.get("HONUA_PORTAL_URL") or os.environ.get("HONUA_BASE_URL")
    if not portal_url:
        pytest.skip("Portal live proof requires HONUA_PORTAL_URL or HONUA_BASE_URL.")
    return _PortalLiveEnv(
        portal_url=portal_url,
        required=os.environ.get("HONUA_PORTAL_REQUIRED", "").strip().lower() in {"1", "true", "yes"},
        username=os.environ.get("HONUA_PORTAL_USERNAME"),
        password=os.environ.get("HONUA_PORTAL_PASSWORD"),
        admin_username=os.environ.get("HONUA_PORTAL_ADMIN_USERNAME"),
        admin_password=os.environ.get("HONUA_PORTAL_ADMIN_PASSWORD"),
    )


def _find_feature_service(items: list[PortalItem], service_name: str) -> PortalItem | None:
    needle = f"/rest/services/{service_name}/FeatureServer".casefold()
    return next((entry for entry in items if entry.url and needle in entry.url.casefold()), None)


def _first_layer_id(metadata: dict[str, object]) -> int:
    layers = metadata.get("layers")
    assert isinstance(layers, list) and layers, "FeatureServer metadata must advertise at least one layer."
    first = layers[0]
    assert isinstance(first, dict) and isinstance(first.get("id"), int)
    return int(first["id"])


def _verify_authenticated_tier(portal: HonuaPortalClient, creds: tuple[str, str], tier: tuple[str, str]) -> None:
    username, password = creds
    service_name, expected_access = tier
    cred = portal.generate_token(username, password)
    assert cred.expires >= _MIN_UNIX_MS
    assert portal.portal_self().user is not None
    discovered = _find_feature_service(list(portal.search_all(page_size=25)), service_name)
    assert discovered is not None and discovered.access == expected_access
    with portal.open_feature_service(discovered) as opened:
        layer_id = _first_layer_id(opened.feature_server.metadata())
        assert opened.feature_server.query(layer_id, where="1=1").get("features")


def test_live_portal_compat_sync_repoint() -> None:
    env = _load_portal_live_env()
    with HonuaPortalClient(env.portal_url) as portal:
        try:
            info = portal.info()
        except HonuaHttpError as exc:
            if exc.status_code == 404 and not env.required:
                pytest.skip("Portal facade read surface is disabled on target server (404).")
            raise

        assert info.auth_info is not None and info.auth_info.token_services_url
        anon_self = portal.portal_self()
        assert anon_self.is_portal is True and anon_self.user is None

        anon_items = list(portal.search_all(page_size=25))
        public_item = _find_feature_service(anon_items, "portal_public")
        assert public_item is not None and public_item.access == "public"
        assert _find_feature_service(anon_items, "portal_org") is None
        assert _find_feature_service(anon_items, "portal_private") is None

        fetched = portal.item(public_item.id)
        with portal.open_feature_service(fetched) as opened:
            layer_id = _first_layer_id(opened.feature_server.metadata())
            assert opened.feature_server.query(layer_id, where="1=1").get("features")

        if env.username and env.password:
            _verify_authenticated_tier(portal, (env.username, env.password), ("portal_org", "org"))
        if env.admin_username and env.admin_password:
            _verify_authenticated_tier(portal, (env.admin_username, env.admin_password), ("portal_private", "private"))


@pytest.mark.anyio
async def test_live_portal_compat_async_repoint() -> None:
    env = _load_portal_live_env()
    async with AsyncHonuaPortalClient(env.portal_url) as portal:
        try:
            info = await portal.info()
        except HonuaHttpError as exc:
            if exc.status_code == 404 and not env.required:
                pytest.skip("Portal facade read surface is disabled on target server (404).")
            raise

        assert info.auth_info is not None
        anon_items = [entry async for entry in portal.search_all(page_size=25)]
        public_item = _find_feature_service(anon_items, "portal_public")
        assert public_item is not None
        async with await portal.open_feature_service(public_item) as opened:
            layer_id = _first_layer_id(await opened.feature_server.metadata())
            assert (await opened.feature_server.query(layer_id, where="1=1")).get("features")
