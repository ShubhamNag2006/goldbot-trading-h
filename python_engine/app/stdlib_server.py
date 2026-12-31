"""Independent stdlib-only HTTP + SQLite runtime for the GoldBot Python trading engine.

Reuses the exact same pure-Python strategy modules (config, safety, dst_schedule,
indicators, models_domain, strategy_rules, recovery, persistence, exports) as the
FastAPI/SQLAlchemy production server (`app/api.py`), so GoldBot can run its real
Python engine on hosts without pip/FastAPI installed (e.g., Python 3.11 stdlib only).

Strictly enforces:
- ALLOW_PRIVATE_ENDPOINTS = False
- ALLOW_ORDER_PLACEMENT = False
- ALLOW_LIVE_TRADING = False
- TRADING_MODE = "PAPER_ONLY"
- Loopback binding (127.0.0.1) + constant-time X-Engine-Token authentication
"""

from __future__ import annotations

import hmac
import json
import os
import signal
import sqlite3
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from enum import Enum
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

from .config import (
    ALLOW_LIVE_TRADING,
    ALLOW_ORDER_PLACEMENT,
    ALLOW_PRIVATE_ENDPOINTS,
    CANDLE_CLOSE_DELAY_SECONDS,
    DEFAULT_CONTRACT_VALUE,
    DEFAULT_TICK_SIZE,
    DELTA_PUBLIC_BASE_URL,
    EMA_WARMUP_CANDLES,
    LOT_SEQUENCE,
    MARK_POLL_INTERVAL_SECONDS,
    MARK_SYMBOL,
    SIMULATED_TAKER_FEE_RATE,
    TIMEFRAME_SECONDS,
    TRADED_SYMBOL,
    TRADING_MODE,
)
from .dst_schedule import SessionStatus, classify_session, is_valid_session_candle, utc_from_epoch
from .exports import generate_csv_reports, generate_html_journal_report
from .indicators import RollingDualEma200
from .models_domain import (
    CancelReason,
    CancelledRecord,
    Candle,
    CompletedTrade,
    CyclePhase,
    Direction,
    EngineStatus,
    GoldBotState,
    OpenPosition,
    PendingOrder,
    ShadowWatchPlan,
    StrategyEvent,
    SupervisionMode,
    TradeProposal,
)
from .persistence import configure_rotating_logger, sync_state_snapshots
from .recovery import replay_downtime_conservatively
from .safety import assert_paper_trading_invariants, validate_public_delta_url
from .strategy_rules import GoldBotStrategyMachine, match_candle_pairs


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, set):
        return sorted(obj)
    if is_dataclass(obj):
        return asdict(obj)
    raise TypeError(f"Not JSON serializable: {type(obj).__name__}")


def _delta_get_json(path: str, params: Optional[dict[str, str | int]] = None, timeout: float = 10.0) -> dict[str, Any]:
    url = f"{DELTA_PUBLIC_BASE_URL}{path}"
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    validate_public_delta_url(url)
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "GoldBot-PaperOnly-Python/1.0"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, dict) or not data.get("success", False):
            raise RuntimeError(f"Delta API returned unsuccessful response for {path}")
        return data


def _init_sqlite_schema(conn: sqlite3.Connection) -> None:
    """Create all 16 authoritative GoldBot tables in SQLite with WAL + FULL sync."""
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=FULL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS system_state (
            id INTEGER PRIMARY KEY,
            trading_mode TEXT NOT NULL,
            supervision_mode TEXT NOT NULL,
            engine_status TEXT NOT NULL,
            entries_paused INTEGER NOT NULL,
            cycle_phase TEXT NOT NULL,
            observation_losses INTEGER NOT NULL,
            lot_step INTEGER NOT NULL,
            current_quantity INTEGER NOT NULL,
            awaiting_ema_band_touch INTEGER NOT NULL,
            ema_cross_paused INTEGER NOT NULL,
            recovery_review_required INTEGER NOT NULL,
            last_processed_candle_time INTEGER NOT NULL,
            last_mark_price TEXT,
            last_mark_price_epoch INTEGER NOT NULL,
            observation_realized_pnl TEXT NOT NULL,
            real_eligible_realized_pnl TEXT NOT NULL,
            contract_value TEXT NOT NULL,
            tick_size TEXT NOT NULL,
            updated_at_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS market_candles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            open_time_epoch INTEGER NOT NULL,
            open TEXT NOT NULL,
            high TEXT NOT NULL,
            low TEXT NOT NULL,
            close TEXT NOT NULL,
            volume TEXT,
            is_valid_session INTEGER NOT NULL,
            UNIQUE(symbol, open_time_epoch)
        );
        CREATE TABLE IF NOT EXISTS mark_price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            price_epoch INTEGER NOT NULL,
            mark_price TEXT NOT NULL,
            spot_price TEXT,
            UNIQUE(symbol, price_epoch)
        );
        CREATE TABLE IF NOT EXISTS ema_history (
            open_time_epoch INTEGER PRIMARY KEY,
            ema_200_high TEXT NOT NULL,
            ema_200_low TEXT NOT NULL,
            is_crossed INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trading_signals (
            signal_id TEXT PRIMARY KEY,
            candle_time_epoch INTEGER UNIQUE NOT NULL,
            direction TEXT NOT NULL,
            trigger_price TEXT NOT NULL,
            tp_price TEXT NOT NULL,
            sl_price TEXT NOT NULL,
            ema_200_high TEXT NOT NULL,
            ema_200_low TEXT NOT NULL,
            validity_status TEXT NOT NULL,
            approval_status TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trade_proposals (
            proposal_id TEXT PRIMARY KEY,
            signal_id TEXT NOT NULL,
            direction TEXT NOT NULL,
            trigger_price TEXT NOT NULL,
            tp_price TEXT NOT NULL,
            sl_price TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            phase TEXT NOT NULL,
            lot_step INTEGER NOT NULL,
            candle_time_epoch INTEGER NOT NULL,
            ema_200_high TEXT NOT NULL,
            ema_200_low TEXT NOT NULL,
            traded_ref_price TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at_epoch INTEGER NOT NULL,
            decided_at_epoch INTEGER,
            decision_note TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS pending_orders (
            order_id TEXT PRIMARY KEY,
            signal_id TEXT NOT NULL,
            direction TEXT NOT NULL,
            trigger_price TEXT NOT NULL,
            tp_price TEXT NOT NULL,
            sl_price TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            phase TEXT NOT NULL,
            lot_step INTEGER NOT NULL,
            status TEXT NOT NULL,
            supervision_mode TEXT NOT NULL,
            source_candle_time INTEGER NOT NULL,
            last_trailed_candle_time INTEGER NOT NULL,
            trail_count INTEGER NOT NULL DEFAULT 0,
            retry_count INTEGER NOT NULL DEFAULT 0,
            created_at_epoch INTEGER NOT NULL,
            updated_at_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS open_positions (
            position_id TEXT PRIMARY KEY,
            order_id TEXT UNIQUE NOT NULL,
            signal_id TEXT NOT NULL,
            direction TEXT NOT NULL,
            trigger_price TEXT NOT NULL,
            entry_price TEXT NOT NULL,
            tp_price TEXT NOT NULL,
            sl_price TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            contract_value TEXT NOT NULL,
            phase TEXT NOT NULL,
            lot_step INTEGER NOT NULL,
            supervision_mode TEXT NOT NULL,
            opened_at_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS completed_trades (
            trade_id TEXT PRIMARY KEY,
            position_id TEXT UNIQUE NOT NULL,
            direction TEXT NOT NULL,
            trigger_price TEXT NOT NULL,
            entry_price TEXT NOT NULL,
            exit_price TEXT NOT NULL,
            tp_price TEXT NOT NULL,
            sl_price TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            contract_value TEXT NOT NULL,
            gross_pnl TEXT NOT NULL,
            entry_fee TEXT NOT NULL,
            exit_fee TEXT NOT NULL,
            total_fees TEXT NOT NULL,
            funding_fee TEXT NOT NULL,
            net_pnl TEXT NOT NULL,
            exit_reason TEXT NOT NULL,
            shadow_outcome TEXT,
            phase TEXT NOT NULL,
            lot_step INTEGER NOT NULL,
            supervision_mode TEXT NOT NULL,
            opened_at_epoch INTEGER NOT NULL,
            closed_at_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cancelled_signals (
            cancel_id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL,
            direction TEXT NOT NULL,
            trigger_price TEXT NOT NULL,
            reason TEXT NOT NULL,
            phase TEXT NOT NULL,
            lot_step INTEGER NOT NULL,
            candle_time INTEGER NOT NULL,
            timestamp_epoch INTEGER NOT NULL,
            mark_price TEXT,
            ema_200_high TEXT,
            ema_200_low TEXT
        );
        CREATE TABLE IF NOT EXISTS shadow_watch (
            shadow_id TEXT PRIMARY KEY,
            source_position_id TEXT UNIQUE NOT NULL,
            direction TEXT NOT NULL,
            original_trigger_price TEXT NOT NULL,
            original_entry_price TEXT NOT NULL,
            tp_price TEXT NOT NULL,
            sl_price TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            contract_value TEXT NOT NULL,
            phase TEXT NOT NULL,
            lot_step INTEGER NOT NULL,
            saturday_close_epoch INTEGER NOT NULL,
            saturday_close_price TEXT NOT NULL,
            actual_close_net_pnl TEXT NOT NULL,
            status TEXT NOT NULL,
            resolved_at_epoch INTEGER,
            resolved_price TEXT,
            resolution_reason TEXT
        );
        CREATE TABLE IF NOT EXISTS lot_progression (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL,
            previous_phase TEXT NOT NULL,
            new_phase TEXT NOT NULL,
            previous_step INTEGER NOT NULL,
            new_step INTEGER NOT NULL,
            previous_quantity INTEGER NOT NULL,
            new_quantity INTEGER NOT NULL,
            reason TEXT NOT NULL,
            timestamp_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS observation_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL,
            previous_losses INTEGER NOT NULL,
            new_losses INTEGER NOT NULL,
            promoted_to_real INTEGER NOT NULL,
            net_pnl TEXT NOT NULL,
            reason TEXT NOT NULL,
            timestamp_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS trading_events (
            event_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            message TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            timestamp_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS operator_actions (
            action_id TEXT PRIMARY KEY,
            action_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            details_json TEXT NOT NULL,
            timestamp_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS system_health (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            delta_api_ok INTEGER NOT NULL,
            db_ok INTEGER NOT NULL,
            ema_ready INTEGER NOT NULL,
            stale_price_warning INTEGER NOT NULL,
            last_mark_price_epoch INTEGER NOT NULL,
            last_candle_epoch INTEGER NOT NULL,
            session_status TEXT NOT NULL,
            error_message TEXT NOT NULL,
            heartbeat_epoch INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS recovery_events (
            recovery_id TEXT PRIMARY KEY,
            ok INTEGER NOT NULL,
            paused_for_review INTEGER NOT NULL,
            missed_candles_inspected INTEGER NOT NULL,
            saturday_closes_processed INTEGER NOT NULL,
            actions_json TEXT NOT NULL,
            message TEXT NOT NULL,
            timestamp_epoch INTEGER NOT NULL
        );
        """
    )
    conn.commit()


class StdlibGoldBotEngine:
    """Autonomous thread-safe GoldBot Python engine backed by SQLite + stdlib HTTP."""

    def __init__(self, data_dir: Path, shared_secret: str) -> None:
        assert_paper_trading_invariants()
        self.data_dir = data_dir.resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "goldbot.db"
        self.shared_secret = shared_secret
        self.logger = configure_rotating_logger(self.data_dir, "goldbot.stdlib")
        self.lock = threading.RLock()

        conn = self._connect()
        try:
            _init_sqlite_schema(conn)
        finally:
            conn.close()

        self.ema = RollingDualEma200()
        self.machine = GoldBotStrategyMachine(
            state=self._load_state(),
            tick_size=DEFAULT_TICK_SIZE,
            contract_value=DEFAULT_CONTRACT_VALUE,
            taker_fee_rate=SIMULATED_TAKER_FEE_RATE,
        )
        self.running = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._delta_api_ok = False
        self._last_error = ""
        self._last_heartbeat_epoch = int(time.time())
        self._last_evaluated_candle_close = 0
        self._last_saturday_close_handled = 0

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _load_state(self) -> GoldBotState:
        state = GoldBotState()
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM system_state WHERE id = 1").fetchone()
            if row is not None:
                state.supervision_mode = SupervisionMode(row["supervision_mode"])
                state.engine_status = EngineStatus(row["engine_status"])
                state.entries_paused = bool(row["entries_paused"])
                state.cycle_phase = CyclePhase(row["cycle_phase"])
                state.observation_losses = int(row["observation_losses"])
                state.lot_step = int(row["lot_step"])
                state.current_quantity = int(row["current_quantity"])
                state.awaiting_ema_band_touch = bool(row["awaiting_ema_band_touch"])
                state.ema_cross_paused = bool(row["ema_cross_paused"])
                state.recovery_review_required = bool(row["recovery_review_required"])
                state.last_processed_candle_time = int(row["last_processed_candle_time"])
                if row["last_mark_price"] is not None:
                    state.last_mark_price = Decimal(str(row["last_mark_price"]))
                state.last_mark_price_epoch = int(row["last_mark_price_epoch"])
                state.observation_realized_pnl = Decimal(str(row["observation_realized_pnl"]))
                state.real_eligible_realized_pnl = Decimal(str(row["real_eligible_realized_pnl"]))

            pos = conn.execute("SELECT * FROM open_positions LIMIT 1").fetchone()
            if pos is not None:
                state.open_position = OpenPosition(
                    position_id=pos["position_id"],
                    order_id=pos["order_id"],
                    signal_id=pos["signal_id"],
                    direction=Direction(pos["direction"]),
                    trigger_price=Decimal(pos["trigger_price"]),
                    entry_price=Decimal(pos["entry_price"]),
                    tp_price=Decimal(pos["tp_price"]),
                    sl_price=Decimal(pos["sl_price"]),
                    quantity=int(pos["quantity"]),
                    contract_value=Decimal(pos["contract_value"]),
                    phase=CyclePhase(pos["phase"]),
                    lot_step=int(pos["lot_step"]),
                    opened_at_epoch=int(pos["opened_at_epoch"]),
                    supervision_mode=SupervisionMode(pos["supervision_mode"]),
                )

            ord_row = conn.execute(
                "SELECT * FROM pending_orders WHERE status IN ('PENDING_ORDER_SUBMIT', 'PENDING_ENTRY') LIMIT 1"
            ).fetchone()
            if ord_row is not None:
                state.pending_order = PendingOrder(
                    order_id=ord_row["order_id"],
                    signal_id=ord_row["signal_id"],
                    direction=Direction(ord_row["direction"]),
                    trigger_price=Decimal(ord_row["trigger_price"]),
                    tp_price=Decimal(ord_row["tp_price"]),
                    sl_price=Decimal(ord_row["sl_price"]),
                    quantity=int(ord_row["quantity"]),
                    phase=CyclePhase(ord_row["phase"]),
                    lot_step=int(ord_row["lot_step"]),
                    created_at_epoch=int(ord_row["created_at_epoch"]),
                    source_candle_time=int(ord_row["source_candle_time"]),
                    last_trailed_candle_time=int(ord_row["last_trailed_candle_time"]),
                    status=ord_row["status"],
                    supervision_mode=SupervisionMode(ord_row["supervision_mode"]),
                    trail_count=int(ord_row["trail_count"]),
                    retry_count=int(ord_row["retry_count"]),
                )

            sw = conn.execute("SELECT * FROM shadow_watch WHERE status = 'WATCHING' LIMIT 1").fetchone()
            if sw is not None:
                state.shadow_watch = ShadowWatchPlan(
                    shadow_id=sw["shadow_id"],
                    source_position_id=sw["source_position_id"],
                    direction=Direction(sw["direction"]),
                    original_trigger_price=Decimal(sw["original_trigger_price"]),
                    original_entry_price=Decimal(sw["original_entry_price"]),
                    tp_price=Decimal(sw["tp_price"]),
                    sl_price=Decimal(sw["sl_price"]),
                    quantity=int(sw["quantity"]),
                    contract_value=Decimal(sw["contract_value"]),
                    phase=CyclePhase(sw["phase"]),
                    lot_step=int(sw["lot_step"]),
                    saturday_close_epoch=int(sw["saturday_close_epoch"]),
                    saturday_close_price=Decimal(sw["saturday_close_price"]),
                    actual_close_net_pnl=Decimal(sw["actual_close_net_pnl"]),
                    status=sw["status"],
                )

            prop = conn.execute(
                "SELECT * FROM trade_proposals WHERE status = 'AWAITING_APPROVAL' LIMIT 1"
            ).fetchone()
            if prop is not None:
                state.pending_proposal = TradeProposal(
                    proposal_id=prop["proposal_id"],
                    signal_id=prop["signal_id"],
                    direction=Direction(prop["direction"]),
                    trigger_price=Decimal(prop["trigger_price"]),
                    tp_price=Decimal(prop["tp_price"]),
                    sl_price=Decimal(prop["sl_price"]),
                    quantity=int(prop["quantity"]),
                    phase=CyclePhase(prop["phase"]),
                    lot_step=int(prop["lot_step"]),
                    candle_time=int(prop["candle_time_epoch"]),
                    ema_200_high=Decimal(prop["ema_200_high"]),
                    ema_200_low=Decimal(prop["ema_200_low"]),
                    traded_ref_price=Decimal(prop["traded_ref_price"]),
                    created_at_epoch=int(prop["created_at_epoch"]),
                    status=prop["status"],
                )

            for tr in conn.execute("SELECT * FROM completed_trades ORDER BY closed_at_epoch ASC"):
                state.completed_trades.append(
                    CompletedTrade(
                        trade_id=tr["trade_id"],
                        position_id=tr["position_id"],
                        direction=Direction(tr["direction"]),
                        trigger_price=Decimal(tr["trigger_price"]),
                        entry_price=Decimal(tr["entry_price"]),
                        exit_price=Decimal(tr["exit_price"]),
                        tp_price=Decimal(tr["tp_price"]),
                        sl_price=Decimal(tr["sl_price"]),
                        quantity=int(tr["quantity"]),
                        contract_value=Decimal(tr["contract_value"]),
                        gross_pnl=Decimal(tr["gross_pnl"]),
                        entry_fee=Decimal(tr["entry_fee"]),
                        exit_fee=Decimal(tr["exit_fee"]),
                        total_fees=Decimal(tr["total_fees"]),
                        funding_fee=Decimal(tr["funding_fee"]),
                        net_pnl=Decimal(tr["net_pnl"]),
                        exit_reason=tr["exit_reason"],
                        phase=CyclePhase(tr["phase"]),
                        lot_step=int(tr["lot_step"]),
                        supervision_mode=SupervisionMode(tr["supervision_mode"]),
                        opened_at_epoch=int(tr["opened_at_epoch"]),
                        closed_at_epoch=int(tr["closed_at_epoch"]),
                        shadow_outcome=tr["shadow_outcome"],
                    )
                )

            for cr in conn.execute("SELECT * FROM cancelled_signals ORDER BY timestamp_epoch ASC"):
                state.cancelled_records.append(
                    CancelledRecord(
                        cancel_id=cr["cancel_id"],
                        order_id=cr["order_id"],
                        direction=Direction(cr["direction"]),
                        trigger_price=Decimal(cr["trigger_price"]),
                        reason=CancelReason(cr["reason"]),
                        phase=CyclePhase(cr["phase"]),
                        lot_step=int(cr["lot_step"]),
                        candle_time=int(cr["candle_time"]),
                        timestamp_epoch=int(cr["timestamp_epoch"]),
                        mark_price=Decimal(cr["mark_price"]) if cr["mark_price"] is not None else None,
                        ema_200_high=Decimal(cr["ema_200_high"]) if cr["ema_200_high"] is not None else None,
                        ema_200_low=Decimal(cr["ema_200_low"]) if cr["ema_200_low"] is not None else None,
                    )
                )

            for ev in conn.execute("SELECT * FROM trading_events ORDER BY timestamp_epoch ASC LIMIT 500"):
                state.processed_event_ids.add(ev["event_id"])
                state.events.append(
                    StrategyEvent(
                        event_id=ev["event_id"],
                        event_type=ev["event_type"],
                        timestamp_epoch=int(ev["timestamp_epoch"]),
                        message=ev["message"],
                        payload=json.loads(ev["payload_json"] or "{}"),
                    )
                )
        finally:
            conn.close()
        return state

    def _persist_tx(self) -> None:
        st = self.machine.state
        now_epoch = int(time.time())
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                INSERT INTO system_state (
                    id, trading_mode, supervision_mode, engine_status, entries_paused,
                    cycle_phase, observation_losses, lot_step, current_quantity,
                    awaiting_ema_band_touch, ema_cross_paused, recovery_review_required,
                    last_processed_candle_time, last_mark_price, last_mark_price_epoch,
                    observation_realized_pnl, real_eligible_realized_pnl,
                    contract_value, tick_size, updated_at_epoch
                ) VALUES (1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                    trading_mode=excluded.trading_mode,
                    supervision_mode=excluded.supervision_mode,
                    engine_status=excluded.engine_status,
                    entries_paused=excluded.entries_paused,
                    cycle_phase=excluded.cycle_phase,
                    observation_losses=excluded.observation_losses,
                    lot_step=excluded.lot_step,
                    current_quantity=excluded.current_quantity,
                    awaiting_ema_band_touch=excluded.awaiting_ema_band_touch,
                    ema_cross_paused=excluded.ema_cross_paused,
                    recovery_review_required=excluded.recovery_review_required,
                    last_processed_candle_time=excluded.last_processed_candle_time,
                    last_mark_price=excluded.last_mark_price,
                    last_mark_price_epoch=excluded.last_mark_price_epoch,
                    observation_realized_pnl=excluded.observation_realized_pnl,
                    real_eligible_realized_pnl=excluded.real_eligible_realized_pnl,
                    contract_value=excluded.contract_value,
                    tick_size=excluded.tick_size,
                    updated_at_epoch=excluded.updated_at_epoch
                """,
                (
                    TRADING_MODE,
                    st.supervision_mode.value,
                    st.engine_status.value,
                    int(st.entries_paused),
                    st.cycle_phase.value,
                    st.observation_losses,
                    st.lot_step,
                    st.current_quantity,
                    int(st.awaiting_ema_band_touch),
                    int(st.ema_cross_paused),
                    int(st.recovery_review_required),
                    st.last_processed_candle_time,
                    str(st.last_mark_price) if st.last_mark_price is not None else None,
                    st.last_mark_price_epoch,
                    str(st.observation_realized_pnl),
                    str(st.real_eligible_realized_pnl),
                    str(self.machine.contract_value),
                    str(self.machine.tick_size),
                    now_epoch,
                ),
            )

            conn.execute("DELETE FROM open_positions")
            if st.open_position is not None:
                p = st.open_position
                conn.execute(
                    """
                    INSERT INTO open_positions (
                        position_id, order_id, signal_id, direction, trigger_price,
                        entry_price, tp_price, sl_price, quantity, contract_value,
                        phase, lot_step, supervision_mode, opened_at_epoch
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        p.position_id, p.order_id, p.signal_id, p.direction.value,
                        str(p.trigger_price), str(p.entry_price), str(p.tp_price),
                        str(p.sl_price), p.quantity, str(p.contract_value),
                        p.phase.value, p.lot_step, p.supervision_mode.value, p.opened_at_epoch,
                    ),
                )

            if st.pending_order is not None:
                o = st.pending_order
                conn.execute(
                    """
                    INSERT INTO pending_orders (
                        order_id, signal_id, direction, trigger_price, tp_price, sl_price,
                        quantity, phase, lot_step, status, supervision_mode,
                        source_candle_time, last_trailed_candle_time, trail_count, retry_count,
                        created_at_epoch, updated_at_epoch
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(order_id) DO UPDATE SET
                        trigger_price=excluded.trigger_price,
                        tp_price=excluded.tp_price,
                        sl_price=excluded.sl_price,
                        status=excluded.status,
                        last_trailed_candle_time=excluded.last_trailed_candle_time,
                        trail_count=excluded.trail_count,
                        retry_count=excluded.retry_count,
                        updated_at_epoch=excluded.updated_at_epoch
                    """,
                    (
                        o.order_id, o.signal_id, o.direction.value, str(o.trigger_price),
                        str(o.tp_price), str(o.sl_price), o.quantity, o.phase.value,
                        o.lot_step, o.status, o.supervision_mode.value,
                        o.source_candle_time, o.last_trailed_candle_time,
                        o.trail_count, o.retry_count, o.created_at_epoch, now_epoch,
                    ),
                )
            else:
                conn.execute("UPDATE pending_orders SET status='CLOSED' WHERE status IN ('PENDING_ORDER_SUBMIT', 'PENDING_ENTRY')")

            if st.pending_proposal is not None:
                pr = st.pending_proposal
                conn.execute(
                    """
                    INSERT INTO trade_proposals (
                        proposal_id, signal_id, direction, trigger_price, tp_price, sl_price,
                        quantity, phase, lot_step, candle_time_epoch, ema_200_high, ema_200_low,
                        traded_ref_price, status, created_at_epoch, decided_at_epoch, decision_note
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(proposal_id) DO UPDATE SET
                        status=excluded.status,
                        decided_at_epoch=excluded.decided_at_epoch,
                        decision_note=excluded.decision_note
                    """,
                    (
                        pr.proposal_id, pr.signal_id, pr.direction.value, str(pr.trigger_price),
                        str(pr.tp_price), str(pr.sl_price), pr.quantity, pr.phase.value,
                        pr.lot_step, pr.candle_time, str(pr.ema_200_high), str(pr.ema_200_low),
                        str(pr.traded_ref_price), pr.status, pr.created_at_epoch,
                        pr.decided_at_epoch, pr.decision_note,
                    ),
                )

            if st.shadow_watch is not None:
                sw = st.shadow_watch
                conn.execute(
                    """
                    INSERT INTO shadow_watch (
                        shadow_id, source_position_id, direction, original_trigger_price,
                        original_entry_price, tp_price, sl_price, quantity, contract_value,
                        phase, lot_step, saturday_close_epoch, saturday_close_price,
                        actual_close_net_pnl, status, resolved_at_epoch, resolved_price, resolution_reason
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(shadow_id) DO UPDATE SET
                        status=excluded.status,
                        resolved_at_epoch=excluded.resolved_at_epoch,
                        resolved_price=excluded.resolved_price,
                        resolution_reason=excluded.resolution_reason
                    """,
                    (
                        sw.shadow_id, sw.source_position_id, sw.direction.value,
                        str(sw.original_trigger_price), str(sw.original_entry_price),
                        str(sw.tp_price), str(sw.sl_price), sw.quantity, str(sw.contract_value),
                        sw.phase.value, sw.lot_step, sw.saturday_close_epoch,
                        str(sw.saturday_close_price), str(sw.actual_close_net_pnl),
                        sw.status, sw.resolved_at_epoch,
                        str(sw.resolved_price) if sw.resolved_price is not None else None,
                        sw.resolution_reason,
                    ),
                )

            for t in st.completed_trades:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO completed_trades (
                        trade_id, position_id, direction, trigger_price, entry_price, exit_price,
                        tp_price, sl_price, quantity, contract_value, gross_pnl, entry_fee,
                        exit_fee, total_fees, funding_fee, net_pnl, exit_reason, shadow_outcome,
                        phase, lot_step, supervision_mode, opened_at_epoch, closed_at_epoch
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        t.trade_id, t.position_id, t.direction.value, str(t.trigger_price),
                        str(t.entry_price), str(t.exit_price), str(t.tp_price), str(t.sl_price),
                        t.quantity, str(t.contract_value), str(t.gross_pnl), str(t.entry_fee),
                        str(t.exit_fee), str(t.total_fees), str(t.funding_fee), str(t.net_pnl),
                        t.exit_reason, t.shadow_outcome, t.phase.value, t.lot_step,
                        t.supervision_mode.value, t.opened_at_epoch, t.closed_at_epoch,
                    ),
                )

            for c in st.cancelled_records:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO cancelled_signals (
                        cancel_id, order_id, direction, trigger_price, reason, phase, lot_step,
                        candle_time, timestamp_epoch, mark_price, ema_200_high, ema_200_low
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        c.cancel_id, c.order_id, c.direction.value, str(c.trigger_price),
                        c.reason.value, c.phase.value, c.lot_step, c.candle_time,
                        c.timestamp_epoch,
                        str(c.mark_price) if c.mark_price is not None else None,
                        str(c.ema_200_high) if c.ema_200_high is not None else None,
                        str(c.ema_200_low) if c.ema_200_low is not None else None,
                    ),
                )

            for ev in st.events[-100:]:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO trading_events (
                        event_id, event_type, message, payload_json, timestamp_epoch
                    ) VALUES (?,?,?,?,?)
                    """,
                    (ev.event_id, ev.event_type, ev.message, json.dumps(ev.payload), ev.timestamp_epoch),
                )

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        sync_state_snapshots(self.data_dir, st)

    def _record_operator_action(self, action_type: str, actor: str, details: dict[str, Any]) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO operator_actions (action_id, action_type, actor, details_json, timestamp_epoch) VALUES (?,?,?,?,?)",
                (f"op_{uuid.uuid4().hex[:12]}", action_type, actor, json.dumps(details), int(time.time())),
            )
            conn.commit()
        finally:
            conn.close()

    def _record_health(self, session_status: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO system_health (
                    delta_api_ok, db_ok, ema_ready, stale_price_warning,
                    last_mark_price_epoch, last_candle_epoch, session_status,
                    error_message, heartbeat_epoch
                ) VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    int(self._delta_api_ok),
                    1,
                    int(self.ema.is_ready),
                    int(self.machine.state.stale_price_warning),
                    self.machine.state.last_mark_price_epoch,
                    self.machine.state.last_processed_candle_time,
                    session_status,
                    self._last_error,
                    self._last_heartbeat_epoch,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _fetch_candles(self, symbol: str, start_epoch: int, end_epoch: int) -> list[Candle]:
        payload = _delta_get_json(
            "/history/candles",
            {"resolution": "5m", "symbol": symbol, "start": start_epoch, "end": end_epoch},
        )
        rows = payload.get("result") or []
        out: list[Candle] = []
        for row in rows:
            ts = int(row["time"])
            if ts % TIMEFRAME_SECONDS != 0:
                continue
            out.append(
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
        out.sort(key=lambda c: c.time)
        return out

    def _bootstrap(self) -> None:
        now_epoch = int(time.time())
        try:
            meta = _delta_get_json(f"/products/{TRADED_SYMBOL}")["result"]
            with self.lock:
                self.machine.contract_value = Decimal(str(meta["contract_value"]))
                self.machine.tick_size = Decimal(str(meta["tick_size"]))
                self._delta_api_ok = True
                self._last_error = ""

            # Paginate backwards to collect >= 2,000 valid closed session candles
            collected: dict[int, Candle] = {}
            valid_count = 0
            cursor_end = (now_epoch // TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS - TIMEFRAME_SECONDS
            for _ in range(10):
                cursor_start = cursor_end - (1000 * TIMEFRAME_SECONDS)
                batch = self._fetch_candles(MARK_SYMBOL, cursor_start, cursor_end)
                if not batch:
                    break
                for c in batch:
                    if c.time <= cursor_end and c.time not in collected:
                        collected[c.time] = c
                        if is_valid_session_candle(c.time):
                            valid_count += 1
                if valid_count >= EMA_WARMUP_CANDLES:
                    break
                cursor_end = min(c.time for c in batch) - TIMEFRAME_SECONDS

            warmup_candles = sorted(collected.values(), key=lambda c: c.time)
            with self.lock:
                self.ema.warmup(warmup_candles)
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
                    conn = self._connect()
                    try:
                        conn.execute(
                            """
                            INSERT INTO recovery_events (
                                recovery_id, ok, paused_for_review, missed_candles_inspected,
                                saturday_closes_processed, actions_json, message, timestamp_epoch
                            ) VALUES (?,?,?,?,?,?,?,?)
                            """,
                            (
                                f"rec_{uuid.uuid4().hex[:12]}",
                                int(report.ok),
                                int(report.paused_for_review),
                                report.missed_candles_inspected,
                                report.saturday_closes_processed,
                                json.dumps(report.actions),
                                report.message,
                                now_epoch,
                            ),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                self._persist_tx()

            self.logger.info(
                "Bootstrap complete: contract_value=%s tick_size=%s ema_valid_bars=%d",
                self.machine.contract_value,
                self.machine.tick_size,
                self.ema.valid_candle_count,
            )
        except Exception as exc:
            with self.lock:
                self._delta_api_ok = False
                self._last_error = str(exc)
            self.logger.exception("Bootstrap error: %s", exc)

    def _run_loop(self) -> None:
        self._bootstrap()
        while not self._stop_event.is_set():
            now_epoch = int(time.time())
            session_info = classify_session(utc_from_epoch(now_epoch))
            try:
                ticker_res = _delta_get_json(f"/tickers/{TRADED_SYMBOL}")["result"]
                raw_ts = int(ticker_res.get("timestamp") or 0)
                price_epoch = raw_ts // 1_000_000 if raw_ts > 10_000_000_000 else (raw_ts or now_epoch)
                mark_price = Decimal(str(ticker_res["mark_price"]))
                spot_price = str(ticker_res["spot_price"]) if ticker_res.get("spot_price") is not None else None

                conn = self._connect()
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO mark_price_history (symbol, price_epoch, mark_price, spot_price) VALUES (?,?,?,?)",
                        (TRADED_SYMBOL, price_epoch, str(mark_price), spot_price),
                    )
                    conn.commit()
                finally:
                    conn.close()

                with self.lock:
                    self._last_heartbeat_epoch = now_epoch
                    self._delta_api_ok = True
                    self._last_error = ""

                    if session_info.status == SessionStatus.WEEKEND_CLOSED and session_info.is_saturday_close_minute:
                        sat_bucket = (now_epoch // TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS
                        if sat_bucket != self._last_saturday_close_handled:
                            self._last_saturday_close_handled = sat_bucket
                            self.machine.on_saturday_close(sat_bucket, mark_price)

                    self.machine.on_mark_price(mark_price, price_epoch, now_epoch)

                # Evaluate closed 5m candle +5s after close
                current_bucket = (now_epoch // TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS
                last_closed_open = current_bucket - TIMEFRAME_SECONDS
                if (now_epoch - current_bucket) >= CANDLE_CLOSE_DELAY_SECONDS and last_closed_open > self._last_evaluated_candle_close:
                    start = last_closed_open - (6 * TIMEFRAME_SECONDS)
                    end = last_closed_open + TIMEFRAME_SECONDS - 1
                    mark_list = [c for c in self._fetch_candles(MARK_SYMBOL, start, end) if c.time <= last_closed_open]
                    traded_list = [c for c in self._fetch_candles(TRADED_SYMBOL, start, end) if c.time <= last_closed_open]
                    pairs = match_candle_pairs(mark_list, traded_list)
                    with self.lock:
                        self._last_evaluated_candle_close = last_closed_open
                        for ts in sorted(pairs.keys()):
                            pair = pairs[ts]
                            snap = self.ema.update(pair.mark, filter_session=True)
                            if snap is None:
                                continue
                            self.machine.on_closed_candle(pair, snap, mark_price, price_epoch, now_epoch)

                with self.lock:
                    self._persist_tx()
                    self._record_health(session_info.status.value)
            except Exception as exc:
                with self.lock:
                    self._last_heartbeat_epoch = now_epoch
                    self._delta_api_ok = False
                    self._last_error = str(exc)
                    self._record_health(session_info.status.value)
                self.logger.exception("Loop error: %s", exc)

            self._stop_event.wait(MARK_POLL_INTERVAL_SECONDS)

    def start(self) -> None:
        with self.lock:
            if self.running:
                return
            self.running = True
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_loop, name="goldbot-python-loop", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self.running = False
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None

    def get_snapshot(self) -> dict[str, Any]:
        with self.lock:
            st = self.machine.state
            latest_ema = self.ema.latest
            return {
                "engine_connected": True,
                "engine_running": self.running,
                "engine_runtime": "python-stdlib-sqlite",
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

    def get_journal(self) -> dict[str, Any]:
        with self.lock:
            st = self.machine.state
            return {
                "completed_trades": [t.__dict__ for t in st.completed_trades],
                "cancelled_records": [c.__dict__ for c in st.cancelled_records],
                "events": [e.__dict__ for e in st.events[-200:]],
            }


def _make_handler(engine: StdlibGoldBotEngine) -> type[BaseHTTPRequestHandler]:
    class GoldBotRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # Keep stdout clean; engine logs rotate in data/gold_bot.log

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, default=_json_default).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _require_auth(self) -> bool:
            token = self.headers.get("X-Engine-Token", "")
            if not token or not hmac.compare_digest(token, engine.shared_secret):
                self._send_json(401, {"detail": "Invalid or missing X-Engine-Token header."})
                return False
            return True

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            body = self.rfile.read(min(length, 65536))
            parsed = json.loads(body.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/health":
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "trading_mode": TRADING_MODE,
                        "runtime": "python-stdlib-sqlite",
                        "running": engine.running,
                        "heartbeat_epoch": engine._last_heartbeat_epoch,
                    },
                )
                return

            if not self._require_auth():
                return

            if parsed.path == "/api/v1/state":
                self._send_json(200, engine.get_snapshot())
            elif parsed.path == "/api/v1/journal":
                self._send_json(200, engine.get_journal())
            else:
                self._send_json(404, {"detail": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._require_auth():
                return
            parsed = urllib.parse.urlparse(self.path)
            body = self._read_json()
            now_epoch = int(time.time())

            if parsed.path == "/api/v1/engine/start":
                engine.start()
                engine._record_operator_action("START_ENGINE", str(body.get("actor", "operator")), {})
                self._send_json(200, engine.get_snapshot())
                return

            if parsed.path == "/api/v1/engine/pause":
                reason = str(body.get("reason", "Operator paused new entries"))
                actor = str(body.get("actor", "operator"))
                with engine.lock:
                    engine.machine.pause_new_entries(now_epoch, reason)
                    engine._persist_tx()
                engine._record_operator_action("PAUSE_NEW_ENTRIES", actor, {"reason": reason})
                self._send_json(200, engine.get_snapshot())
                return

            if parsed.path == "/api/v1/engine/resume":
                with engine.lock:
                    engine.machine.resume_new_entries(now_epoch)
                    engine._persist_tx()
                engine._record_operator_action("RESUME_NEW_ENTRIES", str(body.get("actor", "operator")), {})
                self._send_json(200, engine.get_snapshot())
                return

            if parsed.path == "/api/v1/engine/mode":
                raw_mode = str(body.get("mode", "")).upper()
                try:
                    mode = SupervisionMode(raw_mode)
                except ValueError:
                    self._send_json(400, {"detail": f"Invalid supervision mode: {raw_mode}"})
                    return
                with engine.lock:
                    engine.machine.set_supervision_mode(mode, now_epoch)
                    engine._persist_tx()
                engine._record_operator_action("CHANGE_MODE", str(body.get("actor", "operator")), {"mode": mode.value})
                self._send_json(200, engine.get_snapshot())
                return

            if parsed.path == "/api/v1/proposals/approve":
                pid = str(body.get("proposal_id", ""))
                with engine.lock:
                    ok, msg = engine.machine.approve_proposal(
                        pid,
                        engine.machine.state.last_mark_price,
                        engine.machine.state.last_mark_price_epoch,
                        now_epoch,
                        engine.ema.latest,
                    )
                    engine._persist_tx()
                engine._record_operator_action("APPROVE_PROPOSAL", str(body.get("actor", "operator")), {"proposal_id": pid, "ok": ok, "msg": msg})
                self._send_json(200 if ok else 409, {"ok": ok, "message": msg, "state": engine.get_snapshot()})
                return

            if parsed.path == "/api/v1/proposals/reject":
                pid = str(body.get("proposal_id", ""))
                note = str(body.get("note", "Rejected by operator"))
                with engine.lock:
                    ok, msg = engine.machine.reject_proposal(pid, now_epoch, note)
                    engine._persist_tx()
                engine._record_operator_action("REJECT_PROPOSAL", str(body.get("actor", "operator")), {"proposal_id": pid, "ok": ok, "note": note})
                self._send_json(200 if ok else 404, {"ok": ok, "message": msg, "state": engine.get_snapshot()})
                return

            if parsed.path == "/api/v1/exports/generate":
                export_dir = engine.data_dir / "exports"
                with engine.lock:
                    csvs = generate_csv_reports(export_dir, engine.machine.state.completed_trades, engine.machine.state.cancelled_records)
                    html_path = generate_html_journal_report(export_dir, engine.machine.state.completed_trades, engine.machine.state.cancelled_records)
                self._send_json(
                    200,
                    {
                        "real_trades_csv": str(csvs["real_trades_csv"]),
                        "observation_trades_csv": str(csvs["observation_trades_csv"]),
                        "cancelled_signals_csv": str(csvs["cancelled_signals_csv"]),
                        "html_dashboard": str(html_path),
                    },
                )
                return

            if parsed.path == "/api/v1/exports/google-sheet":
                self._send_json(
                    200,
                    {
                        "synced": False,
                        "sheet_name": os.getenv("GOOGLE_SHEET_NAME", "200EMA PIPELINE"),
                        "reason": "Google Sheets sync requires the FastAPI production service with GOOGLE_SHEET_ID and GOOGLE_SERVICE_ACCOUNT_JSON configured.",
                    },
                )
                return

            self._send_json(404, {"detail": "Not found"})

    return GoldBotRequestHandler


def main() -> None:
    assert_paper_trading_invariants()
    shared_secret = os.getenv("ENGINE_SHARED_SECRET", "")
    if not shared_secret:
        print("FATAL: ENGINE_SHARED_SECRET must be set.", file=sys.stderr)
        sys.exit(2)

    host = "127.0.0.1"
    port = int(os.getenv("PYTHON_ENGINE_PORT", "8000"))
    data_dir = Path(os.getenv("GOLDBOT_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data")))

    engine = StdlibGoldBotEngine(data_dir=data_dir, shared_secret=shared_secret)
    engine.start()

    server = ThreadingHTTPServer((host, port), _make_handler(engine))
    print(f"[GoldBot Python Engine] Listening on http://{host}:{port} (PAPER_ONLY, SQLite: {engine.db_path})", flush=True)

    def _shutdown(_signum: int, _frame: Any) -> None:
        engine.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        server.serve_forever()
    finally:
        engine.stop()
        server.server_close()


if __name__ == "__main__":
    main()
