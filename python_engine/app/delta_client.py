"""Read-only Delta Exchange India public market-data client.

Strictly enforces safety.validate_public_delta_url before every HTTP GET request.
Never accepts API keys, never calls private account or order endpoints.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional
from urllib.parse import urlencode

import httpx

from .config import (
    DELTA_PUBLIC_BASE_URL,
    EMA_WARMUP_CANDLES,
    MARK_SYMBOL,
    TIMEFRAME_SECONDS,
    TRADED_SYMBOL,
)
from .dst_schedule import is_valid_session_candle
from .models_domain import Candle
from .safety import assert_paper_trading_invariants, validate_public_delta_url


@dataclass(frozen=True)
class ProductMetadata:
    product_id: int
    symbol: str
    contract_value: Decimal
    contract_unit_currency: str
    tick_size: Decimal
    exchange_taker_commission_rate: Decimal
    exchange_maker_commission_rate: Decimal
    default_leverage: Decimal
    state: str


@dataclass(frozen=True)
class LiveTicker:
    symbol: str
    mark_price: Decimal
    spot_price: Optional[Decimal]
    last_close: Optional[Decimal]
    timestamp_epoch: int  # UTC seconds


class DeltaPublicClient:
    """Async read-only client for Delta Exchange India public market data."""

    def __init__(self, base_url: str = DELTA_PUBLIC_BASE_URL, timeout_seconds: float = 10.0) -> None:
        assert_paper_trading_invariants()
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds

    async def _get_json(self, path: str, params: Optional[dict[str, str | int]] = None) -> dict:
        url = f"{self.base_url}{path}"
        if params:
            url = f"{url}?{urlencode(params)}"
        validate_public_delta_url(url)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.get(url, headers={"Accept": "application/json", "User-Agent": "GoldBot-PaperOnly/1.0"})
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict) or not data.get("success", False):
                raise RuntimeError(f"Delta public API returned unsuccessful response for {path}")
            return data

    async def fetch_product_metadata(self, symbol: str = TRADED_SYMBOL) -> ProductMetadata:
        payload = await self._get_json(f"/products/{symbol}")
        res = payload["result"]
        return ProductMetadata(
            product_id=int(res["id"]),
            symbol=str(res["symbol"]),
            contract_value=Decimal(str(res["contract_value"])),
            contract_unit_currency=str(res.get("contract_unit_currency", "XAUT")),
            tick_size=Decimal(str(res["tick_size"])),
            exchange_taker_commission_rate=Decimal(str(res.get("taker_commission_rate", "0.0001"))),
            exchange_maker_commission_rate=Decimal(str(res.get("maker_commission_rate", "0.0001"))),
            default_leverage=Decimal(str(res.get("default_leverage", "100"))),
            state=str(res.get("state", "unknown")),
        )

    async def fetch_live_ticker(self, symbol: str = TRADED_SYMBOL) -> LiveTicker:
        payload = await self._get_json(f"/tickers/{symbol}")
        res = payload["result"]
        raw_ts = int(res["timestamp"])
        # Delta ticker timestamps are microseconds; normalize safely to seconds.
        ts_sec = raw_ts // 1_000_000 if raw_ts > 10_000_000_000 else raw_ts
        return LiveTicker(
            symbol=str(res["symbol"]),
            mark_price=Decimal(str(res["mark_price"])),
            spot_price=Decimal(str(res["spot_price"])) if res.get("spot_price") is not None else None,
            last_close=Decimal(str(res["close"])) if res.get("close") is not None else None,
            timestamp_epoch=ts_sec,
        )

    async def fetch_candles_range(
        self,
        symbol: str,
        start_epoch: int,
        end_epoch: int,
        resolution: str = "5m",
    ) -> list[Candle]:
        payload = await self._get_json(
            "/history/candles",
            {"resolution": resolution, "symbol": symbol, "start": start_epoch, "end": end_epoch},
        )
        rows = payload.get("result") or []
        candles: list[Candle] = []
        for row in rows:
            ts = int(row["time"])
            if ts % TIMEFRAME_SECONDS != 0:
                continue
            candles.append(
                Candle(
                    time=ts,
                    open=Decimal(str(row["open"])),
                    high=Decimal(str(row["high"])),
                    low=Decimal(str(row["low"])),
                    close=Decimal(str(row["close"])),
                    volume=Decimal(str(row["volume"])) if row.get("volume") is not None else None,
                    source=symbol,
                )
            )
        candles.sort(key=lambda c: c.time)
        return candles

    async def fetch_warmup_mark_candles(
        self,
        end_epoch: int,
        min_valid_candles: int = EMA_WARMUP_CANDLES,
        page_candles: int = 1000,
    ) -> list[Candle]:
        """Paginate backwards until at least `min_valid_candles` valid closed session candles exist."""
        collected: dict[int, Candle] = {}
        valid_count = 0
        cursor_end = (end_epoch // TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS - TIMEFRAME_SECONDS
        max_pages = 12

        for _ in range(max_pages):
            cursor_start = cursor_end - (page_candles * TIMEFRAME_SECONDS)
            batch = await self.fetch_candles_range(MARK_SYMBOL, cursor_start, cursor_end, "5m")
            if not batch:
                break
            for c in batch:
                if c.time <= cursor_end and c.time not in collected:
                    collected[c.time] = c
                    if is_valid_session_candle(c.time):
                        valid_count += 1
            if valid_count >= min_valid_candles:
                break
            cursor_end = min(c.time for c in batch) - TIMEFRAME_SECONDS

        return sorted(collected.values(), key=lambda c: c.time)

    async def fetch_latest_closed_pair(self, now_epoch: int) -> tuple[list[Candle], list[Candle]]:
        """Fetch recent closed MARK:XAUTUSD and XAUTUSD candles excluding the forming bar."""
        last_closed_open = ((now_epoch // TIMEFRAME_SECONDS) - 1) * TIMEFRAME_SECONDS
        start = last_closed_open - (12 * TIMEFRAME_SECONDS)
        end = last_closed_open + TIMEFRAME_SECONDS - 1
        mark_candles = await self.fetch_candles_range(MARK_SYMBOL, start, end, "5m")
        traded_candles = await self.fetch_candles_range(TRADED_SYMBOL, start, end, "5m")
        # Strictly strip any forming candle (open_time > last_closed_open)
        mark_closed = [c for c in mark_candles if c.time <= last_closed_open]
        traded_closed = [c for c in traded_candles if c.time <= last_closed_open]
        return mark_closed, traded_closed
