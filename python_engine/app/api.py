"""FastAPI REST & WebSocket server for the independent GoldBot Python trading engine.

All mutating and state endpoints require X-Engine-Token matching ENGINE_SHARED_SECRET
when configured. Runs strictly in PAPER_ONLY mode.
"""

from __future__ import annotations

import hmac
import json
import time
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .config import load_settings
from .engine import GoldBotEngineService
from .models_domain import SupervisionMode
from .safety import assert_paper_trading_invariants

settings = load_settings()
assert_paper_trading_invariants()
engine_service = GoldBotEngineService(settings)
connected_clients: set[WebSocket] = set()


async def _broadcast_ws(payload: dict[str, Any]) -> None:
    stale: list[WebSocket] = []
    message = json.dumps(payload, default=str)
    for ws in list(connected_clients):
        try:
            await ws.send_text(message)
        except Exception:
            stale.append(ws)
    for ws in stale:
        connected_clients.discard(ws)


engine_service.set_broadcaster(_broadcast_ws)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await engine_service.start()
    try:
        yield
    finally:
        await engine_service.stop()


app = FastAPI(title="GoldBot Paper Trading Engine", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Engine-Token"],
)


def verify_engine_token(x_engine_token: Optional[str] = Header(default=None)) -> None:
    if not settings.shared_secret:
        raise HTTPException(
            status_code=503,
            detail="ENGINE_SHARED_SECRET is not configured on the Python engine.",
        )
    if not x_engine_token or not hmac.compare_digest(x_engine_token, settings.shared_secret):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Engine-Token header.")


class ModeChangeBody(BaseModel):
    mode: SupervisionMode
    actor: str = "operator"


class PauseBody(BaseModel):
    reason: str = "Operator paused new entries"
    actor: str = "operator"


class ProposalDecisionBody(BaseModel):
    proposal_id: str
    note: str = ""
    actor: str = "operator"


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "ok": True,
        "trading_mode": "PAPER_ONLY",
        "running": engine_service.running,
        "heartbeat_epoch": engine_service._last_heartbeat_epoch,
    }


@app.get("/api/v1/state", dependencies=[Depends(verify_engine_token)])
async def get_state() -> dict[str, Any]:
    return engine_service.get_snapshot()


@app.get("/api/v1/journal", dependencies=[Depends(verify_engine_token)])
async def get_journal() -> dict[str, Any]:
    st = engine_service.machine.state
    return {
        "completed_trades": [t.__dict__ for t in st.completed_trades],
        "cancelled_records": [c.__dict__ for c in st.cancelled_records],
        "events": [e.__dict__ for e in st.events[-200:]],
    }


@app.post("/api/v1/engine/start", dependencies=[Depends(verify_engine_token)])
async def start_engine() -> dict[str, Any]:
    await engine_service.start()
    engine_service._record_operator_action("START_ENGINE", "operator", {})
    return engine_service.get_snapshot()


@app.post("/api/v1/engine/pause", dependencies=[Depends(verify_engine_token)])
async def pause_entries(body: PauseBody) -> dict[str, Any]:
    now_epoch = int(time.time())
    engine_service.machine.pause_new_entries(now_epoch, body.reason)
    engine_service._record_operator_action("PAUSE_NEW_ENTRIES", body.actor, {"reason": body.reason})
    engine_service._persist_state_tx()
    return engine_service.get_snapshot()


@app.post("/api/v1/engine/resume", dependencies=[Depends(verify_engine_token)])
async def resume_entries() -> dict[str, Any]:
    now_epoch = int(time.time())
    engine_service.machine.resume_new_entries(now_epoch)
    engine_service._record_operator_action("RESUME_NEW_ENTRIES", "operator", {})
    engine_service._persist_state_tx()
    return engine_service.get_snapshot()


@app.post("/api/v1/engine/mode", dependencies=[Depends(verify_engine_token)])
async def change_mode(body: ModeChangeBody) -> dict[str, Any]:
    now_epoch = int(time.time())
    engine_service.machine.set_supervision_mode(body.mode, now_epoch)
    engine_service._record_operator_action("CHANGE_MODE", body.actor, {"mode": body.mode.value})
    engine_service._persist_state_tx()
    return engine_service.get_snapshot()


@app.post("/api/v1/proposals/approve", dependencies=[Depends(verify_engine_token)])
async def approve_proposal(body: ProposalDecisionBody) -> dict[str, Any]:
    now_epoch = int(time.time())
    ok, msg = engine_service.machine.approve_proposal(
        body.proposal_id,
        engine_service.machine.state.last_mark_price,
        engine_service.machine.state.last_mark_price_epoch,
        now_epoch,
        engine_service.ema.latest,
    )
    engine_service._record_operator_action("APPROVE_PROPOSAL", body.actor, {"proposal_id": body.proposal_id, "ok": ok, "msg": msg})
    engine_service._persist_state_tx()
    if not ok:
        raise HTTPException(status_code=409, detail=msg)
    return {"ok": ok, "message": msg, "state": engine_service.get_snapshot()}


@app.post("/api/v1/proposals/reject", dependencies=[Depends(verify_engine_token)])
async def reject_proposal(body: ProposalDecisionBody) -> dict[str, Any]:
    now_epoch = int(time.time())
    ok, msg = engine_service.machine.reject_proposal(body.proposal_id, now_epoch, body.note)
    engine_service._record_operator_action("REJECT_PROPOSAL", body.actor, {"proposal_id": body.proposal_id, "ok": ok, "note": body.note})
    engine_service._persist_state_tx()
    if not ok:
        raise HTTPException(status_code=404, detail=msg)
    return {"ok": ok, "message": msg, "state": engine_service.get_snapshot()}


@app.post("/api/v1/exports/generate", dependencies=[Depends(verify_engine_token)])
async def generate_exports() -> dict[str, str]:
    return engine_service.export_reports()


@app.post("/api/v1/exports/google-sheet", dependencies=[Depends(verify_engine_token)])
async def sync_google_sheet() -> dict[str, Any]:
    return engine_service.sync_sheets()


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket, token: Optional[str] = None) -> None:
    if not settings.shared_secret or not token or not hmac.compare_digest(token, settings.shared_secret):
        await ws.close(code=1008)
        return
    await ws.accept()
    connected_clients.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "init", "data": engine_service.get_snapshot()}, default=str))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        connected_clients.discard(ws)
