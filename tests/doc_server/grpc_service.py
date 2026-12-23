"""The gRPC FeatureService of the offline server, on a local port."""

from __future__ import annotations

import struct
from collections.abc import Callable, Iterator
from concurrent import futures
from contextlib import contextmanager
from functools import partial
from typing import Any
from unittest import mock

import grpc
import httpx

from examples.offline_replica_sync import _encode_replica_page
from honua_sdk.grpc._generated.geospatial.v1 import feature_service_pb2 as messages
from honua_sdk.grpc._generated.geospatial.v1 import spatial_types_pb2 as spatial

from .layers import LAYERS, SQUARES, Layer
from .routes import Handler

_GRPC_WEB = "application/grpc-web+proto"
_TRAILER = 0x80
_SERVICE = "geospatial.v1.FeatureService"


def _layer(request: Any, context: grpc.ServicerContext) -> Layer:
    layer = LAYERS.get((request.service_id, request.layer_id))
    if layer is None:
        context.abort(grpc.StatusCode.NOT_FOUND, f"No Layer {request.service_id}/{request.layer_id}")
        raise AssertionError("abort() always raises")
    return layer


def _features(request: Any, context: grpc.ServicerContext) -> list[spatial.Feature]:
    layer = _layer(request, context)
    return [_feature(layer, row) for row in range(len(SQUARES))]


def _feature(layer: Layer, row: int) -> spatial.Feature:
    attributes = layer.attributes()[row]
    feature = spatial.Feature(id=attributes[layer.object_id_field])
    for name, value in attributes.items():
        member = {str: "string_value", int: "int64_value", float: "double_value"}[type(value)]
        setattr(feature.attributes[name], member, value)
    ring = feature.geometry.polygon.rings.add()
    for x, y in SQUARES[row].exterior.coords:
        ring.coords.add(x=x, y=y)
    return feature


def _query(request: Any, context: grpc.ServicerContext) -> messages.QueryFeaturesResponse:
    features = _features(request, context)
    return messages.QueryFeaturesResponse(features=features, count=len(features))


def _query_stream(request: Any, context: grpc.ServicerContext) -> Iterator[messages.FeaturePage]:
    first, *rest = _features(request, context)
    yield messages.FeaturePage(features=[first])
    yield messages.FeaturePage(features=rest, is_last_page=True)


def _apply_edits(request: Any, context: grpc.ServicerContext) -> messages.ApplyEditsResponse:
    layer = _layer(request, context)
    for feature in (*request.adds, *request.updates):
        if unknown := layer.refused_fields(list(feature.attributes)):
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, f"Unknown fields: {', '.join(unknown)}")
    response = messages.ApplyEditsResponse()
    for index, _feature_to_add in enumerate(request.adds):
        response.add_results.add(object_id=100 + index, success=True)
    for feature in request.updates:
        response.update_results.add(object_id=feature.id, success=True)
    for object_id in request.deletes:
        response.delete_results.add(object_id=object_id, success=True)
    return response


def _download_replica_page(_request: bytes, _context: grpc.ServicerContext) -> bytes:
    return _encode_replica_page([(10, "Valve North", (-157.85, 21.31))], checkpoint="generation-10")


def _unary(respond: Callable[[Any, grpc.ServicerContext], Any], request_type: Any, response_type: Any) -> grpc.RpcMethodHandler:
    return grpc.unary_unary_rpc_method_handler(respond, request_type.FromString, response_type.SerializeToString)


def _handlers() -> grpc.GenericRpcHandler:
    return grpc.method_handlers_generic_handler(
        _SERVICE,
        {
            "QueryFeatures": _unary(_query, messages.QueryFeaturesRequest, messages.QueryFeaturesResponse),
            "QueryFeaturesStream": grpc.unary_stream_rpc_method_handler(
                _query_stream, messages.QueryFeaturesRequest.FromString, messages.FeaturePage.SerializeToString
            ),
            "ApplyEdits": _unary(_apply_edits, messages.ApplyEditsRequest, messages.ApplyEditsResponse),
            "DownloadReplicaPage": grpc.unary_unary_rpc_method_handler(_download_replica_page),
        },
    )


def _frame(flags: int, payload: bytes) -> bytes:
    return struct.pack(">BI", flags, len(payload)) + payload


def _answer_grpc_web(channel: grpc.Channel, request: httpx.Request) -> httpx.Response:
    """Pass the one message of a gRPC-Web request to the service, and frame its replies."""
    if request.headers.get("content-type") != _GRPC_WEB:
        return httpx.Response(404)
    message = request.content[struct.calcsize(">BI") :]
    replies = channel.unary_stream(request.url.path)(message)
    body = b"".join(_frame(0, reply) for reply in replies) + _frame(_TRAILER, b"grpc-status: 0\r\n")
    return httpx.Response(200, content=body, headers={"content-type": _GRPC_WEB})


@contextmanager
def grpc_service() -> Iterator[Handler]:
    """Run the service, connect every channel to it, and yield the handler of its gRPC-Web requests."""
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
    server.add_generic_rpc_handlers((_handlers(),))
    target = f"127.0.0.1:{server.add_insecure_port('127.0.0.1:0')}"
    server.start()
    connect, connect_async = grpc.insecure_channel, grpc.aio.insecure_channel
    with (
        mock.patch.object(grpc, "insecure_channel", lambda _target, *_args, **_kwargs: connect(target)),
        mock.patch.object(grpc, "secure_channel", lambda _target, *_args, **_kwargs: connect(target)),
        mock.patch.object(grpc.aio, "insecure_channel", lambda _target, *_args, **_kwargs: connect_async(target)),
        mock.patch.object(grpc.aio, "secure_channel", lambda _target, *_args, **_kwargs: connect_async(target)),
        connect(target) as channel,
    ):
        yield partial(_answer_grpc_web, channel)
    server.stop(grace=None)
