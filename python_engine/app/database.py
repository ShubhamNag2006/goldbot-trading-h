"""SQLAlchemy ORM database schema for all 16 authoritative GoldBot tables.

Supports SQLite for local development and PostgreSQL for production deployment.
Uses transactional state updates and unique event identifiers for idempotency.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Generator

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# 1. system_state
class SystemStateRow(Base):
    __tablename__ = "system_state"

    id = Column(Integer, primary_key=True, default=1)
    trading_mode = Column(String(24), nullable=False, default="PAPER_ONLY")
    supervision_mode = Column(String(24), nullable=False, default="AUTOMATIC")
    engine_status = Column(String(40), nullable=False, default="IDLE")
    entries_paused = Column(Boolean, nullable=False, default=False)
    cycle_phase = Column(String(24), nullable=False, default="OBSERVATION")
    observation_losses = Column(Integer, nullable=False, default=0)
    lot_step = Column(Integer, nullable=False, default=0)
    current_quantity = Column(Integer, nullable=False, default=100)
    awaiting_ema_band_touch = Column(Boolean, nullable=False, default=False)
    ema_cross_paused = Column(Boolean, nullable=False, default=False)
    recovery_review_required = Column(Boolean, nullable=False, default=False)
    last_processed_candle_time = Column(Integer, nullable=False, default=0)
    last_mark_price = Column(Numeric(18, 8), nullable=True)
    last_mark_price_epoch = Column(Integer, nullable=False, default=0)
    observation_realized_pnl = Column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    real_eligible_realized_pnl = Column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    contract_value = Column(Numeric(18, 8), nullable=False, default=Decimal("0.001"))
    tick_size = Column(Numeric(18, 8), nullable=False, default=Decimal("0.01"))
    updated_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)


# 2. market_candles
class MarketCandleRow(Base):
    __tablename__ = "market_candles"
    __table_args__ = (UniqueConstraint("symbol", "open_time_epoch", name="uq_candle_symbol_time"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(32), nullable=False, index=True)  # "MARK:XAUTUSD" or "XAUTUSD"
    open_time_epoch = Column(Integer, nullable=False, index=True)
    open = Column(Numeric(18, 8), nullable=False)
    high = Column(Numeric(18, 8), nullable=False)
    low = Column(Numeric(18, 8), nullable=False)
    close = Column(Numeric(18, 8), nullable=False)
    volume = Column(Numeric(20, 6), nullable=True)
    is_valid_session = Column(Boolean, nullable=False, default=True)
    ingested_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


# 3. mark_price_history
class MarkPriceHistoryRow(Base):
    __tablename__ = "mark_price_history"
    __table_args__ = (UniqueConstraint("symbol", "price_epoch", name="uq_mark_price_epoch"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(32), nullable=False, default="XAUTUSD")
    price_epoch = Column(Integer, nullable=False, index=True)
    mark_price = Column(Numeric(18, 8), nullable=False)
    spot_price = Column(Numeric(18, 8), nullable=True)
    source = Column(String(32), nullable=False, default="DELTA_PUBLIC_TICKER")
    recorded_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


# 4. ema_history
class EmaHistoryRow(Base):
    __tablename__ = "ema_history"

    open_time_epoch = Column(Integer, primary_key=True)
    ema_200_high = Column(Numeric(18, 8), nullable=False)
    ema_200_low = Column(Numeric(18, 8), nullable=False)
    is_crossed = Column(Boolean, nullable=False, default=False)
    computed_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


# 5. trading_signals
class TradingSignalRow(Base):
    __tablename__ = "trading_signals"

    signal_id = Column(String(64), primary_key=True)
    candle_time_epoch = Column(Integer, nullable=False, unique=True)
    direction = Column(String(8), nullable=False)
    mark_open = Column(Numeric(18, 8), nullable=False)
    mark_high = Column(Numeric(18, 8), nullable=False)
    mark_low = Column(Numeric(18, 8), nullable=False)
    mark_close = Column(Numeric(18, 8), nullable=False)
    traded_ref_price = Column(Numeric(18, 8), nullable=False)
    ema_200_high = Column(Numeric(18, 8), nullable=False)
    ema_200_low = Column(Numeric(18, 8), nullable=False)
    trigger_price = Column(Numeric(18, 8), nullable=False)
    tp_price = Column(Numeric(18, 8), nullable=False)
    sl_price = Column(Numeric(18, 8), nullable=False)
    validity_status = Column(String(32), nullable=False)
    approval_status = Column(String(32), nullable=False)
    supervision_mode = Column(String(24), nullable=False)
    detected_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


# 6. trade_proposals
class TradeProposalRow(Base):
    __tablename__ = "trade_proposals"

    proposal_id = Column(String(64), primary_key=True)
    signal_id = Column(String(64), nullable=False, index=True)
    direction = Column(String(8), nullable=False)
    trigger_price = Column(Numeric(18, 8), nullable=False)
    tp_price = Column(Numeric(18, 8), nullable=False)
    sl_price = Column(Numeric(18, 8), nullable=False)
    quantity = Column(Integer, nullable=False)
    phase = Column(String(24), nullable=False)
    lot_step = Column(Integer, nullable=False)
    candle_time_epoch = Column(Integer, nullable=False)
    status = Column(String(32), nullable=False, default="AWAITING_APPROVAL")
    created_at_epoch = Column(Integer, nullable=False)
    decided_at_epoch = Column(Integer, nullable=True)
    decision_note = Column(Text, nullable=False, default="")


# 7. pending_orders
class PendingOrderRow(Base):
    __tablename__ = "pending_orders"

    order_id = Column(String(64), primary_key=True)
    signal_id = Column(String(64), nullable=False, index=True)
    direction = Column(String(8), nullable=False)
    trigger_price = Column(Numeric(18, 8), nullable=False)
    tp_price = Column(Numeric(18, 8), nullable=False)
    sl_price = Column(Numeric(18, 8), nullable=False)
    quantity = Column(Integer, nullable=False)
    phase = Column(String(24), nullable=False)
    lot_step = Column(Integer, nullable=False)
    status = Column(String(32), nullable=False)
    cancel_reason = Column(String(48), nullable=True)
    supervision_mode = Column(String(24), nullable=False)
    source_candle_time = Column(Integer, nullable=False)
    last_trailed_candle_time = Column(Integer, nullable=False)
    trail_count = Column(Integer, nullable=False, default=0)
    retry_count = Column(Integer, nullable=False, default=0)
    created_at_epoch = Column(Integer, nullable=False)
    updated_at_epoch = Column(Integer, nullable=False)


# 8. open_positions
class OpenPositionRow(Base):
    __tablename__ = "open_positions"

    position_id = Column(String(64), primary_key=True)
    order_id = Column(String(64), nullable=False, unique=True)
    signal_id = Column(String(64), nullable=False)
    direction = Column(String(8), nullable=False)
    trigger_price = Column(Numeric(18, 8), nullable=False)
    entry_price = Column(Numeric(18, 8), nullable=False)
    tp_price = Column(Numeric(18, 8), nullable=False)
    sl_price = Column(Numeric(18, 8), nullable=False)
    quantity = Column(Integer, nullable=False)
    contract_value = Column(Numeric(18, 8), nullable=False)
    phase = Column(String(24), nullable=False)
    lot_step = Column(Integer, nullable=False)
    supervision_mode = Column(String(24), nullable=False)
    opened_at_epoch = Column(Integer, nullable=False)


# 9. completed_trades
class CompletedTradeRow(Base):
    __tablename__ = "completed_trades"

    trade_id = Column(String(64), primary_key=True)
    position_id = Column(String(64), nullable=False, unique=True)
    direction = Column(String(8), nullable=False)
    trigger_price = Column(Numeric(18, 8), nullable=False)
    entry_price = Column(Numeric(18, 8), nullable=False)
    exit_price = Column(Numeric(18, 8), nullable=False)
    tp_price = Column(Numeric(18, 8), nullable=False)
    sl_price = Column(Numeric(18, 8), nullable=False)
    quantity = Column(Integer, nullable=False)
    contract_value = Column(Numeric(18, 8), nullable=False)
    gross_pnl = Column(Numeric(18, 6), nullable=False)
    entry_fee = Column(Numeric(18, 6), nullable=False)
    exit_fee = Column(Numeric(18, 6), nullable=False)
    total_fees = Column(Numeric(18, 6), nullable=False)
    funding_fee = Column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    net_pnl = Column(Numeric(18, 6), nullable=False)
    exit_reason = Column(String(48), nullable=False)
    shadow_outcome = Column(String(32), nullable=True)
    phase = Column(String(24), nullable=False, index=True)
    lot_step = Column(Integer, nullable=False)
    supervision_mode = Column(String(24), nullable=False)
    opened_at_epoch = Column(Integer, nullable=False)
    closed_at_epoch = Column(Integer, nullable=False, index=True)


# 10. shadow_watch
class ShadowWatchRow(Base):
    __tablename__ = "shadow_watch"

    shadow_id = Column(String(64), primary_key=True)
    source_position_id = Column(String(64), nullable=False, unique=True)
    direction = Column(String(8), nullable=False)
    original_trigger_price = Column(Numeric(18, 8), nullable=False)
    original_entry_price = Column(Numeric(18, 8), nullable=False)
    tp_price = Column(Numeric(18, 8), nullable=False)
    sl_price = Column(Numeric(18, 8), nullable=False)
    quantity = Column(Integer, nullable=False)
    contract_value = Column(Numeric(18, 8), nullable=False)
    phase = Column(String(24), nullable=False)
    lot_step = Column(Integer, nullable=False)
    saturday_close_epoch = Column(Integer, nullable=False)
    saturday_close_price = Column(Numeric(18, 8), nullable=False)
    actual_close_net_pnl = Column(Numeric(18, 6), nullable=False)
    status = Column(String(24), nullable=False, default="WATCHING")
    resolved_at_epoch = Column(Integer, nullable=True)
    resolved_price = Column(Numeric(18, 8), nullable=True)
    resolution_reason = Column(String(16), nullable=True)


# 11. lot_progression
class LotProgressionRow(Base):
    __tablename__ = "lot_progression"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(96), nullable=False, unique=True)
    previous_phase = Column(String(24), nullable=False)
    new_phase = Column(String(24), nullable=False)
    previous_step = Column(Integer, nullable=False)
    new_step = Column(Integer, nullable=False)
    previous_quantity = Column(Integer, nullable=False)
    new_quantity = Column(Integer, nullable=False)
    reason = Column(String(128), nullable=False)
    timestamp_epoch = Column(Integer, nullable=False, index=True)


# 12. observation_history
class ObservationHistoryRow(Base):
    __tablename__ = "observation_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(96), nullable=False, unique=True)
    previous_losses = Column(Integer, nullable=False)
    new_losses = Column(Integer, nullable=False)
    promoted_to_real = Column(Boolean, nullable=False, default=False)
    net_pnl = Column(Numeric(18, 6), nullable=False, default=Decimal("0"))
    reason = Column(String(128), nullable=False)
    timestamp_epoch = Column(Integer, nullable=False, index=True)


# 13. trading_events
class TradingEventRow(Base):
    __tablename__ = "trading_events"

    event_id = Column(String(96), primary_key=True)
    event_type = Column(String(64), nullable=False, index=True)
    message = Column(Text, nullable=False)
    payload_json = Column(Text, nullable=False, default="{}")
    timestamp_epoch = Column(Integer, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


# 14. operator_actions
class OperatorActionRow(Base):
    __tablename__ = "operator_actions"

    action_id = Column(String(96), primary_key=True)
    action_type = Column(String(64), nullable=False, index=True)
    actor = Column(String(64), nullable=False, default="operator")
    details_json = Column(Text, nullable=False, default="{}")
    timestamp_epoch = Column(Integer, nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)


# 15. system_health
class SystemHealthRow(Base):
    __tablename__ = "system_health"

    id = Column(Integer, primary_key=True, autoincrement=True)
    delta_api_ok = Column(Boolean, nullable=False, default=False)
    db_ok = Column(Boolean, nullable=False, default=True)
    ema_ready = Column(Boolean, nullable=False, default=False)
    stale_price_warning = Column(Boolean, nullable=False, default=False)
    last_mark_price_epoch = Column(Integer, nullable=False, default=0)
    last_candle_epoch = Column(Integer, nullable=False, default=0)
    session_status = Column(String(32), nullable=False)
    error_message = Column(Text, nullable=False, default="")
    heartbeat_epoch = Column(Integer, nullable=False, index=True)


# 16. recovery_events
class RecoveryEventRow(Base):
    __tablename__ = "recovery_events"

    recovery_id = Column(String(96), primary_key=True)
    ok = Column(Boolean, nullable=False)
    paused_for_review = Column(Boolean, nullable=False)
    missed_candles_inspected = Column(Integer, nullable=False, default=0)
    saturday_closes_processed = Column(Integer, nullable=False, default=0)
    actions_json = Column(Text, nullable=False, default="[]")
    message = Column(Text, nullable=False)
    timestamp_epoch = Column(Integer, nullable=False, index=True)


def create_db_session_factory(database_url: str) -> tuple[object, sessionmaker[Session]]:
    """Create SQLAlchemy engine & transactional session factory for SQLite or PostgreSQL."""
    is_sqlite = database_url.startswith("sqlite:")
    connect_args = {"check_same_thread": False} if is_sqlite else {}
    engine = create_engine(database_url, connect_args=connect_args, pool_pre_ping=True, future=True)

    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn: object, _record: object) -> None:
            cursor = dbapi_conn.cursor()  # type: ignore[attr-defined]
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=FULL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)
    return engine, factory


def get_session(factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
