# GoldBot Python Trading Engine

Independent FastAPI + SQLAlchemy automated paper-trading engine for Delta Exchange India `XAUTUSD`.

## Safety Guarantees

Hard-locked in `app/config.py` and enforced at runtime by `app/safety.py`:

- `ALLOW_PRIVATE_ENDPOINTS = False`
- `ALLOW_ORDER_PLACEMENT = False`
- `ALLOW_LIVE_TRADING = False`
- `TRADING_MODE = "PAPER_ONLY"`

Only allowlisted read-only HTTPS endpoints under `https://api.india.delta.exchange/v2/` are permitted.

## Running Locally

```bash
cd python_engine
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export ENGINE_SHARED_SECRET="your-random-secret"
uvicorn app.api:app --host 0.0.0.0 --port 8000
```

## Running Unit Tests

Core strategy, DST, EMA 200, cancellation, lot progression, weekend shadow watch, crash recovery, and safety tests use only Python standard library:

```bash
python3 -m unittest discover -s python_engine/tests -v
```
