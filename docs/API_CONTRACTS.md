# GoldBot REST & WebSocket API Contracts

Communication path:

```
React Dashboard  <-->  Node.js Gateway (/api/*, /ws)  <-->  Python FastAPI Engine (/api/v1/*, /ws)
                                  |
                                  +--> Delta Exchange India Public API (READ-ONLY)
```

All Node.js → Python requests include:
- Header: `X-Engine-Token: <ENGINE_SHARED_SECRET>` (never exposed to browser)
- `TRADING_MODE` is hard-locked to `PAPER_ONLY` inside the Python engine.

## Python Engine Endpoints (Port 8000)

| Method | Path | Auth | Description |
|--------|------|------|-------------|
| GET | `/health` | Public | Engine liveness & heartbeat timestamp |
| GET | `/api/v1/state` | `X-Engine-Token` | Full authoritative `GoldBotEngineSnapshot` |
| GET | `/api/v1/journal` | `X-Engine-Token` | Completed trades, cancelled signals, event journal |
| POST | `/api/v1/engine/start` | `X-Engine-Token` | Start autonomous polling & strategy loop |
| POST | `/api/v1/engine/pause` | `X-Engine-Token` | Pause new entries (active position management continues) |
| POST | `/api/v1/engine/resume` | `X-Engine-Token` | Resume new entries and clear recovery review lock |
| POST | `/api/v1/engine/mode` | `X-Engine-Token` | Switch mode (`AUTOMATIC`, `MANUAL_APPROVAL`, `MONITORING_ONLY`) |
| POST | `/api/v1/proposals/approve` | `X-Engine-Token` | Revalidate & approve a `MANUAL_APPROVAL` proposal |
| POST | `/api/v1/proposals/reject` | `X-Engine-Token` | Reject proposal without changing counters |
| POST | `/api/v1/exports/generate` | `X-Engine-Token` | Write 3 IST CSVs, HTML report, and 3-tab `.xlsx` |
| POST | `/api/v1/exports/google-sheet` | `X-Engine-Token` | Sync tabs to `200EMA PIPELINE` via server credentials |
| WS | `/ws?token=<secret>` | Query token | Real-time `init` and `tick` broadcasts |

## Node.js Gateway Endpoints (Port 3000)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/market/snapshot` | Live Delta `XAUTUSD` product metadata, Mark Price, and session/DST status |
| GET | `/api/market/candles?limit=300` | Matched `MARK:XAUTUSD` + traded `XAUTUSD` closed 5m candles + **read-only reference EMA 200 indicator** when engine is offline |
| GET | `/api/engine/state` | Proxies Python `/api/v1/state`; returns honest `engine_connected: false` if unreachable |
| GET | `/api/engine/journal` | Proxies Python `/api/v1/journal`; returns empty arrays when engine is offline |
| POST | `/api/engine/action` | Authenticated operator control proxy (optional `OPERATOR_PASSCODE` verified via `scrypt`/`timingSafeEqual`) |
| GET | `/api/exports/csv/:kind` | Generates safe IST CSV (`real`, `observation`, `cancelled`) |
| GET | `/api/exports/xlsx` | Generates safe 3-tab `GoldBot_Strategy_Sheet.xlsx` via `exceljs` |
| GET | `/api/exports/html` | Generates escaped `GoldBot_Trade_Journal_Dashboard.html` |
| WS | `/ws` | Real-time market & engine status stream for connected dashboards |
