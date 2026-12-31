"""Crash recovery and conservative replay engine for GoldBot.

Guarantees:
- Never executes stale downtime signals.
- Never processes the same candle or event twice.
- Resolves ambiguous event ordering using OPEN -> SL -> TP.
- Detects and processes missed Saturday closures.
- Pauses trading (PAUSED_RECOVERY_REVIEW) if recovery cannot be resolved reliably.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from .dst_schedule import find_crossed_saturday_closes, is_valid_session_candle
from .models_domain import Candle, Direction, ExitReason
from .strategy_rules import GoldBotStrategyMachine


@dataclass(frozen=True)
class RecoveryReport:
    ok: bool
    paused_for_review: bool
    missed_candles_inspected: int
    saturday_closes_processed: int
    actions: list[str]
    message: str


def replay_downtime_conservatively(
    machine: GoldBotStrategyMachine,
    missed_mark_candles: list[Candle],
    last_seen_epoch: int,
    now_epoch: int,
    last_known_mark_price: Optional[Decimal] = None,
) -> RecoveryReport:
    """Conservatively replay missed downtime events using OPEN -> SL -> TP ordering."""
    actions: list[str] = []
    sat_processed = 0
    ordered = sorted(missed_mark_candles, key=lambda c: c.time)

    # 1. Check missed Saturday closures between last_seen_epoch and now_epoch
    crossed_sats = find_crossed_saturday_closes(last_seen_epoch, now_epoch) if last_seen_epoch > 0 else []
    for sat_epoch in crossed_sats:
        prior = [c for c in ordered if c.time < sat_epoch]
        ref_price = prior[-1].close if prior else last_known_mark_price
        if machine.state.open_position is not None and ref_price is None:
            machine.state.recovery_review_required = True
            machine.on_saturday_close(sat_epoch, None)
            return RecoveryReport(
                ok=False,
                paused_for_review=True,
                missed_candles_inspected=len(ordered),
                saturday_closes_processed=sat_processed,
                actions=actions + ["RECOVERY_MISSING_SAT_CLOSE_PRICE"],
                message="Open position spanned Saturday close with no valid Mark Price. Operator review required.",
            )
        sat_actions = machine.on_saturday_close(sat_epoch, ref_price)
        actions.extend(sat_actions)
        sat_processed += 1

    # 2. Replay missed valid candles ONLY for open positions, pending orders, or shadow watches.
    #    NEVER execute stale downtime signals!
    for candle in ordered:
        if candle.time <= machine.state.last_processed_candle_time:
            continue
        if not is_valid_session_candle(candle.time):
            continue

        # Order: OPEN -> SL -> TP (conservative pessimistic resolution when ambiguous)
        if machine.state.shadow_watch is not None and machine.state.shadow_watch.status == "WATCHING":
            sw = machine.state.shadow_watch
            if sw.direction == Direction.BUY:
                if candle.low <= sw.sl_price:
                    actions.extend(machine.on_mark_price(sw.sl_price, candle.time, candle.time))
                elif candle.high >= sw.tp_price:
                    actions.extend(machine.on_mark_price(sw.tp_price, candle.time, candle.time))
            else:
                if candle.high >= sw.sl_price:
                    actions.extend(machine.on_mark_price(sw.sl_price, candle.time, candle.time))
                elif candle.low <= sw.tp_price:
                    actions.extend(machine.on_mark_price(sw.tp_price, candle.time, candle.time))

        elif machine.state.open_position is not None:
            pos = machine.state.open_position
            if pos.direction == Direction.BUY:
                if candle.low <= pos.sl_price:
                    machine._close_open_position(candle.low, candle.time, ExitReason.SL.value)
                    actions.append(f"REPLAY_SL:{candle.time}")
                elif candle.high >= pos.tp_price:
                    machine._close_open_position(candle.high, candle.time, ExitReason.TP.value)
                    actions.append(f"REPLAY_TP:{candle.time}")
            else:
                if candle.high >= pos.sl_price:
                    machine._close_open_position(candle.high, candle.time, ExitReason.SL.value)
                    actions.append(f"REPLAY_SL:{candle.time}")
                elif candle.low <= pos.tp_price:
                    machine._close_open_position(candle.low, candle.time, ExitReason.TP.value)
                    actions.append(f"REPLAY_TP:{candle.time}")

        elif machine.state.pending_order is not None:
            ord_obj = machine.state.pending_order
            # Check opposite $20 cancellation first (conservative), then trigger fill
            if ord_obj.direction == Direction.BUY:
                if candle.low <= ord_obj.sl_price:
                    actions.extend(machine.on_mark_price(ord_obj.sl_price, candle.time, candle.time))
                elif ord_obj.status == "PENDING_ENTRY" and candle.high >= ord_obj.trigger_price:
                    # Triggered during downtime — flag for operator review since tick order inside bar is unknown
                    machine.state.recovery_review_required = True
                    actions.append(f"RECOVERY_AMBIGUOUS_PENDING_TRIGGER:{candle.time}")
                    return RecoveryReport(
                        ok=False,
                        paused_for_review=True,
                        missed_candles_inspected=len(ordered),
                        saturday_closes_processed=sat_processed,
                        actions=actions,
                        message=f"Pending {ord_obj.direction.value} order may have triggered during downtime at {candle.time}. Paused for operator review.",
                    )
            else:
                if candle.high >= ord_obj.sl_price:
                    actions.extend(machine.on_mark_price(ord_obj.sl_price, candle.time, candle.time))
                elif ord_obj.status == "PENDING_ENTRY" and candle.low <= ord_obj.trigger_price:
                    machine.state.recovery_review_required = True
                    actions.append(f"RECOVERY_AMBIGUOUS_PENDING_TRIGGER:{candle.time}")
                    return RecoveryReport(
                        ok=False,
                        paused_for_review=True,
                        missed_candles_inspected=len(ordered),
                        saturday_closes_processed=sat_processed,
                        actions=actions,
                        message=f"Pending {ord_obj.direction.value} order may have triggered during downtime at {candle.time}. Paused for operator review.",
                    )

        machine.state.last_processed_candle_time = max(machine.state.last_processed_candle_time, candle.time)

    return RecoveryReport(
        ok=True,
        paused_for_review=machine.state.recovery_review_required,
        missed_candles_inspected=len(ordered),
        saturday_closes_processed=sat_processed,
        actions=actions,
        message="Conservative crash recovery completed without stale signal execution.",
    )
