"""How a gRPC-Web call ended, in the shape of the errors of a native channel."""

from __future__ import annotations

from dataclasses import dataclass

import grpc
import grpc.aio

from honua_sdk._masked_printing import print_without_credentials


@print_without_credentials
@dataclass(frozen=True, slots=True)
class GrpcWebStatus:
    """Final status and metadata of one gRPC-Web call."""

    code: grpc.StatusCode
    details: str
    initial_metadata: tuple[tuple[str, str], ...]
    trailing_metadata: tuple[tuple[str, str], ...]


class GrpcWebRpcError(grpc.RpcError):  # type: ignore[misc]
    """A failed gRPC-Web call, shaped like the error a native channel raises."""

    def __init__(self, status: GrpcWebStatus) -> None:
        super().__init__(status.details)
        self._status = status

    def code(self) -> grpc.StatusCode:
        return self._status.code

    def details(self) -> str:
        return self._status.details

    def initial_metadata(self) -> tuple[tuple[str, str], ...]:
        return self._status.initial_metadata

    def trailing_metadata(self) -> tuple[tuple[str, str], ...]:
        return self._status.trailing_metadata


def aio_error(error: GrpcWebRpcError) -> grpc.aio.AioRpcError:
    """Return *error* as the error that a native asynchronous channel raises."""
    return grpc.aio.AioRpcError(
        error.code(),
        grpc.aio.Metadata(*error.initial_metadata()),
        grpc.aio.Metadata(*error.trailing_metadata()),
        details=error.details(),
    )
