"""Exports and reporting module for GoldBot.

Generates:
1. Three IST-formatted CSV reports (real_trades_ist.csv, observation_trades_ist.csv, cancelled_signals_ist.csv)
2. GoldBot_Trade_Journal_Dashboard.html (strictly HTML-escaped, no untrusted injection)
3. GoldBot_Strategy_Sheet.xlsx (three tabs: REAL TRADES, OBSERVATION, CANCELLED SIGNALS)
4. Server-side Google Sheets adapter for sheet "200EMA PIPELINE" (never exposes credentials to frontend).
"""

from __future__ import annotations

import csv
import html
import io
import os
import re
from pathlib import Path
from typing import Any

from .dst_schedule import format_ist, utc_from_epoch
from .models_domain import CancelledRecord, CompletedTrade, CyclePhase

_NUMERIC_RE = re.compile(r"^-?\d+(\.\d+)?$")


def _safe_csv_cell(value: Any) -> str:
    """Neutralize CSV formula injection while preserving plain negative numbers."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    if _NUMERIC_RE.match(text):
        return text
    if text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _trade_to_row(t: CompletedTrade) -> dict[str, str]:
    return {
        "trade_id": t.trade_id,
        "opened_at_ist": format_ist(utc_from_epoch(t.opened_at_epoch)),
        "closed_at_ist": format_ist(utc_from_epoch(t.closed_at_epoch)),
        "direction": t.direction.value,
        "phase": t.phase.value,
        "lot_step": str(t.lot_step + 1),
        "quantity": str(t.quantity),
        "trigger_price": str(t.trigger_price),
        "entry_price": str(t.entry_price),
        "exit_price": str(t.exit_price),
        "gross_pnl_usd": str(t.gross_pnl),
        "total_fees_usd": str(t.total_fees),
        "funding_fee_usd": str(t.funding_fee),
        "net_pnl_usd": str(t.net_pnl),
        "exit_reason": t.exit_reason,
        "shadow_outcome": t.shadow_outcome or "",
        "supervision_mode": t.supervision_mode.value,
    }


def _cancel_to_row(c: CancelledRecord) -> dict[str, str]:
    return {
        "cancel_id": c.cancel_id,
        "timestamp_ist": format_ist(utc_from_epoch(c.timestamp_epoch)),
        "candle_time_ist": format_ist(utc_from_epoch(c.candle_time)),
        "direction": c.direction.value,
        "trigger_price": str(c.trigger_price),
        "reason": c.reason.value,
        "phase": c.phase.value,
        "lot_step": str(c.lot_step + 1),
        "mark_price": str(c.mark_price) if c.mark_price is not None else "",
        "ema_200_high": str(c.ema_200_high) if c.ema_200_high is not None else "",
        "ema_200_low": str(c.ema_200_low) if c.ema_200_low is not None else "",
    }


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _safe_csv_cell(v) for k, v in row.items()})
    return path


def generate_csv_reports(
    export_dir: Path,
    trades: list[CompletedTrade],
    cancelled: list[CancelledRecord],
) -> dict[str, Path]:
    real_rows = [_trade_to_row(t) for t in trades if t.phase == CyclePhase.REAL_ELIGIBLE]
    obs_rows = [_trade_to_row(t) for t in trades if t.phase == CyclePhase.OBSERVATION]
    cancel_rows = [_cancel_to_row(c) for c in cancelled]

    trade_fields = [
        "trade_id", "opened_at_ist", "closed_at_ist", "direction", "phase", "lot_step",
        "quantity", "trigger_price", "entry_price", "exit_price", "gross_pnl_usd",
        "total_fees_usd", "funding_fee_usd", "net_pnl_usd", "exit_reason",
        "shadow_outcome", "supervision_mode",
    ]
    cancel_fields = [
        "cancel_id", "timestamp_ist", "candle_time_ist", "direction", "trigger_price",
        "reason", "phase", "lot_step", "mark_price", "ema_200_high", "ema_200_low",
    ]

    return {
        "real_trades_csv": _write_csv(export_dir / "real_trades_ist.csv", trade_fields, real_rows),
        "observation_trades_csv": _write_csv(export_dir / "observation_trades_ist.csv", trade_fields, obs_rows),
        "cancelled_signals_csv": _write_csv(export_dir / "cancelled_signals_ist.csv", cancel_fields, cancel_rows),
    }


def generate_html_journal_report(
    export_dir: Path,
    trades: list[CompletedTrade],
    cancelled: list[CancelledRecord],
) -> Path:
    export_dir.mkdir(parents=True, exist_ok=True)
    real_rows = [_trade_to_row(t) for t in trades if t.phase == CyclePhase.REAL_ELIGIBLE]
    obs_rows = [_trade_to_row(t) for t in trades if t.phase == CyclePhase.OBSERVATION]
    cancel_rows = [_cancel_to_row(c) for c in cancelled]

    def render_table(title: str, rows: list[dict[str, str]]) -> str:
        if not rows:
            return f"<section><h2>{html.escape(title)}</h2><p class='empty'>No records recorded.</p></section>"
        headers = list(rows[0].keys())
        thead = "".join(f"<th>{html.escape(h.replace('_', ' ').title())}</th>" for h in headers)
        tbody = "".join(
            "<tr>" + "".join(f"<td>{html.escape(r[h])}</td>" for h in headers) + "</tr>"
            for r in rows
        )
        return f"<section><h2>{html.escape(title)}</h2><div class='wrap'><table><thead><tr>{thead}</tr></thead><tbody>{tbody}</tbody></table></div></section>"

    doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'/>"
        "<title>GoldBot Trade Journal Dashboard</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#0b0f17;color:#e6ecf5;margin:0;padding:32px}"
        "h1{margin:0 0 8px}p.sub{color:#93a1b5;margin:0 0 28px}"
        "section{margin-bottom:32px}h2{font-size:18px;margin-bottom:12px}"
        ".wrap{overflow-x:auto;border:1px solid #1e293b;border-radius:8px}"
        "table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}"
        "th,td{padding:10px 12px;border-bottom:1px solid #1e293b;text-align:left;white-space:nowrap}"
        "th{background:#111827;color:#93a1b5;font-weight:600}.empty{color:#64748b}"
        "</style></head><body>"
        "<h1>GoldBot Trade Journal Dashboard</h1>"
        "<p class='sub'>Paper-trading audit report (Asia/Kolkata timestamps). TRADING_MODE=PAPER_ONLY.</p>"
        f"{render_table('Real-Eligible Trades', real_rows)}"
        f"{render_table('Observation Trades', obs_rows)}"
        f"{render_table('Cancelled Signals', cancel_rows)}"
        "</body></html>"
    )
    out = export_dir / "GoldBot_Trade_Journal_Dashboard.html"
    out.write_text(doc, encoding="utf-8")
    return out


def generate_excel_strategy_sheet(
    export_dir: Path,
    trades: list[CompletedTrade],
    cancelled: list[CancelledRecord],
) -> Path:
    """Create GoldBot_Strategy_Sheet.xlsx with REAL TRADES, OBSERVATION, CANCELLED SIGNALS tabs."""
    from openpyxl import Workbook

    export_dir.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    trade_headers = [
        "Trade ID", "Opened (IST)", "Closed (IST)", "Direction", "Phase", "Lot Step",
        "Quantity", "Trigger", "Entry", "Exit", "Gross P&L ($)", "Fees ($)",
        "Funding ($)", "Net P&L ($)", "Exit Reason", "Shadow Outcome", "Mode",
    ]
    trade_keys = [
        "trade_id", "opened_at_ist", "closed_at_ist", "direction", "phase", "lot_step",
        "quantity", "trigger_price", "entry_price", "exit_price", "gross_pnl_usd",
        "total_fees_usd", "funding_fee_usd", "net_pnl_usd", "exit_reason",
        "shadow_outcome", "supervision_mode",
    ]

    ws_real = wb.active
    ws_real.title = "REAL TRADES"
    ws_real.append(trade_headers)
    for t in trades:
        if t.phase == CyclePhase.REAL_ELIGIBLE:
            r = _trade_to_row(t)
            ws_real.append([_safe_csv_cell(r[k]) for k in trade_keys])

    ws_obs = wb.create_sheet(title="OBSERVATION")
    ws_obs.append(trade_headers)
    for t in trades:
        if t.phase == CyclePhase.OBSERVATION:
            r = _trade_to_row(t)
            ws_obs.append([_safe_csv_cell(r[k]) for k in trade_keys])

    ws_cancel = wb.create_sheet(title="CANCELLED SIGNALS")
    cancel_headers = [
        "Cancel ID", "Timestamp (IST)", "Candle (IST)", "Direction", "Trigger",
        "Reason", "Phase", "Lot Step", "Mark Price", "EMA 200 High", "EMA 200 Low",
    ]
    cancel_keys = [
        "cancel_id", "timestamp_ist", "candle_time_ist", "direction", "trigger_price",
        "reason", "phase", "lot_step", "mark_price", "ema_200_high", "ema_200_low",
    ]
    ws_cancel.append(cancel_headers)
    for c in cancelled:
        r = _cancel_to_row(c)
        ws_cancel.append([_safe_csv_cell(r[k]) for k in cancel_keys])

    out = export_dir / "GoldBot_Strategy_Sheet.xlsx"
    wb.save(out)
    return out


def sync_to_google_sheet(
    sheet_id: str,
    sheet_name: str,
    trades: list[CompletedTrade],
    cancelled: list[CancelledRecord],
) -> dict[str, Any]:
    """Synchronize strictly separated tabs to Google Sheet '200EMA PIPELINE' via server-side credentials."""
    creds_path = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if not sheet_id or not creds_path or not os.path.exists(creds_path):
        return {
            "synced": False,
            "sheet_name": sheet_name,
            "reason": "Google Sheets server credentials (GOOGLE_SHEET_ID and GOOGLE_SERVICE_ACCOUNT_JSON) are not configured.",
        }

    # Deferred import so pure-core tests run without google-api-python-client installed
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    scopes = ["https://www.googleapis.com/auth/spreadsheets"]
    creds = service_account.Credentials.from_service_account_file(creds_path, scopes=scopes)
    service = build("sheets", "v4", credentials=creds)

    real_rows = [list(_trade_to_row(t).values()) for t in trades if t.phase == CyclePhase.REAL_ELIGIBLE]
    obs_rows = [list(_trade_to_row(t).values()) for t in trades if t.phase == CyclePhase.OBSERVATION]
    cancel_rows = [list(_cancel_to_row(c).values()) for c in cancelled]

    for tab_name, values in [
        ("REAL TRADES", real_rows),
        ("OBSERVATION", obs_rows),
        ("CANCELLED SIGNALS", cancel_rows),
    ]:
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f"'{tab_name}'!A2",
            valueInputOption="RAW",
            body={"values": values},
        ).execute()

    return {
        "synced": True,
        "sheet_name": sheet_name,
        "real_trades_count": len(real_rows),
        "observation_count": len(obs_rows),
        "cancelled_count": len(cancel_rows),
    }


def generate_all_exports(
    data_dir: Path,
    trades: list[CompletedTrade],
    cancelled: list[CancelledRecord],
) -> dict[str, str]:
    export_dir = data_dir / "exports"
    csvs = generate_csv_reports(export_dir, trades, cancelled)
    html_path = generate_html_journal_report(export_dir, trades, cancelled)
    xlsx_path = generate_excel_strategy_sheet(export_dir, trades, cancelled)
    return {
        "real_trades_csv": str(csvs["real_trades_csv"]),
        "observation_trades_csv": str(csvs["observation_trades_csv"]),
        "cancelled_signals_csv": str(csvs["cancelled_signals_csv"]),
        "html_dashboard": str(html_path),
        "excel_sheet": str(xlsx_path),
    }


def csv_to_string(rows: list[dict[str, str]], fieldnames: list[str]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: _safe_csv_cell(v) for k, v in row.items()})
    return buf.getvalue()
