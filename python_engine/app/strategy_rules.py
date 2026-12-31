"""Deterministic GoldBot XAUTUSD paper-trading strategy state machine.

Implements Sections 4-15 of the GoldBot specification strictly with Decimal arithmetic,
exact UTC 300-second candle matching, idempotency protection, and zero fabricated fills.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Optional

from .config import (
    DEFAULT_CONTRACT_VALUE,
    DEFAULT_TICK_SIZE,
    ENTRY_OFFSET_USD,
    FUNDING_FEE_USD,
    LOT_SEQUENCE,
    OBSERVATION_LOSS_PROMOTION_COUNT,
    SIMULATED_TAKER_FEE_RATE,
    STALE_PRICE_THRESHOLD_SECONDS,
    TP_SL_DISTANCE_USD,
)
from .dst_schedule import (
    SessionStatus,
    classify_session,
    is_valid_session_candle,
    utc_from_epoch,
)
from .models_domain import (
    CancelReason,
    CancelledRecord,
    Candle,
    CompletedTrade,
    CyclePhase,
    Direction,
    EmaSnapshot,
    EngineStatus,
    ExitReason,
    GoldBotState,
    MatchedCandlePair,
    OpenPosition,
    PendingOrder,
    ShadowWatchPlan,
    StrategyEvent,
    SupervisionMode,
    TradeProposal,
    quantize_money,
    quantize_price,
)
from .safety import assert_paper_trading_invariants


def match_candle_pairs(
    mark_candles: list[Candle],
    traded_candles: list[Candle],
) -> dict[int, MatchedCandlePair]:
    """Match MARK:XAUTUSD and traded XAUTUSD candles strictly by exact UTC 300s open epoch."""
    mark_by_time = {c.time: c for c in mark_candles if c.time % 300 == 0}
    traded_by_time = {c.time: c for c in traded_candles if c.time % 300 == 0}
    matched: dict[int, MatchedCandlePair] = {}
    for ts in sorted(mark_by_time.keys()):
        if ts in traded_by_time:
            matched[ts] = MatchedCandlePair(time=ts, mark=mark_by_time[ts], traded=traded_by_time[ts])
    return matched


def calculate_trade_pnl(
    direction: Direction,
    entry_price: Decimal,
    exit_price: Decimal,
    quantity: int,
    contract_value: Decimal = DEFAULT_CONTRACT_VALUE,
    taker_fee_rate: Decimal = SIMULATED_TAKER_FEE_RATE,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Compute (gross_pnl, entry_fee, exit_fee, total_fees, net_pnl) using verified contract spec."""
    qty_dec = Decimal(quantity)
    contract_qty = qty_dec * contract_value
    if direction == Direction.BUY:
        gross = (exit_price - entry_price) * contract_qty
    else:
        gross = (entry_price - exit_price) * contract_qty

    entry_notional = entry_price * contract_qty
    exit_notional = exit_price * contract_qty
    entry_fee = entry_notional * taker_fee_rate
    exit_fee = exit_notional * taker_fee_rate
    total_fees = entry_fee + exit_fee
    net = gross - total_fees - FUNDING_FEE_USD
    return (
        quantize_money(gross),
        quantize_money(entry_fee),
        quantize_money(exit_fee),
        quantize_money(total_fees),
        quantize_money(net),
    )


def detect_signal_direction(mark_candle: Candle, ema: EmaSnapshot) -> Optional[Direction]:
    """Detect BUY or SELL signal strictly on a closed MARK:XAUTUSD candle."""
    if ema.is_crossed:
        return None
    if mark_candle.close == mark_candle.open:
        return None  # Doji rejected

    band_high = ema.ema_200_high
    band_low = ema.ema_200_low

    # BUY: red candle (close < open), completely above both EMA boundaries
    if (
        mark_candle.close < mark_candle.open
        and mark_candle.low > band_high
        and mark_candle.close > band_high
        and mark_candle.low > band_low
        and mark_candle.close > band_low
    ):
        return Direction.BUY

    # SELL: green candle (close > open), completely below both EMA boundaries
    if (
        mark_candle.close > mark_candle.open
        and mark_candle.high < band_low
        and mark_candle.close < band_low
        and mark_candle.high < band_high
        and mark_candle.close < band_high
    ):
        return Direction.SELL

    return None


def candle_touches_ema_band(mark_candle: Candle, ema: EmaSnapshot) -> bool:
    """Return True if candle range [low, high] overlaps [min(EMA_H, EMA_L), max(EMA_H, EMA_L)]."""
    band_min = min(ema.ema_200_high, ema.ema_200_low)
    band_max = max(ema.ema_200_high, ema.ema_200_low)
    return mark_candle.low <= band_max and mark_candle.high >= band_min


def compute_entry_levels(
    direction: Direction,
    traded_candle: Candle,
    tick_size: Decimal = DEFAULT_TICK_SIZE,
) -> tuple[Decimal, Decimal, Decimal]:
    """Compute quantized (trigger, tp, sl) from traded candle reference High/Low."""
    if direction == Direction.BUY:
        trigger = quantize_price(traded_candle.high + ENTRY_OFFSET_USD, tick_size)
        tp = quantize_price(trigger + TP_SL_DISTANCE_USD, tick_size)
        sl = quantize_price(trigger - TP_SL_DISTANCE_USD, tick_size)
    else:
        trigger = quantize_price(traded_candle.low - ENTRY_OFFSET_USD, tick_size)
        tp = quantize_price(trigger - TP_SL_DISTANCE_USD, tick_size)
        sl = quantize_price(trigger + TP_SL_DISTANCE_USD, tick_size)
    return trigger, tp, sl


class GoldBotStrategyMachine:
    """Pure, deterministic paper-trading state machine enforcing every GoldBot rule."""

    def __init__(
        self,
        state: Optional[GoldBotState] = None,
        tick_size: Decimal = DEFAULT_TICK_SIZE,
        contract_value: Decimal = DEFAULT_CONTRACT_VALUE,
        taker_fee_rate: Decimal = SIMULATED_TAKER_FEE_RATE,
        stale_threshold_seconds: int = STALE_PRICE_THRESHOLD_SECONDS,
    ) -> None:
        assert_paper_trading_invariants()
        self.state = state if state is not None else GoldBotState()
        self.tick_size = tick_size
        self.contract_value = contract_value
        self.taker_fee_rate = taker_fee_rate
        self.stale_threshold_seconds = stale_threshold_seconds

    def _record_event(
        self,
        event_id: str,
        event_type: str,
        timestamp_epoch: int,
        message: str,
        payload: Optional[dict] = None,
    ) -> bool:
        """Append event idempotently. Returns False if event_id was already processed."""
        if event_id in self.state.processed_event_ids:
            return False
        self.state.processed_event_ids.add(event_id)
        self.state.events.append(
            StrategyEvent(
                event_id=event_id,
                event_type=event_type,
                timestamp_epoch=timestamp_epoch,
                message=message,
                payload=payload or {},
            )
        )
        return True

    def _refresh_status(self) -> None:
        if self.state.recovery_review_required:
            self.state.engine_status = EngineStatus.PAUSED_RECOVERY_REVIEW
        elif self.state.shadow_watch is not None and self.state.shadow_watch.status == "WATCHING":
            self.state.engine_status = EngineStatus.WEEKEND_SHADOW_WATCH
        elif self.state.open_position is not None:
            self.state.engine_status = EngineStatus.POSITION_OPEN
        elif self.state.pending_order is not None:
            self.state.engine_status = (
                EngineStatus.PENDING_ORDER_SUBMIT
                if self.state.pending_order.status == "PENDING_ORDER_SUBMIT"
                else EngineStatus.PENDING_ENTRY
            )
        elif self.state.stale_price_warning:
            self.state.engine_status = EngineStatus.PAUSED_STALE_PRICE
        elif self.state.ema_cross_paused:
            self.state.engine_status = EngineStatus.PAUSED_EMA_CROSS
        elif self.state.entries_paused:
            self.state.engine_status = EngineStatus.PAUSED_NEW_ENTRIES
        else:
            self.state.engine_status = EngineStatus.IDLE

    def _reset_to_observation_zero(self) -> None:
        self.state.cycle_phase = CyclePhase.OBSERVATION
        self.state.observation_losses = 0
        self.state.lot_step = 0
        self.state.current_quantity = LOT_SEQUENCE[0]

    def _apply_win_outcome(self, is_observation: bool) -> None:
        if is_observation:
            self.state.observation_wins += 1
        else:
            self.state.real_wins += 1
        self._reset_to_observation_zero()
        self.state.awaiting_ema_band_touch = True

    def _apply_loss_outcome(self, is_observation: bool) -> None:
        if is_observation:
            self.state.observation_total_losses += 1
            self.state.observation_losses += 1
            if self.state.observation_losses >= OBSERVATION_LOSS_PROMOTION_COUNT:
                self.state.cycle_phase = CyclePhase.REAL_ELIGIBLE
                self.state.observation_losses = 0
                self.state.lot_step = 0
                self.state.current_quantity = LOT_SEQUENCE[0]
        else:
            self.state.real_losses += 1
            if self.state.lot_step >= len(LOT_SEQUENCE) - 1:
                # Loss at 1800 lots wraps back to OBSERVATION 0/3.
                self._reset_to_observation_zero()
            else:
                self.state.lot_step += 1
                self.state.current_quantity = LOT_SEQUENCE[self.state.lot_step]
        self.state.awaiting_ema_band_touch = True

    def _is_price_stale(self, price_epoch: int, now_epoch: int) -> bool:
        if price_epoch <= 0:
            return True
        return (now_epoch - price_epoch) > self.stale_threshold_seconds

    def _can_submit_stop_market_now(self, direction: Direction, trigger: Decimal, mark_price: Optional[Decimal]) -> bool:
        """Safe auto-retry rule: do not simulate fill if mark already beyond trigger or missing."""
        if mark_price is None:
            return False
        if direction == Direction.BUY:
            return mark_price < trigger
        return mark_price > trigger

    # ── Operator Controls ────────────────────────────────────────────

    def set_supervision_mode(self, mode: SupervisionMode, now_epoch: int) -> None:
        assert_paper_trading_invariants()
        prev = self.state.supervision_mode
        self.state.supervision_mode = mode
        if mode != SupervisionMode.MANUAL_APPROVAL and self.state.pending_proposal is not None:
            self.state.pending_proposal.status = "INVALIDATED"
            self.state.pending_proposal.decided_at_epoch = now_epoch
            self.state.pending_proposal.decision_note = f"Mode switched from {prev.value} to {mode.value}"
            self.state.pending_proposal = None
        self._record_event(
            f"mode:{mode.value}:{now_epoch}:{uuid.uuid4().hex[:6]}",
            "SUPERVISION_MODE_CHANGED",
            now_epoch,
            f"Supervision mode changed from {prev.value} to {mode.value}.",
            {"previous_mode": prev.value, "new_mode": mode.value},
        )
        self._refresh_status()

    def pause_new_entries(self, now_epoch: int, reason: str = "Operator paused new entries") -> None:
        self.state.entries_paused = True
        self._record_event(
            f"pause:{now_epoch}:{uuid.uuid4().hex[:6]}",
            "NEW_ENTRIES_PAUSED",
            now_epoch,
            reason,
        )
        self._refresh_status()

    def resume_new_entries(self, now_epoch: int) -> None:
        self.state.entries_paused = False
        self.state.recovery_review_required = False
        self._record_event(
            f"resume:{now_epoch}:{uuid.uuid4().hex[:6]}",
            "NEW_ENTRIES_RESUMED",
            now_epoch,
            "Operator resumed new entries.",
        )
        self._refresh_status()

    def approve_proposal(
        self,
        proposal_id: str,
        mark_price: Optional[Decimal],
        mark_price_epoch: int,
        now_epoch: int,
        current_ema: Optional[EmaSnapshot],
    ) -> tuple[bool, str]:
        """Revalidate conditions and convert a MANUAL_APPROVAL proposal into a paper pending order."""
        assert_paper_trading_invariants()
        prop = self.state.pending_proposal
        if prop is None or prop.proposal_id != proposal_id or prop.status != "AWAITING_APPROVAL":
            return False, "No matching active proposal awaiting approval."
        if self.state.entries_paused or self.state.recovery_review_required:
            return False, "New entries are currently paused."
        if self.state.open_position is not None or self.state.pending_order is not None or self.state.shadow_watch is not None:
            prop.status = "INVALIDATED"
            prop.decided_at_epoch = now_epoch
            prop.decision_note = "Active cycle already exists."
            self.state.pending_proposal = None
            return False, "Proposal invalidated: active cycle already exists."
        if self.state.awaiting_ema_band_touch:
            prop.status = "INVALIDATED"
            prop.decided_at_epoch = now_epoch
            prop.decision_note = "EMA retest lock is active."
            self.state.pending_proposal = None
            return False, "Proposal invalidated: EMA retest lock is active."
        if current_ema is None or current_ema.is_crossed:
            prop.status = "INVALIDATED"
            prop.decided_at_epoch = now_epoch
            prop.decision_note = "EMA band invalid or crossed."
            self.state.pending_proposal = None
            return False, "Proposal invalidated: EMA band is invalid or crossed."
        session = classify_session(utc_from_epoch(now_epoch))
        if session.status != SessionStatus.OPEN:
            return False, f"Market is not open for new entries ({session.status.value})."
        if mark_price is None or self._is_price_stale(mark_price_epoch, now_epoch):
            return False, "Mark price missing or stale (>120s). Approval blocked until fresh data arrives."

        # Check opposite $20 invalidation before accepting
        if prop.direction == Direction.BUY and mark_price <= prop.sl_price:
            prop.status = "INVALIDATED"
            prop.decided_at_epoch = now_epoch
            prop.decision_note = "Price already breached opposite $20 boundary."
            self.state.pending_proposal = None
            return False, "Proposal invalidated: price breached opposite $20 boundary."
        if prop.direction == Direction.SELL and mark_price >= prop.sl_price:
            prop.status = "INVALIDATED"
            prop.decided_at_epoch = now_epoch
            prop.decision_note = "Price already breached opposite $20 boundary."
            self.state.pending_proposal = None
            return False, "Proposal invalidated: price breached opposite $20 boundary."

        prop.status = "APPROVED"
        prop.decided_at_epoch = now_epoch
        prop.decision_note = "Revalidated and approved by operator."

        can_arm = self._can_submit_stop_market_now(prop.direction, prop.trigger_price, mark_price)
        order = PendingOrder(
            order_id=f"ord_{uuid.uuid4().hex[:10]}",
            signal_id=prop.signal_id,
            direction=prop.direction,
            trigger_price=prop.trigger_price,
            tp_price=prop.tp_price,
            sl_price=prop.sl_price,
            quantity=prop.quantity,
            phase=prop.phase,
            lot_step=prop.lot_step,
            created_at_epoch=now_epoch,
            source_candle_time=prop.candle_time,
            last_trailed_candle_time=prop.candle_time,
            status="PENDING_ENTRY" if can_arm else "PENDING_ORDER_SUBMIT",
            supervision_mode=SupervisionMode.MANUAL_APPROVAL,
        )
        self.state.pending_order = order
        self.state.pending_proposal = None
        self._record_event(
            f"proposal_approve:{prop.proposal_id}",
            "PROPOSAL_APPROVED",
            now_epoch,
            f"Approved {prop.direction.value} trigger {prop.trigger_price} ({order.status}).",
            {"proposal_id": prop.proposal_id, "order_id": order.order_id, "status": order.status},
        )
        self._refresh_status()
        return True, f"Proposal approved; order status is {order.status}."

    def reject_proposal(self, proposal_id: str, now_epoch: int, note: str = "Rejected by operator") -> tuple[bool, str]:
        """Reject proposal without altering lot progression or observation counters."""
        prop = self.state.pending_proposal
        if prop is None or prop.proposal_id != proposal_id or prop.status != "AWAITING_APPROVAL":
            return False, "No matching active proposal awaiting approval."
        prop.status = "REJECTED"
        prop.decided_at_epoch = now_epoch
        prop.decision_note = note
        self.state.cancelled_records.append(
            CancelledRecord(
                cancel_id=f"can_{uuid.uuid4().hex[:10]}",
                order_id=prop.proposal_id,
                direction=prop.direction,
                trigger_price=prop.trigger_price,
                reason=CancelReason.OPERATOR_REJECTED,
                phase=prop.phase,
                lot_step=prop.lot_step,
                candle_time=prop.candle_time,
                timestamp_epoch=now_epoch,
                ema_200_high=prop.ema_200_high,
                ema_200_low=prop.ema_200_low,
            )
        )
        self.state.pending_proposal = None
        self._record_event(
            f"proposal_reject:{prop.proposal_id}",
            "PROPOSAL_REJECTED",
            now_epoch,
            f"Operator rejected {prop.direction.value} proposal at {prop.trigger_price}. Counters unchanged.",
            {"proposal_id": prop.proposal_id, "note": note},
        )
        self._refresh_status()
        return True, "Proposal rejected. Lot progression and observation counters remain unchanged."

    # ── Closed 5m Candle Processing ──────────────────────────────────

    def on_closed_candle(
        self,
        pair: MatchedCandlePair,
        ema: EmaSnapshot,
        current_mark_price: Optional[Decimal],
        mark_price_epoch: int,
        now_epoch: int,
    ) -> list[str]:
        """Evaluate a closed, timestamp-matched 5m mark/traded candle pair exactly once."""
        assert_paper_trading_invariants()
        actions: list[str] = []

        if self.state.recovery_review_required:
            return ["RECOVERY_REVIEW_REQUIRED"]

        # Exact UTC 300s timestamp alignment check
        if pair.mark.time != pair.traded.time or pair.time != pair.mark.time or pair.time % 300 != 0:
            self._record_event(
                f"mismatch:{pair.time}:{uuid.uuid4().hex[:6]}",
                "CANDLE_TIMESTAMP_MISMATCH",
                now_epoch,
                f"Rejected unmatched candle pair mark={pair.mark.time} traded={pair.traded.time}.",
            )
            return ["CANDLE_TIMESTAMP_MISMATCH"]

        # Process each candle only once
        candle_event_id = f"candle:{pair.time}"
        if candle_event_id in self.state.processed_event_ids:
            return ["DUPLICATE_CANDLE_SKIPPED"]

        # Exclude weekend and daily rollover-break candles strictly
        if not is_valid_session_candle(pair.time):
            self._record_event(
                candle_event_id,
                "EXCLUDED_SESSION_CANDLE",
                now_epoch,
                f"Excluded non-session candle {pair.time} from signal/retest logic.",
            )
            return ["EXCLUDED_SESSION_CANDLE"]

        self.state.processed_event_ids.add(candle_event_id)
        self.state.last_processed_candle_time = max(self.state.last_processed_candle_time, pair.time)

        # EMA cross guard
        if ema.is_crossed:
            if not self.state.ema_cross_paused:
                self.state.ema_cross_paused = True
                self._record_event(
                    f"ema_cross_on:{pair.time}",
                    "PAUSED_EMA_CROSS",
                    now_epoch,
                    f"EMA cross guard active: EMA_200_Low ({ema.ema_200_low}) >= EMA_200_High ({ema.ema_200_high}).",
                )
            actions.append("PAUSED_EMA_CROSS")
            self._refresh_status()
            return actions
        elif self.state.ema_cross_paused:
            self.state.ema_cross_paused = False
            self._record_event(
                f"ema_cross_off:{pair.time}",
                "EMA_BAND_RESTORED",
                now_epoch,
                "Valid EMA band restored; cross guard lifted.",
            )
            actions.append("EMA_BAND_RESTORED")

        # 1. Case A: Pending Order EMA-Touch Cancellation (closed candle check)
        if self.state.pending_order is not None:
            order = self.state.pending_order
            ema_touched = (
                (order.direction == Direction.BUY and pair.mark.low <= ema.ema_200_high)
                or (order.direction == Direction.SELL and pair.mark.high >= ema.ema_200_low)
            )
            if ema_touched:
                self.state.cancelled_records.append(
                    CancelledRecord(
                        cancel_id=f"can_{uuid.uuid4().hex[:10]}",
                        order_id=order.order_id,
                        direction=order.direction,
                        trigger_price=order.trigger_price,
                        reason=CancelReason.EMA_TOUCH,
                        phase=order.phase,
                        lot_step=order.lot_step,
                        candle_time=pair.time,
                        timestamp_epoch=now_epoch,
                        mark_price=current_mark_price,
                        ema_200_high=ema.ema_200_high,
                        ema_200_low=ema.ema_200_low,
                    )
                )
                self.state.pending_order = None
                # Effect: do NOT reset observation counters, lot step, or activate retest lock!
                self._record_event(
                    f"cancel_ema:{order.order_id}:{pair.time}",
                    "PENDING_CANCELLED_EMA_TOUCH",
                    now_epoch,
                    f"Cancelled {order.direction.value} pending order {order.trigger_price} on EMA touch. Counters unchanged.",
                )
                self._refresh_status()
                return ["PENDING_CANCELLED_EMA_TOUCH"]

        # 2. Unlock EMA retest lock on closed valid session candle touching [min, max]
        if self.state.awaiting_ema_band_touch and candle_touches_ema_band(pair.mark, ema):
            self.state.awaiting_ema_band_touch = False
            self._record_event(
                f"retest_unlock:{pair.time}",
                "EMA_RETEST_UNLOCKED",
                now_epoch,
                f"EMA retest lock unlocked at candle {pair.time}.",
            )
            actions.append("EMA_RETEST_UNLOCKED")

        # 3. Signal detection (only when no active position / shadow watch)
        if self.state.open_position is not None:
            self._refresh_status()
            return actions or ["POSITION_ACTIVE"]
        if self.state.shadow_watch is not None and self.state.shadow_watch.status == "WATCHING":
            self._refresh_status()
            return actions or ["SHADOW_WATCH_ACTIVE"]

        sig_dir = detect_signal_direction(pair.mark, ema)
        if sig_dir is None:
            self._refresh_status()
            return actions or ["NO_SIGNAL"]

        # 4. Dynamic one-way trailing for existing pending order
        if self.state.pending_order is not None:
            order = self.state.pending_order
            if order.direction == sig_dir:
                new_trigger, new_tp, new_sl = compute_entry_levels(sig_dir, pair.traded, self.tick_size)
                should_trail = (
                    (sig_dir == Direction.BUY and new_trigger < order.trigger_price)
                    or (sig_dir == Direction.SELL and new_trigger > order.trigger_price)
                )
                if should_trail:
                    old_trigger = order.trigger_price
                    order.trigger_price = new_trigger
                    order.tp_price = new_tp
                    order.sl_price = new_sl
                    order.last_trailed_candle_time = pair.time
                    order.trail_count += 1
                    can_arm = (
                        current_mark_price is not None
                        and not self._is_price_stale(mark_price_epoch, now_epoch)
                        and self._can_submit_stop_market_now(sig_dir, new_trigger, current_mark_price)
                    )
                    order.status = "PENDING_ENTRY" if can_arm else "PENDING_ORDER_SUBMIT"
                    self._record_event(
                        f"trail:{order.order_id}:{pair.time}",
                        "PENDING_ORDER_TRAILED",
                        now_epoch,
                        f"Trailed {sig_dir.value} trigger from {old_trigger} to {new_trigger}.",
                        {"old_trigger": str(old_trigger), "new_trigger": str(new_trigger)},
                    )
                    actions.append("PENDING_ORDER_TRAILED")
            self._refresh_status()
            return actions or ["SIGNAL_IGNORED_PENDING_EXISTS"]

        # 5. New entry creation checks
        if self.state.awaiting_ema_band_touch:
            self._refresh_status()
            return actions + ["BLOCKED_RETEST_LOCK"]
        if self.state.entries_paused:
            self._refresh_status()
            return actions + ["BLOCKED_PAUSED"]

        trigger, tp, sl = compute_entry_levels(sig_dir, pair.traded, self.tick_size)
        traded_ref = pair.traded.high if sig_dir == Direction.BUY else pair.traded.low
        signal_id = f"sig_{pair.time}_{sig_dir.value}"

        self._record_event(
            signal_id,
            "SIGNAL_DETECTED",
            now_epoch,
            f"Detected {sig_dir.value} signal at candle {pair.time}, trigger={trigger}.",
            {
                "direction": sig_dir.value,
                "trigger": str(trigger),
                "tp": str(tp),
                "sl": str(sl),
                "ema_200_high": str(ema.ema_200_high),
                "ema_200_low": str(ema.ema_200_low),
                "traded_ref": str(traded_ref),
                "mode": self.state.supervision_mode.value,
            },
        )

        if self.state.supervision_mode == SupervisionMode.MONITORING_ONLY:
            actions.append("SIGNAL_RECORDED_MONITORING_ONLY")
            self._refresh_status()
            return actions

        if self.state.supervision_mode == SupervisionMode.MANUAL_APPROVAL:
            self.state.pending_proposal = TradeProposal(
                proposal_id=f"prop_{pair.time}_{sig_dir.value}",
                signal_id=signal_id,
                direction=sig_dir,
                trigger_price=trigger,
                tp_price=tp,
                sl_price=sl,
                quantity=self.state.current_quantity,
                phase=self.state.cycle_phase,
                lot_step=self.state.lot_step,
                candle_time=pair.time,
                ema_200_high=ema.ema_200_high,
                ema_200_low=ema.ema_200_low,
                traded_ref_price=traded_ref,
                created_at_epoch=now_epoch,
            )
            actions.append("PROPOSAL_CREATED")
            self._refresh_status()
            return actions

        # AUTOMATIC mode — safe auto-retry submission check
        price_fresh = current_mark_price is not None and not self._is_price_stale(mark_price_epoch, now_epoch)
        can_arm = price_fresh and self._can_submit_stop_market_now(sig_dir, trigger, current_mark_price)
        order = PendingOrder(
            order_id=f"ord_{uuid.uuid4().hex[:10]}",
            signal_id=signal_id,
            direction=sig_dir,
            trigger_price=trigger,
            tp_price=tp,
            sl_price=sl,
            quantity=self.state.current_quantity,
            phase=self.state.cycle_phase,
            lot_step=self.state.lot_step,
            created_at_epoch=now_epoch,
            source_candle_time=pair.time,
            last_trailed_candle_time=pair.time,
            status="PENDING_ENTRY" if can_arm else "PENDING_ORDER_SUBMIT",
            supervision_mode=SupervisionMode.AUTOMATIC,
        )
        self.state.pending_order = order
        actions.append("PENDING_ENTRY_CREATED" if can_arm else "PENDING_ORDER_SUBMIT")
        self._refresh_status()
        return actions

    # ── 15-Second Live Mark Price Evaluation ─────────────────────────

    def on_mark_price(
        self,
        mark_price: Optional[Decimal],
        mark_price_epoch: int,
        now_epoch: int,
    ) -> list[str]:
        """Evaluate pending triggers, auto-retry, opposite $20 cancel, TP/SL, and shadow watch."""
        assert_paper_trading_invariants()
        actions: list[str] = []

        if self.state.recovery_review_required:
            return ["RECOVERY_REVIEW_REQUIRED"]

        # Stale-price / missing-price guard (>120 seconds)
        if mark_price is None or self._is_price_stale(mark_price_epoch, now_epoch):
            self.state.stale_price_warning = True
            self._refresh_status()
            return ["STALE_PRICE_SKIPPED"]

        self.state.stale_price_warning = False
        self.state.last_mark_price = mark_price
        self.state.last_mark_price_epoch = mark_price_epoch

        session = classify_session(utc_from_epoch(now_epoch))

        # Weekend closure blocks live ticks except Saturday close handler (invoked explicitly)
        if session.status == SessionStatus.WEEKEND_CLOSED:
            self._refresh_status()
            return ["WEEKEND_CLOSED"]

        # 1. Resolve pending weekend shadow watch on Monday opening / live open ticks
        if self.state.shadow_watch is not None and self.state.shadow_watch.status == "WATCHING":
            sw = self.state.shadow_watch
            hit_sl = (
                (sw.direction == Direction.BUY and mark_price <= sw.sl_price)
                or (sw.direction == Direction.SELL and mark_price >= sw.sl_price)
            )
            hit_tp = (
                (sw.direction == Direction.BUY and mark_price >= sw.tp_price)
                or (sw.direction == Direction.SELL and mark_price <= sw.tp_price)
            )
            if hit_sl:
                sw.status = "RESOLVED_LOSS"
                sw.resolved_at_epoch = now_epoch
                sw.resolved_price = mark_price
                sw.resolution_reason = "SL"
                self._apply_loss_outcome(is_observation=(sw.phase == CyclePhase.OBSERVATION))
                self._record_event(
                    f"shadow_sl:{sw.shadow_id}",
                    "SHADOW_RESOLVED_LOSS",
                    now_epoch,
                    f"Weekend shadow {sw.direction.value} hit SL {sw.sl_price} at mark {mark_price}.",
                )
                self._refresh_status()
                return ["SHADOW_RESOLVED_LOSS"]
            if hit_tp:
                sw.status = "RESOLVED_WIN"
                sw.resolved_at_epoch = now_epoch
                sw.resolved_price = mark_price
                sw.resolution_reason = "TP"
                self._apply_win_outcome(is_observation=(sw.phase == CyclePhase.OBSERVATION))
                self._record_event(
                    f"shadow_tp:{sw.shadow_id}",
                    "SHADOW_RESOLVED_WIN",
                    now_epoch,
                    f"Weekend shadow {sw.direction.value} hit TP {sw.tp_price} at mark {mark_price}.",
                )
                self._refresh_status()
                return ["SHADOW_RESOLVED_WIN"]
            self._refresh_status()
            return ["SHADOW_STILL_WATCHING"]

        # 2. Check TP / SL for open position
        if self.state.open_position is not None:
            pos = self.state.open_position
            hit_sl = (
                (pos.direction == Direction.BUY and mark_price <= pos.sl_price)
                or (pos.direction == Direction.SELL and mark_price >= pos.sl_price)
            )
            hit_tp = (
                (pos.direction == Direction.BUY and mark_price >= pos.tp_price)
                or (pos.direction == Direction.SELL and mark_price <= pos.tp_price)
            )
            if hit_sl:
                self._close_open_position(mark_price, now_epoch, ExitReason.SL.value)
                return ["POSITION_CLOSED_SL"]
            if hit_tp:
                self._close_open_position(mark_price, now_epoch, ExitReason.TP.value)
                return ["POSITION_CLOSED_TP"]
            self._refresh_status()
            return ["POSITION_OPEN_HOLD"]

        # 3. Pending order management (auto-retry, opposite $20 cancel, stop-market fill)
        if self.state.pending_order is not None:
            order = self.state.pending_order

            # Case B: Opposite $20 boundary cancellation
            opposite_hit = (
                (order.direction == Direction.BUY and mark_price <= order.sl_price)
                or (order.direction == Direction.SELL and mark_price >= order.sl_price)
            )
            if opposite_hit:
                self.state.cancelled_records.append(
                    CancelledRecord(
                        cancel_id=f"can_{uuid.uuid4().hex[:10]}",
                        order_id=order.order_id,
                        direction=order.direction,
                        trigger_price=order.trigger_price,
                        reason=CancelReason.OPPOSITE_20_BOUNDARY,
                        phase=order.phase,
                        lot_step=order.lot_step,
                        candle_time=order.source_candle_time,
                        timestamp_epoch=now_epoch,
                        mark_price=mark_price,
                    )
                )
                self.state.pending_order = None
                # Full cycle reset per Section 10 Case B!
                self._reset_to_observation_zero()
                self.state.awaiting_ema_band_touch = True
                self._record_event(
                    f"cancel_opp20:{order.order_id}",
                    "PENDING_CANCELLED_OPPOSITE_20",
                    now_epoch,
                    f"Opposite $20 boundary hit at {mark_price} for {order.direction.value} trigger {order.trigger_price}. Full cycle reset + retest lock.",
                )
                self._refresh_status()
                return ["PENDING_CANCELLED_OPPOSITE_20"]

            # Safe auto-retry if still in PENDING_ORDER_SUBMIT
            if order.status == "PENDING_ORDER_SUBMIT":
                order.retry_count += 1
                if self._can_submit_stop_market_now(order.direction, order.trigger_price, mark_price):
                    order.status = "PENDING_ENTRY"
                    self._record_event(
                        f"order_armed:{order.order_id}:{now_epoch}",
                        "PENDING_ORDER_ARMED",
                        now_epoch,
                        f"Retry #{order.retry_count} succeeded: {order.direction.value} order armed at trigger {order.trigger_price} (mark={mark_price}).",
                    )
                    actions.append("PENDING_ORDER_ARMED")
                else:
                    self._refresh_status()
                    return ["PENDING_ORDER_SUBMIT_RETRY"]
                self._refresh_status()
                return actions

            # Armed stop-market trigger detection
            triggered = (
                (order.direction == Direction.BUY and mark_price >= order.trigger_price)
                or (order.direction == Direction.SELL and mark_price <= order.trigger_price)
            )
            if triggered:
                pos = OpenPosition(
                    position_id=f"pos_{uuid.uuid4().hex[:10]}",
                    order_id=order.order_id,
                    signal_id=order.signal_id,
                    direction=order.direction,
                    trigger_price=order.trigger_price,
                    entry_price=mark_price,  # Real live mark price — never fabricated!
                    tp_price=order.tp_price,
                    sl_price=order.sl_price,
                    quantity=order.quantity,
                    contract_value=self.contract_value,
                    phase=order.phase,
                    lot_step=order.lot_step,
                    opened_at_epoch=now_epoch,
                    supervision_mode=order.supervision_mode,
                )
                self.state.open_position = pos
                self.state.pending_order = None
                self._record_event(
                    f"fill:{order.order_id}",
                    "POSITION_OPENED",
                    now_epoch,
                    f"Simulated {pos.direction.value} fill at mark {mark_price} (trigger={pos.trigger_price}, qty={pos.quantity}).",
                    {"position_id": pos.position_id, "entry_price": str(mark_price), "trigger_price": str(pos.trigger_price)},
                )
                self._refresh_status()
                return ["POSITION_OPENED"]

        self._refresh_status()
        return actions or ["MARK_EVALUATED_NO_EVENT"]

    def _close_open_position(self, exit_price: Decimal, now_epoch: int, exit_reason: str) -> CompletedTrade:
        pos = self.state.open_position
        assert pos is not None
        gross, entry_fee, exit_fee, total_fees, net = calculate_trade_pnl(
            pos.direction,
            pos.entry_price,
            exit_price,
            pos.quantity,
            pos.contract_value,
            self.taker_fee_rate,
        )
        trade = CompletedTrade(
            trade_id=f"trd_{uuid.uuid4().hex[:10]}",
            position_id=pos.position_id,
            direction=pos.direction,
            trigger_price=pos.trigger_price,
            entry_price=pos.entry_price,
            exit_price=exit_price,
            tp_price=pos.tp_price,
            sl_price=pos.sl_price,
            quantity=pos.quantity,
            contract_value=pos.contract_value,
            gross_pnl=gross,
            entry_fee=entry_fee,
            exit_fee=exit_fee,
            total_fees=total_fees,
            funding_fee=FUNDING_FEE_USD,
            net_pnl=net,
            exit_reason=exit_reason,
            phase=pos.phase,
            lot_step=pos.lot_step,
            supervision_mode=pos.supervision_mode,
            opened_at_epoch=pos.opened_at_epoch,
            closed_at_epoch=now_epoch,
        )
        self.state.completed_trades.append(trade)
        self.state.open_position = None

        is_obs = pos.phase == CyclePhase.OBSERVATION
        if is_obs:
            self.state.observation_realized_pnl = quantize_money(self.state.observation_realized_pnl + net)
        else:
            self.state.real_eligible_realized_pnl = quantize_money(self.state.real_eligible_realized_pnl + net)

        if exit_reason != ExitReason.SATURDAY_FORCE_CLOSE_SHADOW.value:
            if net > Decimal("0"):
                self._apply_win_outcome(is_observation=is_obs)
            else:
                self._apply_loss_outcome(is_observation=is_obs)

        self._record_event(
            f"close:{pos.position_id}",
            "POSITION_CLOSED",
            now_epoch,
            f"Closed {pos.direction.value} at {exit_price} ({exit_reason}), net P&L=${net}.",
            {"trade_id": trade.trade_id, "exit_reason": exit_reason, "net_pnl": str(net), "phase": pos.phase.value},
        )
        self._refresh_status()
        return trade

    # ── Saturday Market Close Handler ────────────────────────────────

    def on_saturday_close(self, close_epoch: int, latest_valid_mark_price: Optional[Decimal]) -> list[str]:
        """Handle Saturday market close: Case C pending cancel + open position force-close / shadow watch."""
        assert_paper_trading_invariants()
        event_key = f"sat_close:{close_epoch}"
        if event_key in self.state.processed_event_ids:
            return ["SATURDAY_CLOSE_ALREADY_PROCESSED"]
        self.state.processed_event_ids.add(event_key)

        actions: list[str] = []

        # Case C: Cancel unfilled pending orders — keep counters and lot progression unchanged
        if self.state.pending_order is not None:
            order = self.state.pending_order
            self.state.cancelled_records.append(
                CancelledRecord(
                    cancel_id=f"can_{uuid.uuid4().hex[:10]}",
                    order_id=order.order_id,
                    direction=order.direction,
                    trigger_price=order.trigger_price,
                    reason=CancelReason.WEEKEND_CLOSE_PENDING_CANCEL,
                    phase=order.phase,
                    lot_step=order.lot_step,
                    candle_time=order.source_candle_time,
                    timestamp_epoch=close_epoch,
                    mark_price=latest_valid_mark_price,
                )
            )
            self.state.pending_order = None
            actions.append("WEEKEND_CLOSE_PENDING_CANCEL")

        # Invalidate unapproved proposals at weekend close without changing counters
        if self.state.pending_proposal is not None:
            self.state.pending_proposal.status = "INVALIDATED"
            self.state.pending_proposal.decided_at_epoch = close_epoch
            self.state.pending_proposal.decision_note = "WEEKEND_CLOSE_EXPIRED"
            self.state.pending_proposal = None
            actions.append("PROPOSAL_EXPIRED_WEEKEND")

        # Open position force-close
        if self.state.open_position is not None:
            if latest_valid_mark_price is None:
                self.state.recovery_review_required = True
                self._record_event(
                    f"sat_err:{close_epoch}",
                    "SATURDAY_CLOSE_MISSING_MARK",
                    close_epoch,
                    "Missing valid Mark Price at Saturday close. Trading paused for operator review.",
                )
                self._refresh_status()
                return ["SATURDAY_CLOSE_MISSING_MARK"]

            pos = self.state.open_position
            _g, _ef, _xf, _tf, est_net = calculate_trade_pnl(
                pos.direction,
                pos.entry_price,
                latest_valid_mark_price,
                pos.quantity,
                pos.contract_value,
                self.taker_fee_rate,
            )
            if est_net > Decimal("0"):
                trade = self._close_open_position(
                    latest_valid_mark_price, close_epoch, ExitReason.SATURDAY_FORCE_CLOSE_PROFIT.value
                )
                trade.shadow_outcome = "NOT_REQUIRED_PROFIT"
                actions.append("SATURDAY_FORCE_CLOSE_PROFIT")
            else:
                trade = self._close_open_position(
                    latest_valid_mark_price, close_epoch, ExitReason.SATURDAY_FORCE_CLOSE_SHADOW.value
                )
                trade.shadow_outcome = "WATCHING"
                self.state.shadow_watch = ShadowWatchPlan(
                    shadow_id=f"shd_{uuid.uuid4().hex[:10]}",
                    source_position_id=pos.position_id,
                    direction=pos.direction,
                    original_trigger_price=pos.trigger_price,
                    original_entry_price=pos.entry_price,
                    tp_price=pos.tp_price,
                    sl_price=pos.sl_price,
                    quantity=pos.quantity,
                    contract_value=pos.contract_value,
                    phase=pos.phase,
                    lot_step=pos.lot_step,
                    saturday_close_epoch=close_epoch,
                    saturday_close_price=latest_valid_mark_price,
                    actual_close_net_pnl=trade.net_pnl,
                )
                actions.append("WEEKEND_SHADOW_WATCH_ENTERED")

        self._record_event(
            f"sat_summary:{close_epoch}",
            "SATURDAY_CLOSE_PROCESSED",
            close_epoch,
            f"Saturday close processed with actions: {', '.join(actions) or 'NONE'}.",
        )
        self._refresh_status()
        return actions or ["SATURDAY_CLOSE_NO_ACTION"]
