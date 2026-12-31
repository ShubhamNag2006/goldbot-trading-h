# Ambiguities, Live Metadata Verification & Implementation Status

## Verified Against Live Delta Exchange India Public API

Endpoint queried: `https://api.india.delta.exchange/v2/products/XAUTUSD`

- `id`: `131253`
- `symbol`: `XAUTUSD`
- `contract_type`: `perpetual_futures`
- `contract_value`: `0.001` (`XAUT`) — matches specification.
- `tick_size`: `0.01` (`USD`) — used for price quantization.
- `default_leverage`: `100.0` — matches simulated 100x cross margin.
- `taker_commission_rate` (live exchange metadata): `0.0001` (`0.01%`).
  - **Note**: The strategy specification explicitly requires a simulated taker fee of `0.05%` (`0.0005`). GoldBot enforces `0.0005` in simulation and displays the live exchange fee (`0.01%`) alongside it for transparency.

## Documented Strategy Ambiguities (Handled Conservatively)

1. **Stop-Market Fill Price**:
   - Trigger price is `traded_high + $0.10` (BUY) or `traded_low - $0.10` (SELL).
   - Because the spec states *"Use live Mark Price for simulated entry fills... Never fabricate an execution price"*, simulated fills record `entry_price = actual live Mark Price` that crossed the trigger, while TP/SL remain anchored to `trigger_price +/- $20.00` as illustrated in Section 9.
2. **Manual Approval Timeout Policy**:
   - Unresolved proposals in `MANUAL_APPROVAL` mode remain **fail-closed** (`APPROVAL_TIMEOUT_POLICY=FAIL_CLOSED`). No automatic timeout or lot progression change occurs without explicit operator action.
3. **Google Sheets Sync (`200EMA PIPELINE`)**:
   - Implemented as a server-side authenticated adapter in `python_engine/app/exports.py`. Credentials are never exposed to the frontend. Requires `GOOGLE_SHEET_ID` and `GOOGLE_SERVICE_ACCOUNT_JSON` on the Python server.
4. **Python Execution in Web Preview**:
   - Google AI Studio's web preview container runs Node.js (`server.ts`) and does not run the FastAPI/SQLAlchemy Python service as a live daemon. The Node.js gateway displays live Delta Exchange India public market data (`XAUTUSD`, `MARK:XAUTUSD`, live Mark Price) and honestly reports `Python Engine: Disconnected` until `/python_engine` is deployed and `PYTHON_ENGINE_URL` + `ENGINE_SHARED_SECRET` are configured. No strategy logic is duplicated in JavaScript.
