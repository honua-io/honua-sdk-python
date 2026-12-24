"""HonuaSession configure() behavior, including cache invalidation."""

from __future__ import annotations

from typing import Any

import honua_gp
from honua_gp._session import HonuaSession, LayerAlias, get_session


def test_client_bootstraps_from_environment(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class _StubClient:
        def __init__(self, base_url: str, **kwargs: Any) -> None:
            captured["base_url"] = base_url
            captured["kwargs"] = kwargs

    import honua_sdk

    monkeypatch.setattr(honua_sdk, "HonuaClient", _StubClient)
    monkeypatch.setenv("HONUA_BASE_URL", "https://env.example.com")
    monkeypatch.setenv("HONUA_API_KEY", "env-key")

    built = get_session().client()

    assert isinstance(built, _StubClient)
    assert captured == {
        "base_url": "https://env.example.com",
        "kwargs": {"api_key": "env-key"},
    }


def test_environment_bootstrap_preserves_injected_admin_client(monkeypatch) -> None:
    class _StubClient:
        def __init__(self, base_url: str, **kwargs: Any) -> None:
            pass

    import honua_sdk

    monkeypatch.setattr(honua_sdk, "HonuaClient", _StubClient)
    monkeypatch.setenv("HONUA_BASE_URL", "https://env.example.com")
    injected_admin = object()
    honua_gp.configure(admin_client=injected_admin)

    get_session().client()

    assert get_session()._admin is injected_admin  # noqa: SLF001


def test_environment_bootstrap_preserves_injected_data_client(monkeypatch) -> None:
    class _StubAdminClient:
        def __init__(self, base_url: str, **kwargs: Any) -> None:
            pass

    import honua_admin

    monkeypatch.setattr(honua_admin, "HonuaAdminClient", _StubAdminClient)
    monkeypatch.setenv("HONUA_BASE_URL", "https://env.example.com")
    injected_client = object()
    honua_gp.configure(client=injected_client)

    get_session().admin_client()

    assert get_session()._client is injected_client  # noqa: SLF001


def test_environment_bootstrap_keeps_explicit_credentials(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class _StubClient:
        def __init__(self, base_url: str, **kwargs: Any) -> None:
            captured["base_url"] = base_url
            captured["kwargs"] = kwargs

    import honua_sdk

    monkeypatch.setattr(honua_sdk, "HonuaClient", _StubClient)
    monkeypatch.setenv("HONUA_BASE_URL", "https://env.example.com")
    monkeypatch.setenv("HONUA_API_KEY", "env-key")
    monkeypatch.setenv("HONUA_BEARER_TOKEN", "env-bearer")
    honua_gp.configure(bearer_token="explicit-bearer")

    get_session().client()

    assert captured == {
        "base_url": "https://env.example.com",
        "kwargs": {"bearer_token": "explicit-bearer"},
    }


def test_environment_bootstrap_does_not_override_configured_base_url(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    class _StubClient:
        def __init__(self, base_url: str, **kwargs: Any) -> None:
            captured["base_url"] = base_url
            captured["kwargs"] = kwargs

    import honua_sdk

    monkeypatch.setattr(honua_sdk, "HonuaClient", _StubClient)
    monkeypatch.setenv("HONUA_BASE_URL", "https://env.example.com")
    monkeypatch.setenv("HONUA_API_KEY", "env-key")
    honua_gp.configure(base_url="https://explicit.example.com")

    get_session().client()

    assert captured == {"base_url": "https://explicit.example.com", "kwargs": {}}


def test_unconfigured_session_without_environment_still_raises(monkeypatch) -> None:
    import pytest

    monkeypatch.delenv("HONUA_BASE_URL", raising=False)

    with pytest.raises(honua_gp.HonuaGpConfigurationError, match="HONUA_BASE_URL"):
        get_session().client()


def test_configure_invalidates_lazy_client_cache_on_base_url_change() -> None:
    """Changing ``base_url`` must drop the cached client so the
    next ``client()`` call rebuilds against the new endpoint. Without this,
    code that runs after a reconfigure keeps sending traffic to the old
    deployment.
    """

    session = get_session()
    first = object()
    honua_gp.configure(base_url="https://a.example.com", api_key="k1", client=first)
    assert session._client is first  # noqa: SLF001 -- intentional white-box check
    assert session._admin is None  # noqa: SLF001
    assert session._processes is None  # noqa: SLF001

    honua_gp.configure(base_url="https://b.example.com")
    assert session._client is None, "Base URL changed; cached client must be dropped"  # noqa: SLF001
    assert session._admin is None  # noqa: SLF001
    assert session._processes is None  # noqa: SLF001


def test_configure_invalidates_lazy_admin_on_api_key_change() -> None:
    """Updating ``api_key`` must invalidate the cached admin client too --
    not just the data client -- because the admin client also reads
    ``api_key`` when it's lazily built.
    """

    session = get_session()
    sentinel_admin = object()
    honua_gp.configure(
        base_url="https://a.example.com",
        api_key="initial",
        admin_client=sentinel_admin,
    )
    assert session._admin is sentinel_admin  # noqa: SLF001

    honua_gp.configure(api_key="rotated")
    assert session._admin is None, "api_key changed; cached admin must be dropped"  # noqa: SLF001


def test_configure_invalidates_lazy_processes_on_bearer_token_change() -> None:
    """Bearer-token rotations must invalidate the cached OGC Processes
    client. The processes client is derived from the data client, which is
    constructed with the bearer token; a stale processes cache would keep
    using the old credential.
    """

    session = get_session()
    sentinel_processes = object()
    honua_gp.configure(
        base_url="https://a.example.com",
        bearer_token="initial-bearer",
        processes_client=sentinel_processes,
    )
    assert session._processes is sentinel_processes  # noqa: SLF001

    honua_gp.configure(bearer_token="rotated-bearer")
    assert session._processes is None  # noqa: SLF001


def test_configure_invalidates_on_extra_client_options_change() -> None:
    """Extra client kwargs forwarded via ``**client_kwargs`` are part of the
    connection settings, so changes to them must also drop the cached
    clients."""

    session = get_session()
    first = object()
    honua_gp.configure(base_url="https://a.example.com", client=first)
    assert session._client is first  # noqa: SLF001

    honua_gp.configure(timeout=30.0)
    assert session._client is None, "extra client kwargs changed; cached client must be dropped"  # noqa: SLF001


def test_configure_explicit_client_wins_after_invalidation() -> None:
    """If a caller passes both a connection-setting change *and* an explicit
    ``client=``, the explicit client must survive (it is applied after the
    cache invalidation in the same lock-held call).
    """

    session = get_session()
    first = object()
    honua_gp.configure(base_url="https://a.example.com", client=first)
    assert session._client is first  # noqa: SLF001

    second = object()
    honua_gp.configure(base_url="https://b.example.com", client=second)
    assert session._client is second, "Explicit client= must win in the same call"  # noqa: SLF001


def test_configure_forwards_extra_client_options_to_admin_client(monkeypatch) -> None:
    """``configure(..., timeout=..., transport=...)`` documents that the extra
    kwargs reach the underlying SDK constructors. Before the fix,
    ``_build_admin_client`` started with an empty kwargs dict, so options
    such as ``transport``, ``timeout``, ``auth_provider``, ``follow_redirects``,
    and ``max_retries`` were silently dropped for the admin client even
    though the data client honoured them.
    """

    captured: dict[str, Any] = {}

    class _StubAdminClient:
        def __init__(self, base_url: str, **kwargs: Any) -> None:
            captured["base_url"] = base_url
            captured["kwargs"] = dict(kwargs)

    # ``_build_admin_client`` does a late import; patch the module the import
    # resolves to.
    import honua_admin

    monkeypatch.setattr(honua_admin, "HonuaAdminClient", _StubAdminClient)

    sentinel_transport = object()
    honua_gp.configure(
        base_url="https://example.com",
        api_key="k",
        timeout=42.0,
        transport=sentinel_transport,
        max_retries=7,
    )

    session = get_session()
    # Force the lazy admin build.
    built = session.admin_client()
    assert isinstance(built, _StubAdminClient)

    assert captured["base_url"] == "https://example.com"
    assert captured["kwargs"]["api_key"] == "k"
    assert captured["kwargs"]["timeout"] == 42.0
    assert captured["kwargs"]["transport"] is sentinel_transport
    assert captured["kwargs"]["max_retries"] == 7


def test_configure_idempotent_does_not_invalidate_cache() -> None:
    """Re-passing the same connection settings is a no-op and must not
    invalidate cached clients. Without this guard a benign double-configure
    (e.g. ``configure_from_env`` followed by a redundant manual configure)
    would silently drop pre-built test clients.
    """

    session = get_session()
    sentinel = object()
    honua_gp.configure(
        base_url="https://a.example.com",
        api_key="k",
        bearer_token="b",
        client=sentinel,
    )
    assert session._client is sentinel  # noqa: SLF001

    honua_gp.configure(base_url="https://a.example.com", api_key="k", bearer_token="b")
    assert session._client is sentinel, "Idempotent configure must not invalidate cache"  # noqa: SLF001


def test_configure_idempotent_client_kwargs_do_not_invalidate_cache() -> None:
    session = get_session()
    sentinel = object()
    honua_gp.configure(base_url="https://a.example.com", timeout=30.0, client=sentinel)
    assert session._client is sentinel  # noqa: SLF001

    honua_gp.configure(timeout=30.0)
    assert session._client is sentinel  # noqa: SLF001
    assert session.extra_client_options == {"timeout": 30.0}


class _ClosableStub:
    def __init__(self, base_url: str = "", **kwargs: Any) -> None:
        self.base_url = base_url
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


def test_configure_closes_owned_clients_on_reconfigure(monkeypatch) -> None:
    import honua_admin
    import honua_sdk

    monkeypatch.setattr(honua_sdk, "HonuaClient", _ClosableStub)
    monkeypatch.setattr(honua_admin, "HonuaAdminClient", _ClosableStub)

    session = get_session()
    honua_gp.configure(base_url="https://a.example.com")
    first_client = session.client()
    first_admin = session.admin_client()

    honua_gp.configure(base_url="https://b.example.com")
    assert first_client.closed == 1
    assert first_admin.closed == 1
    assert session._client is None  # noqa: SLF001
    assert session._admin is None  # noqa: SLF001


def test_configure_and_reset_never_close_injected_clients() -> None:
    injected_client = _ClosableStub()
    injected_admin = _ClosableStub()
    honua_gp.configure(
        base_url="https://a.example.com",
        client=injected_client,
        admin_client=injected_admin,
    )
    honua_gp.configure(base_url="https://b.example.com")
    honua_gp.reset()
    assert injected_client.closed == 0
    assert injected_admin.closed == 0


def test_configure_replacing_owned_client_with_injected_closes_owned(monkeypatch) -> None:
    import honua_sdk

    monkeypatch.setattr(honua_sdk, "HonuaClient", _ClosableStub)
    session = get_session()
    honua_gp.configure(base_url="https://a.example.com")
    owned = session.client()
    injected = _ClosableStub()

    honua_gp.configure(client=injected)
    assert owned.closed == 1
    assert session.client() is injected
    honua_gp.reset()
    assert injected.closed == 0


def test_session_close_and_context_manager(monkeypatch) -> None:
    import honua_admin
    import honua_sdk
    from honua_gp import HonuaSession

    monkeypatch.setattr(honua_sdk, "HonuaClient", _ClosableStub)
    monkeypatch.setattr(honua_admin, "HonuaAdminClient", _ClosableStub)

    with HonuaSession(base_url="https://a.example.com") as session:
        client = session.client()
        admin = session.admin_client()
        assert client.closed == 0
        assert admin.closed == 0
    assert client.closed == 1
    assert admin.closed == 1
    session.close()
    assert client.closed == 1

    honua_gp.configure(base_url="https://a.example.com")
    global_client = get_session().client()
    honua_gp.close()
    assert global_client.closed == 1


def test_a_printed_session_shows_no_credential() -> None:
    secret = "hunter2hunter2"
    address = f"https://user:{secret}@gis.example.test/rest?token={secret}"
    session = HonuaSession(
        base_url=address,
        api_key=secret,
        bearer_token=secret,
        workspace=f"{address}/services/parks",
        scratch_workspace=address,
        extra_client_options={"headers": {"X-API-Key": secret}, "auth": ("user", secret), "timeout": 5},
        extra_env_options={"portalPassword": secret, "extent": "0 0 1 1"},
    )
    session._layers["parks"] = LayerAlias(name="parks", source=address, server_url=address)

    for printed in (repr(session), str(session), f"{session._layers}"):
        assert secret not in printed
        assert "gis.example.test" in printed
    assert "'timeout': 5" in repr(session) and "'extent': '0 0 1 1'" in repr(session)
