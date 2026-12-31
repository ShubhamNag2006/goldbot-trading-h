"""Pure-Python domain models and enums for GoldBot deterministic state machine."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Optional


class SupervisionMode(str, Enum):
    AUTOMATIC = "AUTOMATIC"
    MANUAL_APPROVAL = "MANUAL_APPROVAL"
    MONITORING_ONLY = "MONITORING_ONLY"


class CyclePhase(str, Enum):
    OBSERVATION = "OBSERVATION"
    REAL_ELIGIBLE = "REAL_ELIGIBLE"


class Direction(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class EngineStatus(str, Enum):
    IDLE = "IDLE"
    PENDING_ORDER_SUBMIT = "PENDING_ORDER_SUBMIT"
    PENDING_ENTRY = "PENDING_ENTRY"
    POSITION_OPEN = "POSITION_OPEN"
    WEEKEND_SHADOW_WATCH = "WEEKEND_SHADOW_WATCH"
    PAUSED_EMA_CROSS = "PAUSED_EMA_CROSS"
    PAUSED_NEW_ENTRIES = "PAUSED_NEW_ENTRIES"
    PAUSED_RECOVERY_REVIEW = "PAUSED_RECOVERY_REVIEW"
    PAUSED_STALE_PRICE = "PAUSED_STALE_PRICE"


class ExitReason(str, Enum):
    TP = "TP"
    SL = "SL"
    SATURDAY_FORCE_CLOSE_PROFIT = "SATURDAY_FORCE_CLOSE_PROFIT"
    SATURDAY_FORCE_CLOSE_SHADOW = "SATURDAY_FORCE_CLOSE_SHADOW"


class CancelReason(str, Enum):
    EMA_TOUCH = "EMA_TOUCH"
    OPPOSITE_20_BOUNDARY = "OPPOSITE_20_BOUNDARY"
    WEEKEND_CLOSE_PENDING_CANCEL = "WEEKEND_CLOSE_PENDING_CANCEL"
    OPERATOR_REJECTED = "OPERATOR_REJECTED"


def quantize_price(value: Decimal, tick_size: Decimal) -> Decimal:
    """Round a price strictly to the exchange product tick_size."""
    if tick_size <= Decimal("0"):
        raise ValueError("tick_size must be positive")
    return (value / tick_size).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * tick_size


def quantize_money(value: Decimal) -> Decimal:
    """Round USD monetary figures to 6 decimal places for exact ledger auditability."""
    return value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Candle:
    time: int  # Exact UTC 300-second opening epoch
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Optional[Decimal] = None
    source: str = "MARK:XAUTUSD"


@dataclass(frozen=True)
class MatchedCandlePair:
    time: int
    mark: Candle
    traded: Candle


@dataclass(frozen=True)
class EmaSnapshot:
    time: int
    ema_200_high: Decimal
    ema_200_low: Decimal
    is_crossed: bool  # True when EMA_200_Low >= EMA_200_High


@dataclass
class PendingOrder:
    order_id: str
    signal_id: str
    direction: Direction
    trigger_price: Decimal
    tp_price: Decimal
    sl_price: Decimal
    quantity: int
    phase: CyclePhase
    lot_step: int
    created_at_epoch: int
    source_candle_time: int
    last_trailed_candle_time: int
    status: str  # "PENDING_ORDER_SUBMIT" | "PENDING_ENTRY"
    supervision_mode: SupervisionMode
    trail_count: int = 0
    retry_count: int = 0


@dataclass
class TradeProposal:
    proposal_id: str
    signal_id: str
    direction: Direction
    trigger_price: Decimal
    tp_price: Decimal
    sl_price: Decimal
    quantity: int
    phase: CyclePhase
    lot_step: int
    candle_time: int
    ema_200_high: Decimal
    ema_200_low: Decimal
    traded_ref_price: Decimal
    created_at_epoch: int
    status: str = "AWAITING_APPROVAL"  # AWAITING_APPROVAL | APPROVED | REJECTED | INVALIDATED
    decided_at_epoch: Optional[int] = None
    decision_note: str = ""


@dataclass
class OpenPosition:
    position_id: str
    order_id: str
    signal_id: str
    direction: Direction
    trigger_price: Decimal
    entry_price: Decimal
    tp_price: Decimal
    sl_price: Decimal
    quantity: int
    contract_value: Decimal
    phase: CyclePhase
    lot_step: int
    opened_at_epoch: int
    supervision_mode: SupervisionMode


@dataclass
class ShadowWatchPlan:
    shadow_id: str
    source_position_id: str
    direction: Direction
    original_trigger_price: Decimal
    original_entry_price: Decimal
    tp_price: Decimal
    sl_price: Decimal
    quantity: int
    contract_value: Decimal
    phase: CyclePhase
    lot_step: int
    saturday_close_epoch: int
    saturday_close_price: Decimal
    actual_close_net_pnl: Decimal
    status: str = "WATCHING"  # WATCHING | RESOLVED_WIN | RESOLVED_LOSS
    resolved_at_epoch: Optional[int] = None
    resolved_price: Optional[Decimal] = None
    resolution_reason: Optional[str] = None


@dataclass
class CompletedTrade:
    trade_id: str
    position_id: str
    direction: Direction
    trigger_price: Decimal
    entry_price: Decimal
    exit_price: Decimal
    tp_price: Decimal
    sl_price: Decimal
    quantity: int
    contract_value: Decimal
    gross_pnl: Decimal
    entry_fee: Decimal
    exit_fee: Decimal
    total_fees: Decimal
    funding_fee: Decimal
    net_pnl: Decimal
    exit_reason: str
    phase: CyclePhase
    lot_step: int
    supervision_mode: SupervisionMode
    opened_at_epoch: int
    closed_at_epoch: int
    shadow_outcome: Optional[str] = None


@dataclass
class CancelledRecord:
    cancel_id: str
    order_id: str
    direction: Direction
    trigger_price: Decimal
    reason: CancelReason
    phase: CyclePhase
    lot_step: int
    candle_time: int
    timestamp_epoch: int
    mark_price: Optional[Decimal] = None
    ema_200_high: Optional[Decimal] = None
    ema_200_low: Optional[Decimal] = None


@dataclass
class StrategyEvent:
    event_id: str
    event_type: str
    timestamp_epoch: int
    message: str
    payload: dict = field(default_factory=dict)


@dataclass
class GoldBotState:
    supervision_mode: SupervisionMode = SupervisionMode.AUTOMATIC
    entries_paused: bool = False
    engine_status: EngineStatus = EngineStatus.IDLE
    cycle_phase: CyclePhase = CyclePhase.OBSERVATION
    observation_losses: int = 0
    lot_step: int = 0
    current_quantity: int = 100
    awaiting_ema_band_touch: bool = False
    ema_cross_paused: bool = False
    recovery_review_required: bool = False
    stale_price_warning: bool = False
    last_processed_candle_time: int = 0
    last_mark_price: Optional[Decimal] = None
    last_mark_price_epoch: int = 0
    pending_order: Optional[PendingOrder] = None
    pending_proposal: Optional[TradeProposal] = None
    open_position: Optional[OpenPosition] = None
    shadow_watch: Optional[ShadowWatchPlan] = None
    completed_trades: list[CompletedTrade] = field(default_factory=list)
    cancelled_records: list[CancelledRecord] = field(default_factory=list)
    processed_event_ids: set[str] = field(default_factory=set)
    events: list[StrategyEvent] = field(default_factory=list)
    observation_realized_pnl: Decimal = Decimal("0")
    real_eligible_realized_pnl: Decimal = Decimal("0")
    observation_wins: int = 0
    observation_total_losses: int = 0
    real_wins: int = 0
    real_losses: int = 0
