"""Unit tests for the gRPC client wrappers."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import grpc
import pytest

from honua_sdk import CallableAuthProvider
from honua_sdk import HonuaGrpcError as RootHonuaGrpcError
from honua_sdk.grpc import HonuaGrpcError as GrpcModuleHonuaGrpcError
from honua_sdk.grpc import build_grpc_metadata
from honua_sdk.grpc._client import (
    DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH,
    HonuaGrpcAsyncClient,
    HonuaGrpcClient,
)
from honua_sdk.grpc._generated.geospatial.v1 import common_pb2 as common
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as pb2
from honua_sdk.grpc._generated.geospatial.v1 import spatial_types_pb2 as spatial
from honua_sdk.grpc._models import (
    GeometryType,
    QueryFeaturesRequest,
)


# Construction


_WITHOUT_PROXY = (
    ("grpc.enable_http_proxy", 0),
    ("grpc.max_receive_message_length", DEFAULT_MAX_RECEIVE_MESSAGE_LENGTH),
)


class TestClientConstruction:
    """Tests for HonuaGrpcClient construction."""

    @patch("honua_sdk.grpc._client.grpc.ssl_channel_credentials")
    @patch("honua_sdk.grpc._client.grpc.secure_channel")
    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_defaults_to_tls_channel_without_credentials(
        self,
        mock_stub_cls: MagicMock,
        mock_secure: MagicMock,
        mock_ssl_creds: MagicMock,
    ) -> None:
        creds = MagicMock()
        mock_ssl_creds.return_value = creds
        mock_secure.return_value = MagicMock()

        client = HonuaGrpcClient("grpc.example.com:443", api_key="k-1")

        mock_ssl_creds.assert_called_once_with()
        mock_secure.assert_called_once_with(
            "grpc.example.com:443", creds, options=_WITHOUT_PROXY, compression=grpc.Compression.Gzip
        )
        assert ("x-api-key", "k-1") in client._metadata
        mock_stub_cls.assert_called_once()
        client.close()

    @patch("honua_sdk.grpc._client.grpc.insecure_channel")
    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_creates_insecure_channel_when_opted_in(
        self, mock_stub_cls: MagicMock, mock_insecure: MagicMock
    ) -> None:
        mock_insecure.return_value = MagicMock()
        client = HonuaGrpcClient("localhost:50051", insecure=True)

        mock_insecure.assert_called_once_with(
            "localhost:50051", options=_WITHOUT_PROXY, compression=grpc.Compression.Gzip
        )
        mock_stub_cls.assert_called_once()
        assert client._owns_channel is True
        client.close()

    @patch("honua_sdk.grpc._client.grpc.secure_channel")
    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_creates_secure_channel_when_credentials_provided(
        self, mock_stub_cls: MagicMock, mock_secure: MagicMock
    ) -> None:
        credentials = MagicMock()
        mock_channel = MagicMock()
        mock_secure.return_value = mock_channel

        client = HonuaGrpcClient("localhost:50051", credentials=credentials)

        mock_secure.assert_called_once_with(
            "localhost:50051",
            credentials,
            options=_WITHOUT_PROXY,
            compression=grpc.Compression.Gzip,
        )
        assert client._channel is mock_channel
        client.close()

    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_uses_provided_channel(self, mock_stub_cls: MagicMock) -> None:
        channel = MagicMock()
        client = HonuaGrpcClient("localhost:50051", channel=channel)

        assert client._owns_channel is False
        assert client._channel is channel
        client.close()

    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_context_manager(self, mock_stub_cls: MagicMock) -> None:
        channel = MagicMock()
        with HonuaGrpcClient("localhost:50051", channel=channel) as client:
            assert client._channel is channel
        # close should NOT close provided channel
        channel.close.assert_not_called()

    @patch("honua_sdk.grpc._client.grpc.insecure_channel")
    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_context_manager_closes_owned_channel(
        self, mock_stub_cls: MagicMock, mock_insecure: MagicMock
    ) -> None:
        mock_channel = MagicMock()
        mock_insecure.return_value = mock_channel

        with HonuaGrpcClient("localhost:50051", insecure=True):
            pass

        mock_channel.close.assert_called_once()


class TestQueryFeatures:
    """Tests for the unary query_features method."""

    def _make_client(self, *, timeout: float | None = 30.0) -> tuple[HonuaGrpcClient, MagicMock]:
        """Create a client with a mocked stub."""
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            stub_cls.return_value = mock_stub
            client = HonuaGrpcClient("localhost:50051", channel=channel, timeout=timeout)
        return client, mock_stub

    def test_delegates_to_stub_and_converts(self) -> None:
        client, mock_stub = self._make_client()

        proto_resp = pb2.QueryFeaturesResponse()
        proto_resp.object_id_field_name = "OBJECTID"
        proto_resp.geometry_type = common.GEOMETRY_TYPE_POINT
        proto_resp.count = 100
        mock_stub.QueryFeatures.return_value = proto_resp

        request = QueryFeaturesRequest(
            service_id="svc",
            layer_id=0,
            where="1=1",
            return_count_only=True,
        )
        result = client.query_features(request)

        mock_stub.QueryFeatures.assert_called_once()
        assert result.object_id_field_name == "OBJECTID"
        assert result.geometry_type == GeometryType.POINT
        assert result.count == 100
        client.close()

    def test_wraps_rpc_error(self) -> None:
        client, mock_stub = self._make_client()

        rpc_error = grpc.RpcError()
        rpc_error.code = lambda: grpc.StatusCode.UNAVAILABLE
        rpc_error.details = lambda: "connection refused"
        mock_stub.QueryFeatures.side_effect = rpc_error

        request = QueryFeaturesRequest(service_id="svc", layer_id=0)

        with pytest.raises(RootHonuaGrpcError) as exc_info:
            client.query_features(request)

        assert exc_info.value.code == grpc.StatusCode.UNAVAILABLE
        assert "connection refused" in exc_info.value.message
        client.close()

    def test_passes_metadata(self) -> None:
        channel = MagicMock()
        metadata = [("authorization", "Bearer token123")]
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            stub_cls.return_value = mock_stub
            client = HonuaGrpcClient(
                "localhost:50051", channel=channel, metadata=metadata
            )

        proto_resp = pb2.QueryFeaturesResponse()
        mock_stub.QueryFeatures.return_value = proto_resp

        client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))

        call_kwargs = mock_stub.QueryFeatures.call_args
        assert call_kwargs[1]["metadata"] == metadata
        client.close()

    def test_build_grpc_metadata_from_sdk_auth_options(self) -> None:
        assert build_grpc_metadata(api_key="key123") == [("x-api-key", "key123")]
        assert build_grpc_metadata(bearer_token="token123") == [("authorization", "Bearer token123")]

    def test_build_grpc_metadata_from_auth_provider(self) -> None:
        provider = CallableAuthProvider(lambda: {"Authorization": "Bearer dynamic"})

        assert build_grpc_metadata(auth_provider=provider, extra_metadata={"tenant": "alpha"}) == [
            ("authorization", "Bearer dynamic"),
            ("tenant", "alpha"),
        ]

    def test_a_header_of_the_call_takes_the_place_of_the_configured_one(self) -> None:
        assert build_grpc_metadata(api_key="configured", extra_metadata={"X-Api-Key": "of the call"}) == [
            ("x-api-key", "of the call")
        ]

    def test_build_grpc_metadata_rejects_conflicting_auth(self) -> None:
        provider = CallableAuthProvider(lambda: {"Authorization": "Bearer dynamic"})

        with pytest.raises(ValueError, match="bearer_token"):
            build_grpc_metadata(bearer_token="token123", auth_provider=provider)

    def test_applies_default_timeout_deadline(self) -> None:
        client, mock_stub = self._make_client()
        mock_stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()

        client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))

        call_kwargs = mock_stub.QueryFeatures.call_args[1]
        assert call_kwargs["timeout"] == pytest.approx(30.0)
        client.close()

    def test_allows_custom_timeout_deadline(self) -> None:
        client, mock_stub = self._make_client(timeout=7.5)
        mock_stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()

        client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))

        call_kwargs = mock_stub.QueryFeatures.call_args[1]
        assert call_kwargs["timeout"] == pytest.approx(7.5)
        client.close()


class TestQueryFeaturesStream:
    """Tests for the streaming query_features_stream method."""

    def _make_client(self, *, timeout: float | None = 30.0) -> tuple[HonuaGrpcClient, MagicMock]:
        """Create a client with a mocked stub."""
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            stub_cls.return_value = mock_stub
            client = HonuaGrpcClient("localhost:50051", channel=channel, timeout=timeout)
        return client, mock_stub

    def test_yields_pages(self) -> None:
        client, mock_stub = self._make_client()

        page1 = pb2.FeaturePage()
        page1.object_id_field_name = "OBJECTID"
        page1.geometry_type = common.GEOMETRY_TYPE_POINT
        f1 = page1.features.add()
        f1.id = 1
        page1.is_last_page = False

        page2 = pb2.FeaturePage()
        f2 = page2.features.add()
        f2.id = 2
        page2.is_last_page = True

        mock_stub.QueryFeaturesStream.return_value = _PageStream([page1, page2])

        request = QueryFeaturesRequest(service_id="svc", layer_id=0)
        pages = list(client.query_features_stream(request))

        assert len(pages) == 2
        assert pages[0].features[0].id == 1
        assert pages[0].is_last_page is False
        assert pages[1].features[0].id == 2
        assert pages[1].is_last_page is True
        client.close()

    def test_stops_on_last_page(self) -> None:
        client, mock_stub = self._make_client()

        page = pb2.FeaturePage()
        page.is_last_page = True

        # Iterator with extra pages after last (should not be reached)
        extra_page = pb2.FeaturePage()
        extra_page.is_last_page = False
        ef = extra_page.features.add()
        ef.id = 999

        mock_stub.QueryFeaturesStream.return_value = _PageStream([page, extra_page])

        request = QueryFeaturesRequest(service_id="svc", layer_id=0)
        pages = list(client.query_features_stream(request))

        assert len(pages) == 1
        assert pages[0].is_last_page is True
        client.close()

    def test_wraps_stream_rpc_error(self) -> None:
        client, mock_stub = self._make_client()

        rpc_error = grpc.RpcError()
        rpc_error.code = lambda: grpc.StatusCode.INTERNAL
        rpc_error.details = lambda: "stream broke"
        mock_stub.QueryFeaturesStream.side_effect = rpc_error

        request = QueryFeaturesRequest(service_id="svc", layer_id=0)

        with pytest.raises(RootHonuaGrpcError) as exc_info:
            list(client.query_features_stream(request))

        assert exc_info.value.code == grpc.StatusCode.INTERNAL
        client.close()

    def test_sets_no_deadline_for_the_whole_stream(self) -> None:
        client, mock_stub = self._make_client(timeout=12.0)
        mock_stub.QueryFeaturesStream.return_value = _PageStream([])

        list(client.query_features_stream(QueryFeaturesRequest(service_id="svc", layer_id=0)))

        assert "timeout" not in mock_stub.QueryFeaturesStream.call_args[1]
        client.close()


# Async client


class _FakeAioRpcError(Exception):
    def __init__(self, code: grpc.StatusCode, details: str) -> None:
        super().__init__(details)
        self._code = code
        self._details = details

    def code(self) -> grpc.StatusCode:
        return self._code

    def details(self) -> str:
        return self._details


class _PageStream:
    def __init__(self, pages: list[pb2.FeaturePage]) -> None:
        self._iter = iter(pages)

    def __iter__(self):
        return self

    def __next__(self) -> pb2.FeaturePage:
        return next(self._iter)

    def cancel(self) -> bool:
        return True


class _AsyncPageStream:
    def __init__(self, pages: list[pb2.FeaturePage]) -> None:
        self._iter = iter(pages)

    def cancel(self) -> bool:
        return True

    def __aiter__(self) -> _AsyncPageStream:
        return self

    async def __anext__(self) -> pb2.FeaturePage:
        try:
            return next(self._iter)
        except StopIteration as exc:
            raise StopAsyncIteration from exc


class TestAsyncClient:
    @patch("honua_sdk.grpc._client.grpc.ssl_channel_credentials")
    @patch("honua_sdk.grpc._client.grpc.aio.secure_channel")
    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_defaults_to_tls_channel_without_credentials(
        self,
        mock_stub_cls: MagicMock,
        mock_secure: MagicMock,
        mock_ssl_creds: MagicMock,
    ) -> None:
        creds = MagicMock()
        mock_ssl_creds.return_value = creds
        mock_secure.return_value = MagicMock()

        client = HonuaGrpcAsyncClient("grpc.example.com:443", bearer_token="tok-1")

        mock_ssl_creds.assert_called_once_with()
        mock_secure.assert_called_once_with(
            "grpc.example.com:443", creds, options=_WITHOUT_PROXY, compression=grpc.Compression.Gzip
        )
        assert ("authorization", "Bearer tok-1") in client._metadata
        mock_stub_cls.assert_called_once()

    @patch("honua_sdk.grpc._client.grpc.aio.insecure_channel")
    @patch(
        "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
    )
    def test_creates_insecure_channel_when_opted_in(
        self, mock_stub_cls: MagicMock, mock_insecure: MagicMock
    ) -> None:
        mock_channel = MagicMock()
        mock_insecure.return_value = mock_channel

        client = HonuaGrpcAsyncClient("localhost:50051", insecure=True)

        mock_insecure.assert_called_once_with(
            "localhost:50051", options=_WITHOUT_PROXY, compression=grpc.Compression.Gzip
        )
        assert client._channel is mock_channel

    def test_query_features_wraps_aio_rpc_errors(self) -> None:
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            mock_stub.QueryFeatures = AsyncMock(
                side_effect=_FakeAioRpcError(grpc.StatusCode.UNAVAILABLE, "async unavailable")
            )
            stub_cls.return_value = mock_stub
            client = HonuaGrpcAsyncClient("localhost:50051", channel=channel)

        async def _run() -> None:
            with pytest.raises(RootHonuaGrpcError) as exc_info:
                await client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))
            assert exc_info.value.code == grpc.StatusCode.UNAVAILABLE
            assert exc_info.value.message == "async unavailable"

        with patch("honua_sdk.grpc._client.grpc.aio.AioRpcError", _FakeAioRpcError):
            asyncio.run(_run())

    def test_query_features_passes_timeout_deadline(self) -> None:
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            mock_stub.QueryFeatures = AsyncMock(return_value=pb2.QueryFeaturesResponse())
            stub_cls.return_value = mock_stub
            client = HonuaGrpcAsyncClient("localhost:50051", channel=channel, timeout=9.25)

        async def _run() -> None:
            await client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))

        asyncio.run(_run())
        call_kwargs = mock_stub.QueryFeatures.call_args[1]
        assert call_kwargs["timeout"] == pytest.approx(9.25)

    def test_query_features_stream_yields_pages(self) -> None:
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            stub_cls.return_value = mock_stub
            client = HonuaGrpcAsyncClient("localhost:50051", channel=channel)

        page1 = pb2.FeaturePage()
        page1.object_id_field_name = "OBJECTID"
        page1.geometry_type = common.GEOMETRY_TYPE_POINT
        page1.features.add().id = 1
        page1.is_last_page = False

        page2 = pb2.FeaturePage()
        page2.features.add().id = 2
        page2.is_last_page = True

        mock_stub.QueryFeaturesStream.return_value = _AsyncPageStream([page1, page2])

        async def _run() -> list[int]:
            feature_ids: list[int] = []
            async for page in client.query_features_stream(
                QueryFeaturesRequest(service_id="svc", layer_id=0)
            ):
                feature_ids.extend(feature.id for feature in page.features)
            return feature_ids

        feature_ids = asyncio.run(_run())
        assert feature_ids == [1, 2]

    def test_query_features_stream_sets_no_deadline_for_the_whole_stream(self) -> None:
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            stub_cls.return_value = mock_stub
            client = HonuaGrpcAsyncClient("localhost:50051", channel=channel, timeout=4.0)

        mock_stub.QueryFeaturesStream.return_value = _AsyncPageStream([])

        async def _run() -> None:
            async for _ in client.query_features_stream(
                QueryFeaturesRequest(service_id="svc", layer_id=0)
            ):
                pass

        asyncio.run(_run())
        assert "timeout" not in mock_stub.QueryFeaturesStream.call_args[1]


# Per-call auth metadata resolution


class _RotatingAuthProvider:
    """Sync provider whose token changes on every resolve (refresh stand-in)."""

    def __init__(self) -> None:
        self.calls = 0

    def auth_headers(self) -> dict[str, str]:
        self.calls += 1
        return {"Authorization": f"Bearer token-{self.calls}"}


class _AsyncOnlyAuthProvider:
    """Provider that exposes only ``auth_headers_async`` (no sync surface)."""

    def __init__(self) -> None:
        self.calls = 0

    async def auth_headers_async(self) -> dict[str, str]:
        self.calls += 1
        return {"Authorization": f"Bearer async-{self.calls}"}


class TestPerCallAuthMetadata:
    """The gRPC clients must re-consult an auth provider on every RPC.

    Baking the metadata once at channel creation froze a refreshable bearer
    token, so every call failed once it expired, and an async-only provider
    raised ``AttributeError`` on the sync resolve.
    """

    def test_build_grpc_metadata_rejects_async_only_provider(self) -> None:
        with pytest.raises(ValueError, match="auth_headers_async"):
            build_grpc_metadata(auth_provider=_AsyncOnlyAuthProvider())

    def test_sync_client_resolves_provider_per_call(self) -> None:
        provider = _RotatingAuthProvider()
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            mock_stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()
            stub_cls.return_value = mock_stub
            client = HonuaGrpcClient(
                "localhost:50051", channel=channel, auth_provider=provider
            )

        request = QueryFeaturesRequest(service_id="svc", layer_id=0)
        client.query_features(request)
        client.query_features(request)

        first = mock_stub.QueryFeatures.call_args_list[0][1]["metadata"]
        second = mock_stub.QueryFeatures.call_args_list[1][1]["metadata"]
        assert ("authorization", "Bearer token-1") in first
        assert ("authorization", "Bearer token-2") in second
        assert provider.calls == 2
        client.close()

    def test_static_metadata_takes_precedence_over_provider(self) -> None:
        provider = _RotatingAuthProvider()
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            mock_stub.QueryFeatures.return_value = pb2.QueryFeaturesResponse()
            stub_cls.return_value = mock_stub
            client = HonuaGrpcClient(
                "localhost:50051",
                channel=channel,
                metadata=[("authorization", "Bearer static")],
                auth_provider=provider,
            )

        client.query_features(QueryFeaturesRequest(service_id="svc", layer_id=0))

        metadata = mock_stub.QueryFeatures.call_args[1]["metadata"]
        assert metadata == [("authorization", "Bearer static")]
        client.close()

    def test_async_client_resolves_async_only_provider_per_call(self) -> None:
        provider = _AsyncOnlyAuthProvider()
        channel = MagicMock()
        with patch(
            "honua_sdk.grpc._generated.geospatial.v1.feature_service_pb2_grpc.FeatureServiceStub"
        ) as stub_cls:
            mock_stub = MagicMock()
            mock_stub.QueryFeatures = AsyncMock(return_value=pb2.QueryFeaturesResponse())
            stub_cls.return_value = mock_stub
            client = HonuaGrpcAsyncClient(
                "localhost:50051", channel=channel, auth_provider=provider
            )

        async def _run() -> None:
            request = QueryFeaturesRequest(service_id="svc", layer_id=0)
            await client.query_features(request)
            await client.query_features(request)

        asyncio.run(_run())

        first = mock_stub.QueryFeatures.call_args_list[0][1]["metadata"]
        second = mock_stub.QueryFeatures.call_args_list[1][1]["metadata"]
        assert ("authorization", "Bearer async-1") in first
        assert ("authorization", "Bearer async-2") in second
        assert provider.calls == 2


class TestHonuaGrpcError:
    """Tests for the HonuaGrpcError exception class."""

    def test_single_error_type_is_shared_across_modules(self) -> None:
        from honua_sdk.grpc import _client as grpc_client_module

        assert grpc_client_module.HonuaGrpcError is RootHonuaGrpcError
        assert GrpcModuleHonuaGrpcError is RootHonuaGrpcError

    def test_inherits_from_honua_error(self) -> None:
        from honua_sdk.errors import HonuaError

        err = RootHonuaGrpcError(grpc.StatusCode.NOT_FOUND, "layer not found")
        assert isinstance(err, HonuaError)

    def test_message_formatting(self) -> None:
        err = RootHonuaGrpcError(grpc.StatusCode.UNAVAILABLE, "connection refused")
        assert "UNAVAILABLE" in str(err)
        assert "connection refused" in str(err)

    def test_attributes(self) -> None:
        err = RootHonuaGrpcError(
            grpc.StatusCode.PERMISSION_DENIED, "forbidden", details={"key": "val"}
        )
        assert err.code == grpc.StatusCode.PERMISSION_DENIED
        assert err.message == "forbidden"
        assert err.details == {"key": "val"}
