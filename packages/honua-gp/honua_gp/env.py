"""env shim -- module-level attributes mirrored to the session."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, ClassVar

from ._session import get_session


class _EnvProxy:
    """Attribute proxy that mirrors writes to the global session."""

    __slots__ = ()

    _ALIASES: ClassVar[Mapping[str, str]] = MappingProxyType(
        {
            "workspace": "workspace",
            "scratchWorkspace": "scratch_workspace",
            "outputCoordinateSystem": "output_coordinate_system",
            "overwriteOutput": "overwrite_output",
            "parallelProcessingFactor": "parallel_processing_factor",
        }
    )

    def __getattr__(self, name: str) -> Any:
        session = get_session()
        if name in self._ALIASES:
            return getattr(session, self._ALIASES[name])
        if name in session.extra_env_options:
            return session.extra_env_options[name]
        return None

    def __setattr__(self, name: str, value: Any) -> None:
        session = get_session()
        if name in self._ALIASES:
            setattr(session, self._ALIASES[name], value)
            return
        # Unknown env attributes are accepted to keep customer scripts running;
        # they are stored on ``extra_env_options`` (NOT ``extra_client_options``)
        # so common legacy writes like ``env.extent`` cannot leak into
        # the ``HonuaClient(**kwargs)`` constructor and trip its closed
        # keyword signature with ``TypeError``.
        session.extra_env_options[name] = value

    def __dir__(self) -> list[str]:
        return sorted((*self._ALIASES, *get_session().extra_env_options))


workspace = None  # placeholder for IDE introspection only
scratchWorkspace = None
outputCoordinateSystem = None
overwriteOutput = False
parallelProcessingFactor: str | None = None


# The real scripting API exposes ``env`` as a module-like attribute that supports
# attribute set/get. The proxy instance mirrors that semantics.
env = _EnvProxy()


__all__ = ["env"]
