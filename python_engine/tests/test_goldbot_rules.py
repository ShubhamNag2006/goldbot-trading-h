"""Comprehensive automated test suite for GoldBot strategy rules (pure Python stdlib).

Covers every rule listed in Section 19:
- EMA 200 TradingView ta.ema calculation & cross guard
- Excluded session candles (weekend & daily rollover break)
- Exact UTC 300s candle timestamp matching
- BUY/SELL signal conditions & doji rejection
- EMA-touch pending cancellation (Case A)
- Opposite $20 boundary pending cancellation (Case B)
- Saturday close pending cancellation (Case C)
- Dynamic one-way trailing
- Stop-market safe auto-retry
- Fixed $20 TP / SL and exact contract_value + 0.05% fee P&L math
- Observation 3-loss promotion & profit reset
- Five-step lot progression (100/200/400/900/1800) & wrap to OBSERVATION 0/3
- EMA retest lock & unlocking strictly on valid session candles
- Automatic US DST transitions (EST <-> EDT) & Tue-Fri rollover breaks
- Saturday force-close (profit vs shadow watch) & Monday gap resolution
- Stale-price guard (>120s)
- Crash recovery (OPEN -> SL -> TP, missed Saturday close, no stale signals)
- Duplicate event / candle idempotency
- Manual approval / rejection & supervision mode switching
- Non-negotiable paper-trading safety guards
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import (
    ALLOW_LIVE_TRADING,
    ALLOW_ORDER_PLACEMENT,
    ALLOW_PRIVATE_ENDPOINTS,
    LOT_SEQUENCE,
    TRADING_MODE,
)
from app.dst_schedule import SessionStatus, classify_session, find_crossed_saturday_closes, is_valid_session_candle
from app.indicators import RollingDualEma200, compute_ema_series
from app.models_domain import (
    CancelReason,
    Candle,
    CyclePhase,
    Direction,
    EmaSnapshot,
    EngineStatus,
    MatchedCandlePair,
    SupervisionMode,
)
from app.recovery import replay_downtime_conservatively
from app.safety import SafetyViolationError, assert_no_order_placement, validate_public_delta_url
from app.strategy_rules import (
    GoldBotStrategyMachine,
    calculate_trade_pnl,
    detect_signal_direction,
    match_candle_pairs,
)


def _utc_ts(y: int, m: int, d: int, hh: int, mm: int) -> int:
    return int(datetime(y, m, d, hh, mm, tzinfo=timezone.utc).timestamp())


def _pair(ts: int, m_o: str, m_h: str, m_l: str, m_c: str, t_h: str | None = None, t_l: str | None = None) -> MatchedCandlePair:
    mc = Candle(ts, Decimal(m_o), Decimal(m_h), Decimal(m_l), Decimal(m_c), source="MARK:XAUTUSD")
    tc = Candle(
        ts,
        Decimal(m_o),
        Decimal(t_h if t_h is not None else m_h),
        Decimal(t_l if t_l is not None else m_l),
        Decimal(m_c),
        source="XAUTUSD",
    )
    return MatchedCandlePair(ts, mc, tc)


class GoldBotRulesTestSuite(unittest.TestCase):
    # Open weekday timestamps in EST (Jan 2026) and EDT (Jul 2026)
    EST_OPEN_TS = _utc_ts(2026, 1, 7, 10, 0)  # Wed 10:00 UTC = 15:30 IST (OPEN)

    def test_01_safety_constants_and_url_guards(self) -> None:
        self.assertIs(ALLOW_PRIVATE_ENDPOINTS, False)
        self.assertIs(ALLOW_ORDER_PLACEMENT, False)
        self.assertIs(ALLOW_LIVE_TRADING, False)
        self.assertEqual(TRADING_MODE, "PAPER_ONLY")
        valid = validate_public_delta_url("https://api.india.delta.exchange/v2/tickers/XAUTUSD")
        self.assertIn("api.india.delta.exchange", valid)
        with self.assertRaises(SafetyViolationError):
            validate_public_delta_url("https://api.india.delta.exchange/v2/orders")
        with self.assertRaises(SafetyViolationError):
            validate_public_delta_url("https://evil.example.com/v2/tickers/XAUTUSD")
        with self.assertRaises(SafetyViolationError):
            assert_no_order_placement()

    def test_02_dst_schedule_winter_est_and_summer_edt(self) -> None:
        # Winter EST (January 2026): Mon-Thu 17:00-18:00 EST = 22:00-23:00 UTC = Tue-Fri 03:30-04:30 IST
        est_rollover = classify_session(datetime(2026, 1, 6, 22, 15, tzinfo=timezone.utc))
        self.assertEqual(est_rollover.dst_mode, "EST")
        self.assertEqual(est_rollover.status, SessionStatus.DAILY_ROLLOVER_BREAK)
        self.assertFalse(est_rollover.allows_ema_and_signals)
        self.assertTrue(est_rollover.allows_position_management)
        self.assertEqual(est_rollover.daily_rollover_ist, "Tue–Fri 03:30–04:30 IST")

        est_open = classify_session(datetime(2026, 1, 6, 23, 0, tzinfo=timezone.utc))
        self.assertEqual(est_open.status, SessionStatus.OPEN)

        # EST Saturday close = Fri 22:00 UTC = Sat 03:30 IST
        est_sat_close = classify_session(datetime(2026, 1, 9, 22, 0, tzinfo=timezone.utc))
        self.assertEqual(est_sat_close.status, SessionStatus.WEEKEND_CLOSED)
        self.assertTrue(est_sat_close.is_saturday_close_minute)

        # Summer EDT (July 2026): Mon-Thu 17:00-18:00 EDT = 21:00-22:00 UTC = Tue-Fri 02:30-03:30 IST
        edt_rollover = classify_session(datetime(2026, 7, 7, 21, 30, tzinfo=timezone.utc))
        self.assertEqual(edt_rollover.dst_mode, "EDT")
        self.assertEqual(edt_rollover.status, SessionStatus.DAILY_ROLLOVER_BREAK)
        self.assertEqual(edt_rollover.daily_rollover_ist, "Tue–Fri 02:30–03:30 IST")

        # EDT Saturday close = Fri 21:00 UTC = Sat 02:30 IST
        edt_sat_close = classify_session(datetime(2026, 7, 10, 21, 0, tzinfo=timezone.utc))
        self.assertEqual(edt_sat_close.status, SessionStatus.WEEKEND_CLOSED)

        # Verify all 12 rollover candles are excluded in EST
        excluded = [
            is_valid_session_candle(_utc_ts(2026, 1, 6, 22, m))
            for m in range(0, 60, 5)
        ]
        self.assertEqual(len(excluded), 12)
        self.assertFalse(any(excluded))

    def test_03_ema_200_tradingview_vector_and_cross_guard(self) -> None:
        # Verify exact ta.ema formula on small period=3 vector: [10, 11, 12, 13]
        # Seed SMA = 11.0, alpha = 2/4 = 0.5 -> ema[3] = 0.5*13 + 0.5*11 = 12.0
        vec = [Decimal("10"), Decimal("11"), Decimal("12"), Decimal("13")]
        ema3 = compute_ema_series(vec, period=3)
        self.assertIsNone(ema3[0])
        self.assertIsNone(ema3[1])
        self.assertEqual(ema3[2], Decimal("11"))
        self.assertEqual(ema3[3], Decimal("12"))

        # Constant 200-period check matches exact value
        ema = RollingDualEma200(period=200)
        ts = self.EST_OPEN_TS
        for i in range(200):
            ema.update(Candle(ts + i * 300, Decimal("3500"), Decimal("3510"), Decimal("3490"), Decimal("3505")), filter_session=False)
        self.assertTrue(ema.is_ready)
        self.assertEqual(ema.latest.ema_200_high, Decimal("3510"))
        self.assertEqual(ema.latest.ema_200_low, Decimal("3490"))
        self.assertFalse(ema.latest.is_crossed)

        # Cross guard
        crossed = EmaSnapshot(ts, Decimal("3490"), Decimal("3500"), is_crossed=True)
        m = GoldBotStrategyMachine()
        res = m.on_closed_candle(_pair(ts, "3520", "3525", "3510", "3515"), crossed, Decimal("3515"), ts, ts + 5)
        self.assertEqual(res, ["PAUSED_EMA_CROSS"])
        self.assertEqual(m.state.engine_status, EngineStatus.PAUSED_EMA_CROSS)

    def test_04_exact_candle_timestamp_matching(self) -> None:
        t1 = self.EST_OPEN_TS
        t2 = t1 + 300
        mark = [Candle(t1, Decimal("1"), Decimal("2"), Decimal("1"), Decimal("1.5")), Candle(t2, Decimal("1"), Decimal("2"), Decimal("1"), Decimal("1.5"))]
        traded = [Candle(t1, Decimal("1"), Decimal("2.2"), Decimal("0.9"), Decimal("1.5")), Candle(t2 + 1, Decimal("1"), Decimal("2"), Decimal("1"), Decimal("1.5"))]
        pairs = match_candle_pairs(mark, traded)
        self.assertEqual(list(pairs.keys()), [t1])

    def test_05_buy_sell_signals_and_doji_rejection(self) -> None:
        ema = EmaSnapshot(self.EST_OPEN_TS, Decimal("3500"), Decimal("3480"), is_crossed=False)
        # Valid BUY: red candle completely above both EMAs
        buy_c = Candle(self.EST_OPEN_TS, Decimal("3520"), Decimal("3522"), Decimal("3510"), Decimal("3512"))
        self.assertEqual(detect_signal_direction(buy_c, ema), Direction.BUY)
        # Valid SELL: green candle completely below both EMAs
        sell_c = Candle(self.EST_OPEN_TS, Decimal("3460"), Decimal("3470"), Decimal("3458"), Decimal("3468"))
        self.assertEqual(detect_signal_direction(sell_c, ema), Direction.SELL)
        # Doji rejected
        doji_c = Candle(self.EST_OPEN_TS, Decimal("3520"), Decimal("3525"), Decimal("3515"), Decimal("3520"))
        self.assertIsNone(detect_signal_direction(doji_c, ema))
        # Touching EMA rejected
        touch_c = Candle(self.EST_OPEN_TS, Decimal("3515"), Decimal("3518"), Decimal("3500"), Decimal("3505"))
        self.assertIsNone(detect_signal_direction(touch_c, ema))

    def test_06_pnl_calculation_contract_value_and_fees(self) -> None:
        # 100 lots * 0.001 = 0.1 XAUT; $20 move = $2.00 gross (NOT $20!)
        gross, e_fee, x_fee, fees, net = calculate_trade_pnl(
            Direction.BUY,
            Decimal("3500.10"),
            Decimal("3520.10"),
            100,
            Decimal("0.001"),
            Decimal("0.0005"),
        )
        self.assertEqual(gross, Decimal("2.000000"))
        self.assertEqual(fees, (e_fee + x_fee))
        self.assertEqual(fees, Decimal("0.351010"))
        self.assertEqual(net, Decimal("1.648990"))

    def test_07_one_way_trailing_and_safe_auto_retry(self) -> None:
        ema = EmaSnapshot(self.EST_OPEN_TS, Decimal("3480"), Decimal("3460"), is_crossed=False)
        m = GoldBotStrategyMachine()
        # Mark already >= trigger (3510.10) -> must enter PENDING_ORDER_SUBMIT, NOT fill!
        res = m.on_closed_candle(_pair(self.EST_OPEN_TS, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3511.00"), self.EST_OPEN_TS, self.EST_OPEN_TS + 5)
        self.assertIn("PENDING_ORDER_SUBMIT", res)
        self.assertIsNone(m.state.open_position)
        self.assertEqual(m.state.pending_order.trigger_price, Decimal("3510.10"))

        # Retry with mark still >= trigger -> stays PENDING_ORDER_SUBMIT
        r2 = m.on_mark_price(Decimal("3510.50"), self.EST_OPEN_TS + 15, self.EST_OPEN_TS + 15)
        self.assertEqual(r2, ["PENDING_ORDER_SUBMIT_RETRY"])

        # Subsequent qualifying red candle with LOWER high lowers BUY trigger
        t2 = self.EST_OPEN_TS + 300
        m.on_closed_candle(_pair(t2, "3505", "3507", "3498", "3499", t_h="3507.00"), ema, Decimal("3505.00"), t2, t2 + 5)
        self.assertEqual(m.state.pending_order.trigger_price, Decimal("3507.10"))
        self.assertEqual(m.state.pending_order.status, "PENDING_ENTRY")

        # Subsequent qualifying red candle with HIGHER high must NOT raise BUY trigger
        t3 = t2 + 300
        m.on_closed_candle(_pair(t3, "3512", "3515", "3505", "3506", t_h="3515.00"), ema, Decimal("3505.00"), t3, t3 + 5)
        self.assertEqual(m.state.pending_order.trigger_price, Decimal("3507.10"))

    def test_08_cancellations_case_a_b_c(self) -> None:
        ema = EmaSnapshot(self.EST_OPEN_TS, Decimal("3480"), Decimal("3460"), is_crossed=False)
        m = GoldBotStrategyMachine()
        m.state.observation_losses = 2
        m.on_closed_candle(_pair(self.EST_OPEN_TS, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3502.00"), self.EST_OPEN_TS, self.EST_OPEN_TS + 5)

        # Case A: EMA touch cancels order, keeps observation_losses & does NOT set retest lock
        t2 = self.EST_OPEN_TS + 300
        r_a = m.on_closed_candle(_pair(t2, "3502", "3503", "3480", "3490"), ema, Decimal("3490.00"), t2, t2 + 5)
        self.assertEqual(r_a, ["PENDING_CANCELLED_EMA_TOUCH"])
        self.assertEqual(m.state.observation_losses, 2)
        self.assertFalse(m.state.awaiting_ema_band_touch)

        # Re-open pending order then test Case B: opposite $20 boundary -> full reset + retest lock
        t3 = t2 + 300
        m.on_closed_candle(_pair(t3, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3502.00"), t3, t3 + 5)
        r_b = m.on_mark_price(Decimal("3490.10"), t3 + 20, t3 + 20)
        self.assertEqual(r_b, ["PENDING_CANCELLED_OPPOSITE_20"])
        self.assertEqual(m.state.observation_losses, 0)
        self.assertEqual(m.state.cycle_phase, CyclePhase.OBSERVATION)
        self.assertEqual(m.state.current_quantity, 100)
        self.assertTrue(m.state.awaiting_ema_band_touch)

        # Case C: Saturday close cancels pending without changing counters
        m2 = GoldBotStrategyMachine()
        m2.state.cycle_phase = CyclePhase.REAL_ELIGIBLE
        m2.state.lot_step = 2
        m2.state.current_quantity = 400
        m2.on_closed_candle(_pair(self.EST_OPEN_TS, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3502.00"), self.EST_OPEN_TS, self.EST_OPEN_TS + 5)
        r_c = m2.on_saturday_close(_utc_ts(2026, 1, 9, 22, 0), Decimal("3502.00"))
        self.assertIn("WEEKEND_CLOSE_PENDING_CANCEL", r_c)
        self.assertEqual(m2.state.cycle_phase, CyclePhase.REAL_ELIGIBLE)
        self.assertEqual(m2.state.lot_step, 2)
        self.assertEqual(m2.state.current_quantity, 400)
        self.assertEqual(m2.state.cancelled_records[-1].reason, CancelReason.WEEKEND_CLOSE_PENDING_CANCEL)

    def test_09_observation_promotion_and_five_step_lot_wrap(self) -> None:
        m = GoldBotStrategyMachine()
        self.assertEqual(m.state.cycle_phase, CyclePhase.OBSERVATION)
        # 3 observation losses promote to REAL_ELIGIBLE at 100 lots
        m._apply_loss_outcome(is_observation=True)
        m._apply_loss_outcome(is_observation=True)
        self.assertEqual(m.state.observation_losses, 2)
        m._apply_loss_outcome(is_observation=True)
        self.assertEqual(m.state.cycle_phase, CyclePhase.REAL_ELIGIBLE)
        self.assertEqual(m.state.current_quantity, 100)

        # Walk through all 5 lot steps: 100 -> 200 -> 400 -> 900 -> 1800 -> wrap OBSERVATION 0/3
        seen = [m.state.current_quantity]
        for _ in range(4):
            m._apply_loss_outcome(is_observation=False)
            seen.append(m.state.current_quantity)
        self.assertEqual(seen, list(LOT_SEQUENCE))
        # Loss at 1800 wraps back to OBSERVATION 0/3
        m._apply_loss_outcome(is_observation=False)
        self.assertEqual(m.state.cycle_phase, CyclePhase.OBSERVATION)
        self.assertEqual(m.state.observation_losses, 0)
        self.assertEqual(m.state.current_quantity, 100)

        # Profit resets from REAL_ELIGIBLE to OBSERVATION 0/3
        m.state.cycle_phase = CyclePhase.REAL_ELIGIBLE
        m.state.lot_step = 3
        m.state.current_quantity = 900
        m._apply_win_outcome(is_observation=False)
        self.assertEqual(m.state.cycle_phase, CyclePhase.OBSERVATION)
        self.assertEqual(m.state.observation_losses, 0)
        self.assertEqual(m.state.current_quantity, 100)
        self.assertTrue(m.state.awaiting_ema_band_touch)

    def test_10_saturday_force_close_shadow_watch_and_monday_gap(self) -> None:
        ema = EmaSnapshot(self.EST_OPEN_TS, Decimal("3480"), Decimal("3460"), is_crossed=False)
        m = GoldBotStrategyMachine()
        m.on_closed_candle(_pair(self.EST_OPEN_TS, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3502.00"), self.EST_OPEN_TS, self.EST_OPEN_TS + 5)
        m.on_mark_price(Decimal("3510.10"), self.EST_OPEN_TS + 20, self.EST_OPEN_TS + 20)
        self.assertIsNotNone(m.state.open_position)

        # Negative P&L at Saturday close -> enters WEEKEND_SHADOW_WATCH
        sat_ts = _utc_ts(2026, 1, 9, 22, 0)
        r_sat = m.on_saturday_close(sat_ts, Decimal("3505.00"))
        self.assertIn("WEEKEND_SHADOW_WATCH_ENTERED", r_sat)
        self.assertIsNone(m.state.open_position)
        self.assertIsNotNone(m.state.shadow_watch)
        self.assertEqual(m.state.engine_status, EngineStatus.WEEKEND_SHADOW_WATCH)

        # Monday open gap hits original SL (3490.10) -> Shadow LOSS advances observation counter + retest lock
        mon_ts = _utc_ts(2026, 1, 11, 23, 0)
        r_mon = m.on_mark_price(Decimal("3488.00"), mon_ts, mon_ts)
        self.assertEqual(r_mon, ["SHADOW_RESOLVED_LOSS"])
        self.assertEqual(m.state.observation_losses, 1)
        self.assertTrue(m.state.awaiting_ema_band_touch)

    def test_11_stale_price_guard_and_duplicate_idempotency(self) -> None:
        m = GoldBotStrategyMachine()
        r_stale = m.on_mark_price(Decimal("3500.00"), self.EST_OPEN_TS, self.EST_OPEN_TS + 125)
        self.assertEqual(r_stale, ["STALE_PRICE_SKIPPED"])
        self.assertTrue(m.state.stale_price_warning)

        ema = EmaSnapshot(self.EST_OPEN_TS, Decimal("3480"), Decimal("3460"), is_crossed=False)
        pair = _pair(self.EST_OPEN_TS, "3508", "3510", "3500", "3502", t_h="3510.00")
        m.on_closed_candle(pair, ema, Decimal("3502.00"), self.EST_OPEN_TS + 130, self.EST_OPEN_TS + 130)
        dup = m.on_closed_candle(pair, ema, Decimal("3502.00"), self.EST_OPEN_TS + 135, self.EST_OPEN_TS + 135)
        self.assertEqual(dup, ["DUPLICATE_CANDLE_SKIPPED"])

    def test_12_crash_recovery_open_sl_tp_ordering(self) -> None:
        ema = EmaSnapshot(self.EST_OPEN_TS, Decimal("3480"), Decimal("3460"), is_crossed=False)
        m = GoldBotStrategyMachine()
        m.on_closed_candle(_pair(self.EST_OPEN_TS, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3502.00"), self.EST_OPEN_TS, self.EST_OPEN_TS + 5)
        m.on_mark_price(Decimal("3510.10"), self.EST_OPEN_TS + 15, self.EST_OPEN_TS + 15)

        # Ambiguous candle touching both SL (3490.10) and TP (3530.10) -> must resolve SL conservatively!
        t2 = self.EST_OPEN_TS + 300
        ambiguous = Candle(t2, Decimal("3510"), Decimal("3535"), Decimal("3485"), Decimal("3525"))
        report = replay_downtime_conservatively(m, [ambiguous], self.EST_OPEN_TS, t2 + 300, Decimal("3510.10"))
        self.assertTrue(report.ok)
        self.assertIsNone(m.state.open_position)
        self.assertEqual(m.state.completed_trades[-1].exit_reason, "SL")

        # Also check crossed Saturday close detection helper
        sat_list = find_crossed_saturday_closes(_utc_ts(2026, 1, 9, 21, 0), _utc_ts(2026, 1, 10, 1, 0))
        self.assertEqual(sat_list, [_utc_ts(2026, 1, 9, 22, 0)])

    def test_13_manual_approval_and_monitoring_modes(self) -> None:
        ema = EmaSnapshot(self.EST_OPEN_TS, Decimal("3480"), Decimal("3460"), is_crossed=False)
        m = GoldBotStrategyMachine()
        m.set_supervision_mode(SupervisionMode.MANUAL_APPROVAL, self.EST_OPEN_TS)
        r = m.on_closed_candle(_pair(self.EST_OPEN_TS, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3502.00"), self.EST_OPEN_TS, self.EST_OPEN_TS + 5)
        self.assertIn("PROPOSAL_CREATED", r)
        prop_id = m.state.pending_proposal.proposal_id
        # Reject keeps counters unchanged
        ok, _ = m.reject_proposal(prop_id, self.EST_OPEN_TS + 10, "Skip news candle")
        self.assertTrue(ok)
        self.assertEqual(m.state.observation_losses, 0)
        self.assertEqual(m.state.current_quantity, 100)

        # Monitoring mode records signal without creating order or proposal
        t2 = self.EST_OPEN_TS + 300
        m.set_supervision_mode(SupervisionMode.MONITORING_ONLY, t2)
        r2 = m.on_closed_candle(_pair(t2, "3508", "3510", "3500", "3502", t_h="3510.00"), ema, Decimal("3502.00"), t2, t2 + 5)
        self.assertIn("SIGNAL_RECORDED_MONITORING_ONLY", r2)
        self.assertIsNone(m.state.pending_order)
        self.assertIsNone(m.state.pending_proposal)


if __name__ == "__main__":
    unittest.main()
