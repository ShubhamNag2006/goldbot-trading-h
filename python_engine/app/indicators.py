"""TradingView-compatible EMA 200 High/Low indicator calculator.

Matches TradingView ta.ema(source, length):
- Smoothing factor alpha = 2 / (length + 1).
- Initial seed at index length - 1 is the SMA of the first `length` valid samples.
- Subsequent values: ema[i] = alpha * x[i] + (1 - alpha) * ema[i - 1].
- Strictly excludes weekend and daily rollover-break candles.
"""

from __future__ import annotations

from collections import deque
from decimal import Decimal
from typing import Iterable, Optional

from .config import EMA_PERIOD
from .dst_schedule import is_valid_session_candle
from .models_domain import Candle, EmaSnapshot


def compute_ema_series(values: list[Decimal], period: int = EMA_PERIOD) -> list[Optional[Decimal]]:
    """Return TradingView-compatible EMA series aligned 1:1 with `values`."""
    if period <= 0:
        raise ValueError("EMA period must be positive")
    n = len(values)
    result: list[Optional[Decimal]] = [None] * n
    if n < period:
        return result

    alpha = Decimal(2) / Decimal(period + 1)
    one_minus_alpha = Decimal(1) - alpha
    seed = sum(values[:period], Decimal("0")) / Decimal(period)
    result[period - 1] = seed
    prev = seed
    for idx in range(period, n):
        curr = alpha * values[idx] + one_minus_alpha * prev
        result[idx] = curr
        prev = curr
    return result


class RollingDualEma200:
    """Maintains independent EMA_200_High and EMA_200_Low over valid closed session candles."""

    def __init__(self, period: int = EMA_PERIOD, max_buffer: int = 2500) -> None:
        self.period = period
        self.max_buffer = max(max_buffer, period)
        self.alpha = Decimal(2) / Decimal(period + 1)
        self.one_minus_alpha = Decimal(1) - self.alpha
        self._high_seed_buf: list[Decimal] = []
        self._low_seed_buf: list[Decimal] = []
        self._ema_high: Optional[Decimal] = None
        self._ema_low: Optional[Decimal] = None
        self._seen_times: set[int] = set()
        self._last_time: int = 0
        self.history: deque[EmaSnapshot] = deque(maxlen=self.max_buffer)
        self.valid_candle_count: int = 0

    @property
    def is_ready(self) -> bool:
        return self._ema_high is not None and self._ema_low is not None

    @property
    def latest(self) -> Optional[EmaSnapshot]:
        return self.history[-1] if self.history else None

    def warmup(self, candles: Iterable[Candle]) -> Optional[EmaSnapshot]:
        """Process historical closed mark candles in ascending chronological order."""
        sorted_candles = sorted(candles, key=lambda c: c.time)
        latest_snap: Optional[EmaSnapshot] = None
        for candle in sorted_candles:
            snap = self.update(candle, filter_session=True)
            if snap is not None:
                latest_snap = snap
        return latest_snap

    def update(self, candle: Candle, filter_session: bool = True) -> Optional[EmaSnapshot]:
        """Feed one closed mark candle; returns updated EmaSnapshot or None if skipped."""
        if candle.time in self._seen_times:
            return self.latest
        if candle.time < self._last_time:
            return self.latest
        if filter_session and not is_valid_session_candle(candle.time):
            return None

        self._seen_times.add(candle.time)
        self._last_time = candle.time
        self.valid_candle_count += 1

        if self._ema_high is None or self._ema_low is None:
            self._high_seed_buf.append(candle.high)
            self._low_seed_buf.append(candle.low)
            if len(self._high_seed_buf) < self.period:
                return None
            self._ema_high = sum(self._high_seed_buf, Decimal("0")) / Decimal(self.period)
            self._ema_low = sum(self._low_seed_buf, Decimal("0")) / Decimal(self.period)
            self._high_seed_buf.clear()
            self._low_seed_buf.clear()
        else:
            self._ema_high = self.alpha * candle.high + self.one_minus_alpha * self._ema_high
            self._ema_low = self.alpha * candle.low + self.one_minus_alpha * self._ema_low

        is_crossed = self._ema_low >= self._ema_high
        snapshot = EmaSnapshot(
            time=candle.time,
            ema_200_high=self._ema_high,
            ema_200_low=self._ema_low,
            is_crossed=is_crossed,
        )
        self.history.append(snapshot)
        return snapshot
