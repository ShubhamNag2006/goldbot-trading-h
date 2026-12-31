"""GoldBot autonomous background engine service.

Runs independently of any open browser session:
- Loads & validates live Delta Exchange India product metadata.
- Warms up EMA_200_High & EMA_200_Low with >= 2,000 valid closed session candles.
- Runs conservative crash recovery on startup.
- Polls & evaluates live Mark Price every 15 seconds.
- Evaluates closed 5-minute candles exactly 5 seconds after candle close.
- Persists every transition atomically in SQLite/PostgreSQL + JSON snapshots.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from decimal import Decimal
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy.orm import Session, sessionmaker

from .config import (
    ALLOW_LIVE_TRADING,
    ALLOW_ORDER_PLACEMENT,
    ALLOW_PRIVATE_ENDPOINTS,
    CANDLE_CLOSE_DELAY_SECONDS,
    DEFAULT_CONTRACT_VALUE,
    DEFAULT_TICK_SIZE,
    EMA_WARMUP_CANDLES,
    EngineSettings,
    LOT_SEQUENCE,
    MARK_POLL_INTERVAL_SECONDS,
    MARK_SYMBOL,
    SIMULATED_TAKER_FEE_RATE,
    TIMEFRAME_SECONDS,
    TRADED_SYMBOL,
    TRADING_MODE,
)
from .database import (
    CompletedTradeRow,
    EmaHistoryRow,
    LotProgressionRow,
    MarkPriceHistoryRow,
    MarketCandleRow,
    ObservationHistoryRow,
    OpenPositionRow,
    OperatorActionRow,
    PendingOrderRow,
    RecoveryEventRow,
    ShadowWatchRow,
    SystemHealthRow,
    SystemStateRow,
    TradeProposalRow,
    TradingEventRow,
    create_db_session_factory,
)
from .delta_client import DeltaPublicClient, ProductMetadata
from .dst_schedule import (
    SessionStatus,
    classify_session,
    is_valid_session_candle,
    utc_from_epoch,
)
from .exports import generate_all_exports, sync_to_google_sheet
from .indicators import RollingDualEma200
from .models_domain import (
    CyclePhase,
    Direction,
    EngineStatus,
    GoldBotState,
    OpenPosition,
    PendingOrder,
    ShadowWatchPlan,
    SupervisionMode,
    TradeProposal,
)
from .persistence import configure_rotating_logger, sync_state_snapshots
from .recovery import RecoveryReport, replay_downtime_conservatively
from .safety import assert_paper_trading_invariants
from .strategy_rules import GoldBotStrategyMachine, match_candle_pairs


BroadcastFn = Callable[[dict[str, Any]], Awaitable[None]]


class GoldBotEngineService:
    """Coordinates market data, EMA warmup, deterministic strategy execution, DB, and WS updates."""

    def __init__(self, settings: EngineSettings) -> None:
        assert_paper_trading_invariants()
        self.settings = settings
        self.logger = configure_rotating_logger(settings.data_dir)
        self.db_engine, self.session_factory = create_db_session_factory(settings.database_url)
        self.client = DeltaPublicClient(base_url=settings.delta_base_url)
        self.ema = RollingDualEma200()
        self.product_meta: Optional[ProductMetadata] = None
        self.machine = GoldBotStrategyMachine(
            state=self._load_state_from_db(),
            tick_size=DEFAULT_TICK_SIZE,
            contract_value=DEFAULT_CONTRACT_VALUE,
            taker_fee_rate=SIMULATED_TAKER_FEE_RATE,
        )
        self.running: bool = False
        self._task: Optional[asyncio.Task[None]] = None
        self._broadcast: Optional[BroadcastFn] = None
        self._last_heartbeat_epoch: int = 0
        self._last_error: str = ""
        self._delta_api_ok: bool = False
        self._last_recovery: Optional[RecoveryReport] = None
        self._last_evaluated_candle_close: int = 0
        self._last_saturday_close_handled: int = 0

    def set_broadcaster(self, fn: BroadcastFn) -> None:
        self._broadcast = fn

    async def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._broadcast is not None:
            await self._broadcast({"type": event_type, "data": payload, "ts": int(time.time())})

    # ── DB Hydration & Transactional Persistence ─────────────────────

    def _load_state_from_db(self) -> GoldBotState:
        state = GoldBotState()
        with self.session_factory() as session:
            row = session.get(SystemStateRow, 1)
            if row is None:
                return state
            state.supervision_mode = SupervisionMode(row.supervision_mode)
            state.engine_status = EngineStatus(row.engine_status)
            state.entries_paused = bool(row.entries_paused)
            state.cycle_phase = CyclePhase(row.cycle_phase)
            state.observation_losses = int(row.observation_losses)
            state.lot_step = int(row.lot_step)
            state.current_quantity = int(row.current_quantity)
            state.awaiting_ema_band_touch = bool(row.awaiting_ema_band_touch)
            state.ema_cross_paused = bool(row.ema_cross_paused)
            state.recovery_review_required = bool(row.recovery_review_required)
            state.last_processed_candle_time = int(row.last_processed_candle_time)
            state.last_mark_price = Decimal(str(row.last_mark_price)) if row.last_mark_price is not None else None
            state.last_mark_price_epoch = int(row.last_mark_price_epoch)
            state.observation_realized_pnl = Decimal(str(row.observation_realized_pnl))
            state.real_eligible_realized_pnl = Decimal(str(row.real_eligible_realized_pnl))

            pos_row = session.query(OpenPositionRow).first()
            if pos_row is not None:
                state.open_position = OpenPosition(
                    position_id=pos_row.position_id,
                    order_id=pos_row.order_id,
                    signal_id=pos_row.signal_id,
                    direction=Direction(pos_row.direction),
                    trigger_price=Decimal(str(pos_row.trigger_price)),
                    entry_price=Decimal(str(pos_row.entry_price)),
                    tp_price=Decimal(str(pos_row.tp_price)),
                    sl_price=Decimal(str(pos_row.sl_price)),
                    quantity=int(pos_row.quantity),
                    contract_value=Decimal(str(pos_row.contract_value)),
                    phase=CyclePhase(pos_row.phase),
                    lot_step=int(pos_row.lot_step),
                    opened_at_epoch=int(pos_row.opened_at_epoch),
                    supervision_mode=SupervisionMode(pos_row.supervision_mode),
                )

            ord_row = (
                session.query(PendingOrderRow)
                .filter(PendingOrderRow.status.in_(["PENDING_ORDER_SUBMIT", "PENDING_ENTRY"]))
                .first()
            )
            if ord_row is not None:
                state.pending_order = PendingOrder(
                    order_id=ord_row.order_id,
                    signal_id=ord_row.signal_id,
                    direction=Direction(ord_row.direction),
                    trigger_price=Decimal(str(ord_row.trigger_price)),
                    tp_price=Decimal(str(ord_row.tp_price)),
                    sl_price=Decimal(str(ord_row.sl_price)),
                    quantity=int(ord_row.quantity),
                    phase=CyclePhase(ord_row.phase),
                    lot_step=int(ord_row.lot_step),
                    created_at_epoch=int(ord_row.created_at_epoch),
                    source_candle_time=int(ord_row.source_candle_time),
                    last_trailed_candle_time=int(ord_row.last_trailed_candle_time),
                    status=ord_row.status,
                    supervision_mode=SupervisionMode(ord_row.supervision_mode),
                    trail_count=int(ord_row.trail_count),
                    retry_count=int(ord_row.retry_count),
                )

            sw_row = session.query(ShadowWatchRow).filter(ShadowWatchRow.status == "WATCHING").first()
            if sw_row is not None:
                state.shadow_watch = ShadowWatchPlan(
                    shadow_id=sw_row.shadow_id,
                    source_position_id=sw_row.source_position_id,
                    direction=Direction(sw_row.direction),
                    original_trigger_price=Decimal(str(sw_row.original_trigger_price)),
                    original_entry_price=Decimal(str(sw_row.original_entry_price)),
                    tp_price=Decimal(str(sw_row.tp_price)),
                    sl_price=Decimal(str(sw_row.sl_price)),
                    quantity=int(sw_row.quantity),
                    contract_value=Decimal(str(sw_row.contract_value)),
                    phase=CyclePhase(sw_row.phase),
                    lot_step=int(sw_row.lot_step),
                    saturday_close_epoch=int(sw_row.saturday_close_epoch),
                    saturday_close_price=Decimal(str(sw_row.saturday_close_price)),
                    actual_close_net_pnl=Decimal(str(sw_row.actual_close_net_pnl)),
                    status=sw_row.status,
                )

            prop_row = (
                session.query(TradeProposalRow)
                .filter(TradeProposalRow.status == "AWAITING_APPROVAL")
                .first()
            )
            if prop_row is not None:
                state.pending_proposal = TradeProposal(
                    proposal_id=prop_row.proposal_id,
                    signal_id=prop_row.signal_id,
                    direction=Direction(prop_row.direction),
                    trigger_price=Decimal(str(prop_row.trigger_price)),
                    tp_price=Decimal(str(prop_row.tp_price)),
                    sl_price=Decimal(str(prop_row.sl_price)),
                    quantity=int(prop_row.quantity),
                    phase=CyclePhase(prop_row.phase),
                    lot_step=int(prop_row.lot_step),
                    candle_time=int(prop_row.candle_time_epoch),
                    ema_200_high=Decimal("0"),
                    ema_200_low=Decimal("0"),
                    traded_ref_price=Decimal("0"),
                    created_at_epoch=int(prop_row.created_at_epoch),
                    status=prop_row.status,
                )

            seen = session.query(TradingEventRow.event_id).all()
            state.processed_event_ids = {r[0] for r in seen}
        return state

    def _persist_state_tx(self) -> None:
        """Persist current engine state atomically inside a single database transaction."""
        st = self.machine.state
        now_epoch = int(time.time())
        with self.session_factory() as session:
            row = session.get(SystemStateRow, 1)
            if row is None:
                row = SystemStateRow(id=1)
                session.add(row)
            row.trading_mode = TRADING_MODE
            row.supervision_mode = st.supervision_mode.value
            row.engine_status = st.engine_status.value
            row.entries_paused = st.entries_paused
            row.cycle_phase = st.cycle_phase.value
            row.observation_losses = st.observation_losses
            row.lot_step = st.lot_step
            row.current_quantity = st.current_quantity
            row.awaiting_ema_band_touch = st.awaiting_ema_band_touch
            row.ema_cross_paused = st.ema_cross_paused
            row.recovery_review_required = st.recovery_review_required
            row.last_processed_candle_time = st.last_processed_candle_time
            row.last_mark_price = st.last_mark_price
            row.last_mark_price_epoch = st.last_mark_price_epoch
            row.observation_realized_pnl = st.observation_realized_pnl
            row.real_eligible_realized_pnl = st.real_eligible_realized_pnl
            row.contract_value = self.machine.contract_value
            row.tick_size = self.machine.tick_size

            # Sync active position
            session.query(OpenPositionRow).delete()
            if st.open_position is not None:
                p = st.open_position
                session.add(
                    OpenPositionRow(
                        position_id=p.position_id,
                        order_id=p.order_id,
                        signal_id=p.signal_id,
                        direction=p.direction.value,
                        trigger_price=p.trigger_price,
                        entry_price=p.entry_price,
                        tp_price=p.tp_price,
                        sl_price=p.sl_price,
                        quantity=p.quantity,
                        contract_value=p.contract_value,
                        phase=p.phase.value,
                        lot_step=p.lot_step,
                        supervision_mode=p.supervision_mode.value,
                        opened_at_epoch=p.opened_at_epoch,
                    )
                )

            # Upsert active pending order
            if st.pending_order is not None:
                o = st.pending_order
                existing_ord = session.get(PendingOrderRow, o.order_id)
                if existing_ord is None:
                    existing_ord = PendingOrderRow(
                        order_id=o.order_id,
                        signal_id=o.signal_id,
                        direction=o.direction.value,
                        trigger_price=o.trigger_price,
                        tp_price=o.tp_price,
                        sl_price=o.sl_price,
                        quantity=o.quantity,
                        phase=o.phase.value,
                        lot_step=o.lot_step,
                        status=o.status,
                        supervision_mode=o.supervision_mode.value,
                        source_candle_time=o.source_candle_time,
                        last_trailed_candle_time=o.last_trailed_candle_time,
                        trail_count=o.trail_count,
                        retry_count=o.retry_count,
                        created_at_epoch=o.created_at_epoch,
                        updated_at_epoch=now_epoch,
                    )
                    session.add(existing_ord)
                else:
                    existing_ord.trigger_price = o.trigger_price
                    existing_ord.tp_price = o.tp_price
                    existing_ord.sl_price = o.sl_price
                    existing_ord.status = o.status
                    existing_ord.last_trailed_candle_time = o.last_trailed_candle_time
                    existing_ord.trail_count = o.trail_count
                    existing_ord.retry_count = o.retry_count
                    existing_ord.updated_at_epoch = now_epoch

            # Insert new completed trades idempotently
            for t in st.completed_trades:
                if session.get(CompletedTradeRow, t.trade_id) is None:
                    session.add(
                        CompletedTradeRow(
                            trade_id=t.trade_id,
                            position_id=t.position_id,
                            direction=t.direction.value,
                            trigger_price=t.trigger_price,
                            entry_price=t.entry_price,
                            exit_price=t.exit_price,
                            tp_price=t.tp_price,
                            sl_price=t.sl_price,
                            quantity=t.quantity,
                            contract_value=t.contract_value,
                            gross_pnl=t.gross_pnl,
                            entry_fee=t.entry_fee,
                            exit_fee=t.exit_fee,
                            total_fees=t.total_fees,
                            funding_fee=t.funding_fee,
                            net_pnl=t.net_pnl,
                            exit_reason=t.exit_reason,
                            shadow_outcome=t.shadow_outcome,
                            phase=t.phase.value,
                            lot_step=t.lot_step,
                            supervision_mode=t.supervision_mode.value,
                            opened_at_epoch=t.opened_at_epoch,
                            closed_at_epoch=t.closed_at_epoch,
                        )
                    )

            # Upsert shadow watch
            if st.shadow_watch is not None:
                sw = st.shadow_watch
                existing_sw = session.get(ShadowWatchRow, sw.shadow_id)
                if existing_sw is None:
                    session.add(
                        ShadowWatchRow(
                            shadow_id=sw.shadow_id,
                            source_position_id=sw.source_position_id,
                            direction=sw.direction.value,
                            original_trigger_price=sw.original_trigger_price,
                            original_entry_price=sw.original_entry_price,
                            tp_price=sw.tp_price,
                            sl_price=sw.sl_price,
                            quantity=sw.quantity,
                            contract_value=sw.contract_value,
                            phase=sw.phase.value,
                            lot_step=sw.lot_step,
                            saturday_close_epoch=sw.saturday_close_epoch,
                            saturday_close_price=sw.saturday_close_price,
                            actual_close_net_pnl=sw.actual_close_net_pnl,
                            status=sw.status,
                            resolved_at_epoch=sw.resolved_at_epoch,
                            resolved_price=sw.resolved_price,
                            resolution_reason=sw.resolution_reason,
                        )
                    )
                else:
                    existing_sw.status = sw.status
                    existing_sw.resolved_at_epoch = sw.resolved_at_epoch
                    existing_sw.resolved_price = sw.resolved_price
                    existing_sw.resolution_reason = sw.resolution_reason

            # Upsert pending proposal
            if st.pending_proposal is not None:
                pr = st.pending_proposal
                existing_pr = session.get(TradeProposalRow, pr.proposal_id)
                if existing_pr is None:
                    session.add(
                        TradeProposalRow(
                            proposal_id=pr.proposal_id,
                            signal_id=pr.signal_id,
                            direction=pr.direction.value,
                            trigger_price=pr.trigger_price,
                            tp_price=pr.tp_price,
                            sl_price=pr.sl_price,
                            quantity=pr.quantity,
                            phase=pr.phase.value,
                            lot_step=pr.lot_step,
                            candle_time_epoch=pr.candle_time,
                            status=pr.status,
                            created_at_epoch=pr.created_at_epoch,
                            decided_at_epoch=pr.decided_at_epoch,
                            decision_note=pr.decision_note,
                        )
                    )
                else:
                    existing_pr.status = pr.status
                    existing_pr.decided_at_epoch = pr.decided_at_epoch
                    existing_pr.decision_note = pr.decision_note

            # Append new journal events idempotently
            for ev in st.events[-100:]:
                if session.get(TradingEventRow, ev.event_id) is None:
                    session.add(
                        TradingEventRow(
                            event_id=ev.event_id,
                            event_type=ev.event_type,
                            message=ev.message,
                            payload_json=json.dumps(ev.payload),
                            timestamp_epoch=ev.timestamp_epoch,
                        )
                    )

            session.commit()

        sync_state_snapshots(self.settings.data_dir, st)

    def _record_operator_action(self, action_type: str, actor: str, details: dict[str, Any]) -> None:
        with self.session_factory() as session:
            session.add(
                OperatorActionRow(
                    action_id=f"op_{uuid.uuid4().hex[:12]}",
                    action_type=action_type,
                    actor=actor,
                    details_json=json.dumps(details),
                    timestamp_epoch=int(time.time()),
                )
            )
            session.commit()

    def _record_health(self, session_status: str) -> None:
        with self.session_factory() as session:
            session.add(
                SystemHealthRow(
                    delta_api_ok=self._delta_api_ok,
                    db_ok=True,
                    ema_ready=self.ema.is_ready,
                    stale_price_warning=self.machine.state.stale_price_warning,
                    last_mark_price_epoch=self.machine.state.last_mark_price_epoch,
                    last_candle_epoch=self.machine.state.last_processed_candle_time,
                    session_status=session_status,
                    error_message=self._last_error,
                    heartbeat_epoch=self._last_heartbeat_epoch,
                )
            )
            session.commit()

    # ── Lifecycle ────────────────────────────────────────────────────

    async def bootstrap(self) -> None:
        """Fetch live product metadata, warm up EMA 200 on >=2,000 valid candles, and recover."""
        now_epoch = int(time.time())
        try:
            self.product_meta = await self.client.fetch_product_metadata(TRADED_SYMBOL)
            self.machine.contract_value = self.product_meta.contract_value
            self.machine.tick_size = self.product_meta.tick_size
            self._delta_api_ok = True
            self.logger.info(
                "Verified Delta XAUTUSD metadata: contract_value=%s tick_size=%s",
                self.product_meta.contract_value,
                self.product_meta.tick_size,
            )

            warmup_candles = await self.client.fetch_warmup_mark_candles(now_epoch, EMA_WARMUP_CANDLES)
            self.ema.warmup(warmup_candles)
            self.logger.info("EMA200 warmup complete with %d valid session candles.", self.ema.valid_candle_count)

            # Conservative crash recovery if prior state existed
            last_seen = self.machine.state.last_processed_candle_time
            if last_seen > 0 and (
                self.machine.state.open_position is not None
                or self.machine.state.pending_order is not None
                or self.machine.state.shadow_watch is not None
            ):
                missed = [c for c in warmup_candles if c.time > last_seen]
                report = replay_downtime_conservatively(
                    self.machine,
                    missed,
                    last_seen_epoch=last_seen,
                    now_epoch=now_epoch,
                    last_known_mark_price=self.machine.state.last_mark_price,
                )
                self._last_recovery = report
                with self.session_factory() as session:
                    session.add(
                        RecoveryEventRow(
                            recovery_id=f"rec_{uuid.uuid4().hex[:12]}",
                            ok=report.ok,
                            paused_for_review=report.paused_for_review,
                            missed_candles_inspected=report.missed_candles_inspected,
                            saturday_closes_processed=report.saturday_closes_processed,
                            actions_json=json.dumps(report.actions),
                            message=report.message,
                            timestamp_epoch=now_epoch,
                        )
                    )
                    session.commit()

            self._persist_state_tx()
        except Exception as exc:
            self._delta_api_ok = False
            self._last_error = str(exc)
            self.logger.exception("Bootstrap error: %s", exc)

    async def start(self) -> None:
        if self.running:
            return
        self.running = True
        await self.bootstrap()
        self._task = asyncio.create_task(self._run_loop())
        await self._emit("engine_started", self.get_snapshot())

    async def stop(self) -> None:
        self.running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        while self.running:
            now_epoch = int(time.time())
            self._last_heartbeat_epoch = now_epoch
            session_info = classify_session(utc_from_epoch(now_epoch))

            try:
                # 1. Poll live Mark Price (15-second schedule)
                ticker = await self.client.fetch_live_ticker(TRADED_SYMBOL)
                self._delta_api_ok = True
                self._last_error = ""

                with self.session_factory() as session:
                    existing = (
                        session.query(MarkPriceHistoryRow)
                        .filter_by(symbol=TRADED_SYMBOL, price_epoch=ticker.timestamp_epoch)
                        .first()
                    )
                    if existing is None:
                        session.add(
                            MarkPriceHistoryRow(
                                symbol=TRADED_SYMBOL,
                                price_epoch=ticker.timestamp_epoch,
                                mark_price=ticker.mark_price,
                                spot_price=ticker.spot_price,
                            )
                        )
                        session.commit()

                # Saturday close transition check
                if session_info.status == SessionStatus.WEEKEND_CLOSED and session_info.is_saturday_close_minute:
                    sat_bucket = (now_epoch // TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS
                    if sat_bucket != self._last_saturday_close_handled:
                        self._last_saturday_close_handled = sat_bucket
                        self.machine.on_saturday_close(sat_bucket, ticker.mark_price)

                mark_actions = self.machine.on_mark_price(ticker.mark_price, ticker.timestamp_epoch, now_epoch)

                # 2. Evaluate closed 5m candle exactly 5 seconds after candle close
                current_bucket = (now_epoch // TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS
                seconds_into_candle = now_epoch - current_bucket
                last_closed_open = current_bucket - TIMEFRAME_SECONDS

                if (
                    seconds_into_candle >= CANDLE_CLOSE_DELAY_SECONDS
                    and last_closed_open > self._last_evaluated_candle_close
                ):
                    self._last_evaluated_candle_close = last_closed_open
                    mark_list, traded_list = await self.client.fetch_latest_closed_pair(now_epoch)
                    pairs = match_candle_pairs(mark_list, traded_list)
                    for ts in sorted(pairs.keys()):
                        pair = pairs[ts]
                        snap = self.ema.update(pair.mark, filter_session=True)
                        if snap is None:
                            continue
                        self.machine.on_closed_candle(
                            pair,
                            snap,
                            ticker.mark_price,
                            ticker.timestamp_epoch,
                            now_epoch,
                        )
                        with self.session_factory() as session:
                            if session.get(EmaHistoryRow, snap.time) is None:
                                session.add(
                                    EmaHistoryRow(
                                        open_time_epoch=snap.time,
                                        ema_200_high=snap.ema_200_high,
                                        ema_200_low=snap.ema_200_low,
                                        is_crossed=snap.is_crossed,
                                    )
                                )
                                session.commit()

                self._persist_state_tx()
                self._record_health(session_info.status.value)
                await self._emit(
                    "tick",
                    {
                        "mark_actions": mark_actions,
                        "snapshot": self.get_snapshot(),
                    },
                )
            except Exception as exc:
                self._delta_api_ok = False
                self._last_error = str(exc)
                self.logger.exception("Engine loop error: %s", exc)
                self._record_health(session_info.status.value)

            await asyncio.sleep(MARK_POLL_INTERVAL_SECONDS)

    # ── Read Snapshot & Exports ──────────────────────────────────────

    def get_snapshot(self) -> dict[str, Any]:
        st = self.machine.state
        now_epoch = int(time.time())
        session_info = classify_session(utc_from_epoch(now_epoch))
        latest_ema = self.ema.latest
        return {
            "engine_connected": True,
            "engine_running": self.running,
            "trading_mode": TRADING_MODE,
            "allow_private_endpoints": ALLOW_PRIVATE_ENDPOINTS,
            "allow_order_placement": ALLOW_ORDER_PLACEMENT,
            "allow_live_trading": ALLOW_LIVE_TRADING,
            "supervision_mode": st.supervision_mode.value,
            "engine_status": st.engine_status.value,
            "entries_paused": st.entries_paused,
            "cycle_phase": st.cycle_phase.value,
            "observation_losses": st.observation_losses,
            "lot_step": st.lot_step,
            "lot_sequence": list(LOT_SEQUENCE),
            "current_quantity": st.current_quantity,
            "awaiting_ema_band_touch": st.awaiting_ema_band_touch,
            "ema_cross_paused": st.ema_cross_paused,
            "recovery_review_required": st.recovery_review_required,
            "stale_price_warning": st.stale_price_warning,
            "last_mark_price": str(st.last_mark_price) if st.last_mark_price is not None else None,
            "last_mark_price_epoch": st.last_mark_price_epoch,
            "last_processed_candle_time": st.last_processed_candle_time,
            "ema_200_high": str(latest_ema.ema_200_high) if latest_ema else None,
            "ema_200_low": str(latest_ema.ema_200_low) if latest_ema else None,
            "ema_ready": self.ema.is_ready,
            "ema_warmup_count": self.ema.valid_candle_count,
            "observation_realized_pnl": str(st.observation_realized_pnl),
            "real_eligible_realized_pnl": str(st.real_eligible_realized_pnl),
            "session": {
                "status": session_info.status.value,
                "dst_mode": session_info.dst_mode,
                "ist_timestamp": session_info.ist_timestamp,
                "utc_timestamp": session_info.utc_timestamp,
                "weekly_open_ist": session_info.weekly_open_ist,
                "weekly_close_ist": session_info.weekly_close_ist,
                "daily_rollover_ist": session_info.daily_rollover_ist,
            },
            "health": {
                "delta_api_ok": self._delta_api_ok,
                "db_ok": True,
                "heartbeat_epoch": self._last_heartbeat_epoch,
                "last_error": self._last_error,
            },
            "open_position": st.open_position.__dict__ if st.open_position else None,
            "pending_order": st.pending_order.__dict__ if st.pending_order else None,
            "pending_proposal": st.pending_proposal.__dict__ if st.pending_proposal else None,
            "shadow_watch": st.shadow_watch.__dict__ if st.shadow_watch else None,
        }

    def export_reports(self) -> dict[str, str]:
        return generate_all_exports(
            self.settings.data_dir,
            self.machine.state.completed_trades,
            self.machine.state.cancelled_records,
        )

    def sync_sheets(self) -> dict[str, Any]:
        return sync_to_google_sheet(
            self.settings.google_sheet_id,
            self.settings.google_sheet_name,
            self.machine.state.completed_trades,
            self.machine.state.cancelled_records,
        )
