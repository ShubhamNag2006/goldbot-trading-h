"""Atomic JSON snapshots and rotating file logging for GoldBot durability."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from enum import Enum
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from .models_domain import GoldBotState


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, set):
        return sorted(obj)
    if is_dataclass(obj):
        return asdict(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def atomic_write_json(target_path: Path, payload: Any) -> None:
    """Write JSON atomically via temp file + fsync + os.replace."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target_path.name}.", dir=str(target_path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, default=_json_default)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def sync_state_snapshots(data_dir: Path, state: GoldBotState) -> None:
    """Persist synchronized recovery snapshots alongside the authoritative SQL database."""
    state_payload = {
        "trading_mode": "PAPER_ONLY",
        "supervision_mode": state.supervision_mode.value,
        "engine_status": state.engine_status.value,
        "entries_paused": state.entries_paused,
        "cycle_phase": state.cycle_phase.value,
        "observation_losses": state.observation_losses,
        "lot_step": state.lot_step,
        "current_quantity": state.current_quantity,
        "awaiting_ema_band_touch": state.awaiting_ema_band_touch,
        "ema_cross_paused": state.ema_cross_paused,
        "recovery_review_required": state.recovery_review_required,
        "stale_price_warning": state.stale_price_warning,
        "last_processed_candle_time": state.last_processed_candle_time,
        "last_mark_price": str(state.last_mark_price) if state.last_mark_price is not None else None,
        "last_mark_price_epoch": state.last_mark_price_epoch,
        "observation_realized_pnl": str(state.observation_realized_pnl),
        "real_eligible_realized_pnl": str(state.real_eligible_realized_pnl),
        "pending_order": state.pending_order,
        "pending_proposal": state.pending_proposal,
        "open_position": state.open_position,
        "shadow_watch": state.shadow_watch,
    }
    journal_payload = {
        "completed_trades": state.completed_trades,
        "cancelled_records": state.cancelled_records,
        "events": state.events[-500:],
    }
    atomic_write_json(data_dir / "gold_paper_state.json", state_payload)
    atomic_write_json(data_dir / "gold_paper_journal.json", journal_payload)


def configure_rotating_logger(data_dir: Path, name: str = "goldbot") -> logging.Logger:
    """Configure rotating log file at data/gold_bot.log."""
    data_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    handler = RotatingFileHandler(
        data_dir / "gold_bot.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    formatter = logging.Formatter("%(asctime)s UTC | %(levelname)s | %(name)s | %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    return logger
