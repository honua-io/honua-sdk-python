"""Open the server layer or job result a script names."""

from __future__ import annotations

from typing import Any

from ._errors import HonuaGpConfigurationError
from ._output_artifact import output_source_for
from ._resolve import confirm_layer, descriptor_mapping, resolve
from ._session import HonuaSession, LayerAlias, get_session


def layer_alias(name: Any, *, session: HonuaSession) -> LayerAlias | None:
    return session.get_layer(name) if isinstance(name, str) else None


def open_layer_source(name: Any, *, session: HonuaSession | None = None) -> tuple[Any, LayerAlias | None]:
    """Return the source behind ``name`` and its alias, once the server confirms the layer."""

    session = session or get_session()
    alias = layer_alias(name, session=session)
    output_source = output_source_for(alias)
    if output_source is not None:
        return output_source, alias
    resolved = resolve(name, session=session)
    client = session.client()
    if not hasattr(client, "source"):
        raise HonuaGpConfigurationError("Configured Honua client does not expose Source facade.")
    confirm_layer(resolved, session=session)
    return client.source(descriptor_mapping(resolved, session=session)), alias


__all__ = ["layer_alias", "open_layer_source"]
