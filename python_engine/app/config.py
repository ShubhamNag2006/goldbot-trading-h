"""Configuration and non-negotiable paper-trading safety constants for GoldBot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

# Non-negotiable safety constants — hard-locked at module level.
ALLOW_PRIVATE_ENDPOINTS: bool = False
ALLOW_ORDER_PLACEMENT: bool = False
ALLOW_LIVE_TRADING: bool = False
TRADING_MODE: str = "PAPER_ONLY"

# Hardcoded read-only Delta Exchange India public API host allowlist.
ALLOWED_PUBLIC_HOSTS: frozenset[str] = frozenset({"api.india.delta.exchange"})
DELTA_PUBLIC_BASE_URL: str = "https://api.india.delta.exchange/v2"

# Strategy constants.
TRADED_SYMBOL: str = "XAUTUSD"
MARK_SYMBOL: str = "MARK:XAUTUSD"
TIMEFRAME_SECONDS: int = 300
CANDLE_CLOSE_DELAY_SECONDS: int = 5
MARK_POLL_INTERVAL_SECONDS: int = 15
STALE_PRICE_THRESHOLD_SECONDS: int = 120
EMA_PERIOD: int = 200
EMA_WARMUP_CANDLES: int = 2000
SIMULATED_LEVERAGE: int = 100
DEFAULT_CONTRACT_VALUE: Decimal = Decimal("0.001")
DEFAULT_TICK_SIZE: Decimal = Decimal("0.01")
SIMULATED_TAKER_FEE_RATE: Decimal = Decimal("0.0005")  # 0.05% per side
FUNDING_FEE_USD: Decimal = Decimal("0")
ENTRY_OFFSET_USD: Decimal = Decimal("0.10")
TP_SL_DISTANCE_USD: Decimal = Decimal("20.00")
OBSERVATION_LOSS_PROMOTION_COUNT: int = 3
LOT_SEQUENCE: tuple[int, ...] = (100, 200, 400, 900, 1800)


@dataclass(frozen=True)
class EngineSettings:
    """Environment-driven settings for the deployable FastAPI service."""

    database_url: str
    data_dir: Path
    shared_secret: str
    approval_timeout_policy: str  # "FAIL_CLOSED" until explicitly configured
    google_sheet_name: str
    google_sheet_id: str
    cors_origins: tuple[str, ...]
    delta_base_url: str = DELTA_PUBLIC_BASE_URL
    allow_private_endpoints: bool = ALLOW_PRIVATE_ENDPOINTS
    allow_order_placement: bool = ALLOW_ORDER_PLACEMENT
    allow_live_trading: bool = ALLOW_LIVE_TRADING
    trading_mode: str = TRADING_MODE


def load_settings() -> EngineSettings:
    """Load runtime configuration from environment variables with safe defaults."""
    data_dir = Path(os.getenv("GOLDBOT_DATA_DIR", "data")).resolve()
    database_url = os.getenv(
        "DATABASE_URL",
        f"sqlite:///{(data_dir / 'goldbot.db').as_posix()}",
    )
    raw_origins = os.getenv("CORS_ORIGINS", "http://127.0.0.1:3000,http://localhost:3000")
    origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip())

    # Strictly fail closed on unresolved manual approval policy until configured.
    timeout_policy = os.getenv("APPROVAL_TIMEOUT_POLICY", "FAIL_CLOSED").upper()
    if timeout_policy != "FAIL_CLOSED":
        timeout_policy = "FAIL_CLOSED"

    return EngineSettings(
        database_url=database_url,
        data_dir=data_dir,
        shared_secret=os.getenv("ENGINE_SHARED_SECRET", ""),
        approval_timeout_policy=timeout_policy,
        google_sheet_name=os.getenv("GOOGLE_SHEET_NAME", "200EMA PIPELINE"),
        google_sheet_id=os.getenv("GOOGLE_SHEET_ID", ""),
        cors_origins=origins,
    )
