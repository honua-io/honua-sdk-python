"""Which hosts get the credentials of a direct COG session."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

from ._cog_models import CogSessionOptions
from ._cog_transport import extract_stac_cog_url
from ._geoprocessing_lifecycle import TrustedOrigin, normalize_approved_origins
from ._http import _insecure_http_opted_in_by_env, extract_trusted_authority
from ._redaction import redact_url
from .errors import HonuaCogError


def _approved_origins(options: CogSessionOptions) -> frozenset[TrustedOrigin]:
    if isinstance(options.approved_origins, str):
        raise TypeError("Pass approved_origins as a sequence of addresses, not as one string.")
    may_be_plain = options.allow_insecure_http or _insecure_http_opted_in_by_env()
    plain = [each for each in options.approved_origins if may_be_plain and httpx.URL(each).scheme == "http"]
    others = [each for each in options.approved_origins if each not in plain]
    return normalize_approved_origins(others) | {extract_trusted_authority(httpx.URL(each)) for each in plain}


def approved_stac_cog_url(asset: Mapping[str, Any], options: CogSessionOptions | None) -> str:
    """Return the address of a STAC asset, and refuse one that would get a credential without approval."""
    url = extract_stac_cog_url(asset)
    if options is None or not options.holds_credentials:
        return url
    approved = _approved_origins(options)
    if extract_trusted_authority(httpx.URL(url)) not in approved:
        raise HonuaCogError(
            "unapproved-origin",
            f"The STAC asset is at {redact_url(url)}, which is not one of the approved_origins of CogSessionOptions,"
            " so it does not get your credentials. Approve its origin, or open it without credentials.",
        )
    return url


__all__ = ["approved_stac_cog_url"]
