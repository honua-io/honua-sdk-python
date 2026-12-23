"""Public Cloud-Optimized GeoTIFF (COG) sessions, managed tile clients, and support matrix.

Import detailed COG models, transfer limits, support-matrix helpers, and COG
error types from this submodule to keep the top-level ``honua_sdk`` namespace
focused::

    from honua_sdk.cog import (
        AsyncCogClient,
        AsyncCogSession,
        CogClient,
        CogMetadata,
        CogSession,
        CogSessionOptions,
        CogTileRequest,
        CogTransferLimits,
        HonuaCogError,
        HonuaCogUnsupportedError,
        LOCAL_PURE_PYTHON_COMPRESSIONS,
        SERVER_SUPPORTED_COMPRESSIONS,
        evaluate_cog_support,
    )
"""

from __future__ import annotations

from ._async_cog import AsyncCogClient, AsyncCogSession
from ._cog import CogClient, CogSession
from ._cog_models import (
    DEFAULT_PROMOTION_PROCESS_ID,
    LOCAL_OPTIONAL_CODEC_COMPRESSIONS,
    LOCAL_PURE_PYTHON_COMPRESSIONS,
    SERVER_SUPPORTED_COMPRESSIONS,
    SUPPORTED_COMPRESSIONS,
    SUPPORTED_PREDICTORS,
    SUPPORTED_PUBLIC_TILE_FORMATS,
    SUPPORTED_TILE_MATRIX_SETS,
    CogMask,
    CogMetadata,
    CogOverviewLevel,
    CogRangeRecord,
    CogSessionOptions,
    CogSupportDisposition,
    CogSupportEvaluation,
    CogTileRequest,
    CogTransferLedger,
    CogTransferLimits,
    CogWindowData,
    evaluate_cog_support,
    evaluate_cog_tile_matrix_set,
)
from .errors import (
    CogUnsupportedDetails,
    HonuaCogError,
    HonuaCogUnsupportedError,
    HonuaRasterBudgetError,
    RasterBudgetDetails,
    RasterPromotionHint,
)

__all__ = [
    "DEFAULT_PROMOTION_PROCESS_ID",
    "LOCAL_OPTIONAL_CODEC_COMPRESSIONS",
    "LOCAL_PURE_PYTHON_COMPRESSIONS",
    "SERVER_SUPPORTED_COMPRESSIONS",
    "SUPPORTED_COMPRESSIONS",
    "SUPPORTED_PREDICTORS",
    "SUPPORTED_PUBLIC_TILE_FORMATS",
    "SUPPORTED_TILE_MATRIX_SETS",
    "AsyncCogClient",
    "AsyncCogSession",
    "CogClient",
    "CogMask",
    "CogMetadata",
    "CogOverviewLevel",
    "CogRangeRecord",
    "CogSession",
    "CogSessionOptions",
    "CogSupportDisposition",
    "CogSupportEvaluation",
    "CogTileRequest",
    "CogTransferLedger",
    "CogTransferLimits",
    "CogUnsupportedDetails",
    "CogWindowData",
    "HonuaCogError",
    "HonuaCogUnsupportedError",
    "HonuaRasterBudgetError",
    "RasterBudgetDetails",
    "RasterPromotionHint",
    "evaluate_cog_support",
    "evaluate_cog_tile_matrix_set",
]
