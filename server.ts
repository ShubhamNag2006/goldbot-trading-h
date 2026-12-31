import 'dotenv/config';
import { spawn, type ChildProcess } from 'child_process';
import crypto from 'crypto';
import http from 'http';
import path from 'path';
import fs from 'fs';
import express, { type Request, type Response } from 'express';
import { WebSocketServer, WebSocket } from 'ws';
import ExcelJS from 'exceljs';
import { z } from 'zod';
import { createServer as createViteServer } from 'vite';
import type {
  CandlePoint,
  CancelledRecordView,
  CompletedTradeView,
  EngineJournalResponse,
  EngineSnapshot,
  MarketSnapshot,
  ProductMetadata,
  SessionInfo,
  SessionStatus,
  SignalView,
} from './shared/apiContracts.ts';

// ── Non-negotiable paper-trading constants ───────────────────────────
const TRADING_MODE = 'PAPER_ONLY' as const;
const ALLOW_PRIVATE_ENDPOINTS = false as const;
const ALLOW_ORDER_PLACEMENT = false as const;
const ALLOW_LIVE_TRADING = false as const;

const DELTA_ALLOWED_HOST = 'api.india.delta.exchange';
const DELTA_BASE = (process.env.DELTA_PUBLIC_API_BASE || 'https://api.india.delta.exchange/v2').replace(/\/+$/, '');
const EXTERNAL_PYTHON_ENGINE_URL = (process.env.PYTHON_ENGINE_URL || '').replace(/\/+$/, '');
const LOCAL_PYTHON_PORT = Number(process.env.PYTHON_ENGINE_PORT || 8000);
const LOCAL_PYTHON_URL = `http://127.0.0.1:${LOCAL_PYTHON_PORT}`;
const EFFECTIVE_ENGINE_URL = EXTERNAL_PYTHON_ENGINE_URL || LOCAL_PYTHON_URL;
const EFFECTIVE_ENGINE_SECRET = process.env.ENGINE_SHARED_SECRET || crypto.randomBytes(32).toString('hex');
const OPERATOR_PASSCODE = process.env.OPERATOR_PASSCODE || '';
const PORT = Number(process.env.PORT || 3000);
const STALE_PRICE_SECONDS = 120;
const TIMEFRAME_SECONDS = 300;
const POLL_INTERVAL_MS = 15_000;

let localPythonProc: ChildProcess | null = null;

async function isPythonHealthOk(url: string): Promise<boolean> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 1500);
  try {
    const res = await fetch(`${url}/health`, { signal: controller.signal });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timeout);
  }
}

async function ensureLocalPythonEngine(): Promise<void> {
  // Production external deployment mode — never spawn a local child process.
  if (EXTERNAL_PYTHON_ENGINE_URL) {
    return;
  }
  if (localPythonProc && !localPythonProc.killed && localPythonProc.exitCode === null) {
    return;
  }
  const engineDir = path.resolve(process.cwd(), 'python_engine');
  const dataDir = path.resolve(process.cwd(), 'data');
  if (!fs.existsSync(engineDir)) {
    console.warn('[GoldBot] python_engine directory not found; skipping local engine spawn.');
    return;
  }

  console.log(`[GoldBot] Starting local Python engine process on ${LOCAL_PYTHON_URL} (PAPER_ONLY)...`);
  const proc = spawn('python3', ['-m', 'app.stdlib_server'], {
    cwd: engineDir,
    shell: false,
    env: {
      ...process.env,
      ENGINE_SHARED_SECRET: EFFECTIVE_ENGINE_SECRET,
      PYTHON_ENGINE_PORT: String(LOCAL_PYTHON_PORT),
      GOLDBOT_DATA_DIR: dataDir,
      TRADING_MODE: 'PAPER_ONLY',
      ALLOW_PRIVATE_ENDPOINTS: 'false',
      ALLOW_ORDER_PLACEMENT: 'false',
      ALLOW_LIVE_TRADING: 'false',
    },
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  localPythonProc = proc;
  proc.stdout?.on('data', (chunk: Buffer) => {
    const text = chunk.toString('utf8').trim();
    if (text) console.log(text);
  });
  proc.stderr?.on('data', (chunk: Buffer) => {
    const text = chunk.toString('utf8').trim();
    if (text) console.error(`[GoldBot Python stderr] ${text}`);
  });
  proc.on('exit', (code, sig) => {
    console.log(`[GoldBot] Local Python engine exited (code=${code}, signal=${sig})`);
    if (localPythonProc === proc) {
      localPythonProc = null;
    }
  });

  // Wait up to 5 seconds for /health to respond
  for (let i = 0; i < 20; i++) {
    if (await isPythonHealthOk(LOCAL_PYTHON_URL)) {
      return;
    }
    await new Promise((r) => setTimeout(r, 250));
  }
}

function stopLocalPythonEngine(): void {
  if (localPythonProc && !localPythonProc.killed) {
    localPythonProc.kill('SIGTERM');
    localPythonProc = null;
  }
}

process.once('SIGTERM', () => {
  stopLocalPythonEngine();
  process.exit(0);
});
process.once('SIGINT', () => {
  stopLocalPythonEngine();
  process.exit(0);
});
process.once('exit', () => {
  stopLocalPythonEngine();
});

const FORBIDDEN_PATH_TOKENS = [
  '/orders',
  '/positions',
  '/wallet',
  '/balances',
  '/fills',
  '/account',
  '/api_keys',
  '/withdraw',
  '/transfers',
  '/margin',
  '/subaccount',
];

// Validate URL against strict read-only public Delta allowlist
function assertSafeDeltaUrl(rawUrl: string): string {
  const parsed = new URL(rawUrl);
  if (parsed.protocol !== 'https:' || parsed.hostname !== DELTA_ALLOWED_HOST) {
    throw new Error(`Blocked disallowed outbound host: ${parsed.hostname}`);
  }
  const lower = parsed.pathname.toLowerCase();
  if (!lower.startsWith('/v2/') || FORBIDDEN_PATH_TOKENS.some((tok) => lower.includes(tok))) {
    throw new Error(`Blocked non-public Delta path: ${parsed.pathname}`);
  }
  return parsed.toString();
}

async function fetchDeltaJson<T = Record<string, unknown>>(
  endpointPath: string,
  params?: Record<string, string | number>,
): Promise<T> {
  const url = new URL(`${DELTA_BASE}${endpointPath}`);
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      url.searchParams.set(k, String(v));
    }
  }
  const safeUrl = assertSafeDeltaUrl(url.toString());
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10_000);
  try {
    const res = await fetch(safeUrl, {
      method: 'GET',
      headers: { Accept: 'application/json', 'User-Agent': 'GoldBot-WebGateway-PaperOnly/1.0' },
      signal: controller.signal,
    });
    if (!res.ok) {
      throw new Error(`Delta public API HTTP ${res.status} on ${endpointPath}`);
    }
    const json = (await res.json()) as { success?: boolean; result?: T };
    if (!json || json.success !== true) {
      throw new Error(`Delta public API returned unsuccessful payload on ${endpointPath}`);
    }
    return json.result as T;
  } finally {
    clearTimeout(timeout);
  }
}

// ── Automatic US DST Session Display Classifier (mirrors Python tz rules) ──
function getNyParts(date: Date): { weekday: string; hour: number; minute: number; tzName: string } {
  const fmt = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York',
    weekday: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
    timeZoneName: 'short',
  });
  const parts = fmt.formatToParts(date);
  const map: Record<string, string> = {};
  for (const p of parts) {
    if (p.type !== 'literal') map[p.type] = p.value;
  }
  const hr = Number(map.hour || 0) % 24;
  return {
    weekday: map.weekday || 'Mon',
    hour: hr,
    minute: Number(map.minute || 0),
    tzName: map.timeZoneName || 'EST',
  };
}

function formatInZone(date: Date, timeZone: string, suffix: string): string {
  const fmt = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
  const parts = fmt.formatToParts(date);
  const m: Record<string, string> = {};
  for (const p of parts) {
    if (p.type !== 'literal') m[p.type] = p.value;
  }
  const hh = String(Number(m.hour || 0) % 24).padStart(2, '0');
  return `${m.year}-${m.month}-${m.day} ${hh}:${m.minute}:${m.second} ${suffix}`;
}

function classifySession(epochSec: number): SessionInfo {
  const dt = new Date(epochSec * 1000);
  const ny = getNyParts(dt);
  const isSummer = ny.tzName === 'EDT';

  let status: SessionStatus = 'OPEN';
  if (
    (ny.weekday === 'Fri' && ny.hour >= 17) ||
    ny.weekday === 'Sat' ||
    (ny.weekday === 'Sun' && ny.hour < 18)
  ) {
    status = 'WEEKEND_CLOSED';
  } else if (['Mon', 'Tue', 'Wed', 'Thu'].includes(ny.weekday) && ny.hour === 17) {
    status = 'DAILY_ROLLOVER_BREAK';
  }

  return {
    status,
    dst_mode: isSummer ? 'EDT' : 'EST',
    ist_timestamp: formatInZone(dt, 'Asia/Kolkata', 'IST'),
    utc_timestamp: formatInZone(dt, 'UTC', 'UTC'),
    weekly_open_ist: isSummer ? 'Monday 03:30 IST' : 'Monday 04:30 IST',
    weekly_close_ist: isSummer ? 'Saturday 02:30 IST' : 'Saturday 03:30 IST',
    daily_rollover_ist: isSummer ? 'Tue–Fri 02:30–03:30 IST' : 'Tue–Fri 03:30–04:30 IST',
    allows_ema_and_signals: status === 'OPEN',
    allows_position_management: status === 'OPEN' || status === 'DAILY_ROLLOVER_BREAK',
  };
}

// ── Live Market Data Cache (Read-only Delta Public API) ──────────────
let cachedProduct: ProductMetadata | null = null;
let cachedMarket: MarketSnapshot = {
  source: 'DELTA_PUBLIC_API',
  product: null,
  mark_price: null,
  spot_price: null,
  last_close: null,
  day_open: null,
  day_high: null,
  day_low: null,
  volume: null,
  timestamp_epoch: 0,
  fetched_at_epoch: 0,
  stale_warning: true,
  api_ok: false,
  error: 'Initializing market data feed…',
  session: classifySession(Math.floor(Date.now() / 1000)),
};
let cachedCandles: CandlePoint[] = [];
let cachedSignals: SignalView[] = [];
let lastCandleRefreshEpoch = 0;

interface RawDeltaProduct {
  id: number;
  symbol: string;
  contract_value: string;
  contract_unit_currency?: string;
  tick_size: string;
  taker_commission_rate?: string;
  maker_commission_rate?: string;
  default_leverage?: string;
  state?: string;
}

interface RawDeltaTicker {
  symbol: string;
  mark_price?: string | number;
  spot_price?: string | number;
  close?: string | number;
  open?: string | number;
  high?: string | number;
  low?: string | number;
  volume?: string | number;
  timestamp?: number;
}

interface RawDeltaCandle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number | null;
}

async function refreshProductMetadata(): Promise<void> {
  const raw = await fetchDeltaJson<RawDeltaProduct>('/products/XAUTUSD');
  cachedProduct = {
    product_id: Number(raw.id),
    symbol: String(raw.symbol),
    contract_value: String(raw.contract_value),
    contract_unit_currency: String(raw.contract_unit_currency || 'XAUT'),
    tick_size: String(raw.tick_size),
    exchange_taker_commission_rate: String(raw.taker_commission_rate || '0.0001'),
    exchange_maker_commission_rate: String(raw.maker_commission_rate || '0.0001'),
    default_leverage: String(raw.default_leverage || '100'),
    state: String(raw.state || 'unknown'),
  };
}

async function refreshLiveMarket(): Promise<void> {
  const nowSec = Math.floor(Date.now() / 1000);
  try {
    if (!cachedProduct) {
      await refreshProductMetadata();
    }
    const ticker = await fetchDeltaJson<RawDeltaTicker>('/tickers/XAUTUSD');
    const rawTs = Number(ticker.timestamp || 0);
    const tsSec = rawTs > 10_000_000_000 ? Math.floor(rawTs / 1_000_000) : rawTs || nowSec;
    const age = nowSec - tsSec;
    cachedMarket = {
      source: 'DELTA_PUBLIC_API',
      product: cachedProduct,
      mark_price: ticker.mark_price != null ? String(ticker.mark_price) : null,
      spot_price: ticker.spot_price != null ? String(ticker.spot_price) : null,
      last_close: ticker.close != null ? String(ticker.close) : null,
      day_open: ticker.open != null ? String(ticker.open) : null,
      day_high: ticker.high != null ? String(ticker.high) : null,
      day_low: ticker.low != null ? String(ticker.low) : null,
      volume: ticker.volume != null ? String(ticker.volume) : null,
      timestamp_epoch: tsSec,
      fetched_at_epoch: nowSec,
      stale_warning: !ticker.mark_price || age > STALE_PRICE_SECONDS,
      api_ok: true,
      error: null,
      session: classifySession(nowSec),
    };
  } catch (err) {
    cachedMarket = {
      ...cachedMarket,
      fetched_at_epoch: nowSec,
      stale_warning: true,
      api_ok: false,
      error: err instanceof Error ? err.message : 'Delta public API request failed',
      session: classifySession(nowSec),
    };
  }
}

// Compute read-only visual EMA 200 overlay for chart display ONLY (never drives trading execution)
async function refreshClosedCandles(force = false): Promise<void> {
  const nowSec = Math.floor(Date.now() / 1000);
  if (!force && cachedCandles.length > 0 && nowSec - lastCandleRefreshEpoch < 60) {
    return;
  }
  try {
    const lastClosedOpen = Math.floor(nowSec / TIMEFRAME_SECONDS) * TIMEFRAME_SECONDS - TIMEFRAME_SECONDS;
    const markMap = new Map<number, RawDeltaCandle>();
    const tradedMap = new Map<number, RawDeltaCandle>();

    // Fetch ~1,500 recent 5m mark candles (2 pages) for smooth chart EMA display
    for (let page = 0; page < 2; page++) {
      const end = lastClosedOpen - page * 800 * TIMEFRAME_SECONDS + TIMEFRAME_SECONDS - 1;
      const start = end - 800 * TIMEFRAME_SECONDS;
      const batch = await fetchDeltaJson<RawDeltaCandle[]>('/history/candles', {
        resolution: '5m',
        symbol: 'MARK:XAUTUSD',
        start,
        end,
      });
      if (!Array.isArray(batch) || batch.length === 0) break;
      for (const c of batch) {
        if (c.time <= lastClosedOpen && c.time % TIMEFRAME_SECONDS === 0) {
          markMap.set(c.time, c);
        }
      }
    }

    // Fetch matching traded candles (recent 600 bars)
    const tradedEnd = lastClosedOpen + TIMEFRAME_SECONDS - 1;
    const tradedStart = lastClosedOpen - 600 * TIMEFRAME_SECONDS;
    const tradedBatch = await fetchDeltaJson<RawDeltaCandle[]>('/history/candles', {
      resolution: '5m',
      symbol: 'XAUTUSD',
      start: tradedStart,
      end: tradedEnd,
    });
    if (Array.isArray(tradedBatch)) {
      for (const c of tradedBatch) {
        if (c.time <= lastClosedOpen && c.time % TIMEFRAME_SECONDS === 0) {
          tradedMap.set(c.time, c);
        }
      }
    }

    const sortedTimes = Array.from(markMap.keys()).sort((a, b) => a - b);
    const period = 200;
    const alpha = 2 / (period + 1);
    const highSeed: number[] = [];
    const lowSeed: number[] = [];
    let emaH: number | null = null;
    let emaL: number | null = null;
    const points: CandlePoint[] = [];
    const inspectedSignals: SignalView[] = [];

    for (const t of sortedTimes) {
      const mc = markMap.get(t)!;
      const tc = tradedMap.get(t);
      const validSession = classifySession(t).allows_ema_and_signals;

      if (validSession) {
        if (emaH === null || emaL === null) {
          highSeed.push(mc.high);
          lowSeed.push(mc.low);
          if (highSeed.length === period) {
            emaH = highSeed.reduce((a, b) => a + b, 0) / period;
            emaL = lowSeed.reduce((a, b) => a + b, 0) / period;
          }
        } else {
          emaH = alpha * mc.high + (1 - alpha) * emaH;
          emaL = alpha * mc.low + (1 - alpha) * emaL;
        }
      }

      points.push({
        time: t,
        open: mc.open,
        high: mc.high,
        low: mc.low,
        close: mc.close,
        volume: tc?.volume ?? null,
        traded_high: tc?.high ?? null,
        traded_low: tc?.low ?? null,
        ema_200_high: emaH,
        ema_200_low: emaL,
        valid_session: validSession,
      });

      // Read-only visual inspection markers (execution remains exclusively in Python engine)
      if (validSession && emaH !== null && emaL !== null && emaL < emaH && mc.close !== mc.open) {
        const isBuy = mc.close < mc.open && mc.low > emaH && mc.close > emaH;
        const isSell = mc.close > mc.open && mc.high < emaL && mc.close < emaL;
        if (isBuy || isSell) {
          const ref = isBuy ? (tc?.high ?? null) : (tc?.low ?? null);
          const trigger = ref !== null ? Number((isBuy ? ref + 0.1 : ref - 0.1).toFixed(2)) : null;
          inspectedSignals.push({
            signal_id: `inspect_${t}_${isBuy ? 'BUY' : 'SELL'}`,
            candle_time: t,
            direction: isBuy ? 'BUY' : 'SELL',
            mark_open: mc.open,
            mark_high: mc.high,
            mark_low: mc.low,
            mark_close: mc.close,
            traded_ref: ref,
            ema_200_high: emaH,
            ema_200_low: emaL,
            trigger_price: trigger,
            validity: 'READ_ONLY_CANDLE_MATCH',
            approval_status: 'PYTHON_ENGINE_REQUIRED',
            source: 'READ_ONLY_INSPECTION',
          });
        }
      }
    }

    cachedCandles = points.slice(-500);
    cachedSignals = inspectedSignals.slice(-60).reverse();
    lastCandleRefreshEpoch = nowSec;
  } catch (err) {
    console.error('[GoldBot] Candle refresh error:', err instanceof Error ? err.message : err);
  }
}

// ── Python Engine Authenticated Proxy Helper ─────────────────────────
function buildOfflineEngineSnapshot(message: string): EngineSnapshot {
  const latestValid = [...cachedCandles].reverse().find((c) => c.ema_200_high !== null && c.ema_200_low !== null);
  return {
    engine_connected: false,
    engine_running: false,
    engine_url_configured: Boolean(EFFECTIVE_ENGINE_URL),
    connection_message: message,
    trading_mode: TRADING_MODE,
    allow_private_endpoints: ALLOW_PRIVATE_ENDPOINTS,
    allow_order_placement: ALLOW_ORDER_PLACEMENT,
    allow_live_trading: ALLOW_LIVE_TRADING,
    supervision_mode: 'AUTOMATIC',
    engine_status: 'PYTHON_ENGINE_OFFLINE',
    entries_paused: true,
    cycle_phase: 'OBSERVATION',
    observation_losses: 0,
    lot_step: 0,
    lot_sequence: [100, 200, 400, 900, 1800],
    current_quantity: 100,
    awaiting_ema_band_touch: false,
    ema_cross_paused: false,
    recovery_review_required: false,
    stale_price_warning: cachedMarket.stale_warning,
    last_mark_price: cachedMarket.mark_price,
    last_mark_price_epoch: cachedMarket.timestamp_epoch,
    last_processed_candle_time: cachedCandles.length ? cachedCandles[cachedCandles.length - 1].time : 0,
    ema_200_high: latestValid?.ema_200_high != null ? latestValid.ema_200_high.toFixed(2) : null,
    ema_200_low: latestValid?.ema_200_low != null ? latestValid.ema_200_low.toFixed(2) : null,
    ema_ready: Boolean(latestValid),
    ema_warmup_count: cachedCandles.length,
    observation_realized_pnl: '0.000000',
    real_eligible_realized_pnl: '0.000000',
    health: {
      delta_api_ok: cachedMarket.api_ok,
      db_ok: false,
      heartbeat_epoch: 0,
      last_error: message,
    },
    open_position: null,
    pending_order: null,
    pending_proposal: null,
    shadow_watch: null,
    operator_passcode_required: Boolean(OPERATOR_PASSCODE),
  };
}

async function callPythonEngine<T>(
  method: 'GET' | 'POST',
  enginePath: string,
  body?: unknown,
): Promise<{ ok: true; data: T } | { ok: false; status: number; error: string }> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 6_000);
  try {
    const res = await fetch(`${EFFECTIVE_ENGINE_URL}${enginePath}`, {
      method,
      headers: {
        'Content-Type': 'application/json',
        'X-Engine-Token': EFFECTIVE_ENGINE_SECRET,
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
    if (!res.ok) {
      const txt = await res.text().catch(() => '');
      return { ok: false, status: res.status, error: txt || `Python engine HTTP ${res.status}` };
    }
    const data = (await res.json()) as T;
    return { ok: true, data };
  } catch (err) {
    return {
      ok: false,
      status: 503,
      error: err instanceof Error ? `Python engine unreachable: ${err.message}` : 'Python engine unreachable',
    };
  } finally {
    clearTimeout(timeout);
  }
}

function verifyOperatorPasscode(req: Request): boolean {
  if (!OPERATOR_PASSCODE) return true;
  const supplied = String(req.headers['x-operator-passcode'] || '');
  if (!supplied) return false;
  const a = Buffer.from(supplied, 'utf8');
  const b = Buffer.from(OPERATOR_PASSCODE, 'utf8');
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

// ── Export Sanitizers (CSV formula neutralization + HTML escaping) ───
const NUMERIC_RE = /^-?\d+(\.\d+)?$/;
function safeCsvCell(value: unknown): string {
  const s = value == null ? '' : String(value);
  if (!s) return '';
  if (NUMERIC_RE.test(s)) return s;
  const escaped = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  if (/[",\n\r]/.test(escaped)) {
    return `"${escaped.replace(/"/g, '""')}"`;
  }
  return escaped;
}

function escapeHtml(raw: unknown): string {
  return String(raw ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function formatEpochIst(epoch: number): string {
  if (!epoch) return '';
  return formatInZone(new Date(epoch * 1000), 'Asia/Kolkata', 'IST');
}

async function getJournalForExport(): Promise<EngineJournalResponse> {
  const res = await callPythonEngine<{
    completed_trades: CompletedTradeView[];
    cancelled_records: CancelledRecordView[];
    events: EngineJournalResponse['events'];
  }>('GET', '/api/v1/journal');
  if (!res.ok) {
    return { connected: false, completed_trades: [], cancelled_records: [], events: [] };
  }
  return {
    connected: true,
    completed_trades: res.data.completed_trades || [],
    cancelled_records: res.data.cancelled_records || [],
    events: res.data.events || [],
  };
}

const ActionSchema = z.discriminatedUnion('action', [
  z.object({ action: z.literal('start') }),
  z.object({ action: z.literal('pause'), reason: z.string().max(200).optional() }),
  z.object({ action: z.literal('resume') }),
  z.object({ action: z.literal('mode'), mode: z.enum(['AUTOMATIC', 'MANUAL_APPROVAL', 'MONITORING_ONLY']) }),
  z.object({ action: z.literal('approve'), proposal_id: z.string().min(1).max(80), note: z.string().max(200).optional() }),
  z.object({ action: z.literal('reject'), proposal_id: z.string().min(1).max(80), note: z.string().max(200).optional() }),
  z.object({ action: z.literal('sync_sheets') }),
  z.object({ action: z.literal('generate_exports') }),
]);

async function startServer(): Promise<void> {
  const app = express();
  app.set('trust proxy', 1);
  app.disable('x-powered-by');
  app.use(express.json({ limit: '256kb' }));

  // API routes
  app.get('/api/health', (_req: Request, res: Response) => {
    res.json({
      ok: true,
      trading_mode: TRADING_MODE,
      allow_private_endpoints: ALLOW_PRIVATE_ENDPOINTS,
      allow_order_placement: ALLOW_ORDER_PLACEMENT,
      allow_live_trading: ALLOW_LIVE_TRADING,
      delta_api_ok: cachedMarket.api_ok,
      python_engine_configured: Boolean(EFFECTIVE_ENGINE_URL),
      python_engine_mode: EXTERNAL_PYTHON_ENGINE_URL ? 'external' : 'local-managed',
    });
  });

  app.get('/api/market/snapshot', (_req: Request, res: Response) => {
    res.json({
      ...cachedMarket,
      session: classifySession(Math.floor(Date.now() / 1000)),
    });
  });

  app.get('/api/market/candles', (req: Request, res: Response) => {
    const rawLimit = Number(req.query.limit || 250);
    const limit = Number.isFinite(rawLimit) ? Math.min(Math.max(Math.floor(rawLimit), 50), 500) : 250;
    res.json({
      source: 'DELTA_PUBLIC_API',
      candles: cachedCandles.slice(-limit),
      signals: cachedSignals,
      note: 'Candles are sourced live from Delta Exchange India public endpoints (MARK:XAUTUSD & XAUTUSD).',
    });
  });

  app.get('/api/engine/state', async (_req: Request, res: Response) => {
    const result = await callPythonEngine<EngineSnapshot>('GET', '/api/v1/state');
    if (!result.ok) {
      res.json(buildOfflineEngineSnapshot(result.error));
      return;
    }
    res.json({
      ...result.data,
      engine_url_configured: true,
      connection_message: 'Connected to independent Python trading engine.',
      operator_passcode_required: Boolean(OPERATOR_PASSCODE),
    });
  });

  app.get('/api/engine/journal', async (_req: Request, res: Response) => {
    const journal = await getJournalForExport();
    res.json(journal);
  });

  app.post('/api/engine/action', async (req: Request, res: Response) => {
    if (!verifyOperatorPasscode(req)) {
      res.status(401).json({ ok: false, error: 'Invalid or missing operator passcode.' });
      return;
    }
    const parsed = ActionSchema.safeParse(req.body);
    if (!parsed.success) {
      res.status(400).json({ ok: false, error: 'Invalid operator action payload.' });
      return;
    }
    const p = parsed.data;
    let route = '/api/v1/engine/start';
    let payload: Record<string, unknown> = {};
    if (p.action === 'pause') {
      route = '/api/v1/engine/pause';
      payload = { reason: p.reason || 'Operator paused new entries', actor: 'web_operator' };
    } else if (p.action === 'resume') {
      route = '/api/v1/engine/resume';
    } else if (p.action === 'mode') {
      route = '/api/v1/engine/mode';
      payload = { mode: p.mode, actor: 'web_operator' };
    } else if (p.action === 'approve') {
      route = '/api/v1/proposals/approve';
      payload = { proposal_id: p.proposal_id, note: p.note || '', actor: 'web_operator' };
    } else if (p.action === 'reject') {
      route = '/api/v1/proposals/reject';
      payload = { proposal_id: p.proposal_id, note: p.note || 'Rejected by operator', actor: 'web_operator' };
    } else if (p.action === 'sync_sheets') {
      route = '/api/v1/exports/google-sheet';
    } else if (p.action === 'generate_exports') {
      route = '/api/v1/exports/generate';
    }

    const result = await callPythonEngine<unknown>('POST', route, payload);
    if (!result.ok) {
      res.status(result.status).json({ ok: false, error: result.error });
      return;
    }
    res.json({ ok: true, result: result.data });
  });

  // Safe IST CSV Export
  app.get('/api/exports/csv/:kind', async (req: Request, res: Response) => {
    const kind = String(req.params.kind || '').toLowerCase();
    const journal = await getJournalForExport();

    let filename = '';
    let headers: string[] = [];
    let rows: unknown[][] = [];

    if (kind === 'real' || kind === 'observation') {
      const targetPhase = kind === 'real' ? 'REAL_ELIGIBLE' : 'OBSERVATION';
      filename = kind === 'real' ? 'real_trades_ist.csv' : 'observation_trades_ist.csv';
      headers = [
        'Trade ID', 'Opened (IST)', 'Closed (IST)', 'Direction', 'Phase', 'Lot Step',
        'Quantity', 'Trigger', 'Entry', 'Exit', 'Gross P&L ($)', 'Fees ($)',
        'Funding ($)', 'Net P&L ($)', 'Exit Reason', 'Shadow Outcome', 'Mode',
      ];
      rows = journal.completed_trades
        .filter((t) => t.phase === targetPhase)
        .map((t) => [
          t.trade_id, formatEpochIst(t.opened_at_epoch), formatEpochIst(t.closed_at_epoch),
          t.direction, t.phase, t.lot_step + 1, t.quantity, t.trigger_price,
          t.entry_price, t.exit_price, t.gross_pnl, t.total_fees, t.funding_fee,
          t.net_pnl, t.exit_reason, t.shadow_outcome || '', t.supervision_mode,
        ]);
    } else if (kind === 'cancelled') {
      filename = 'cancelled_signals_ist.csv';
      headers = [
        'Cancel ID', 'Timestamp (IST)', 'Candle (IST)', 'Direction', 'Trigger',
        'Reason', 'Phase', 'Lot Step', 'Mark Price', 'EMA 200 High', 'EMA 200 Low',
      ];
      rows = journal.cancelled_records.map((c) => [
        c.cancel_id, formatEpochIst(c.timestamp_epoch), formatEpochIst(c.candle_time),
        c.direction, c.trigger_price, c.reason, c.phase, c.lot_step + 1,
        c.mark_price ?? '', c.ema_200_high ?? '', c.ema_200_low ?? '',
      ]);
    } else {
      res.status(400).json({ error: 'Unknown CSV export kind. Use real, observation, or cancelled.' });
      return;
    }

    const csv = [
      headers.map(safeCsvCell).join(','),
      ...rows.map((r) => r.map(safeCsvCell).join(',')),
    ].join('\n');

    res.setHeader('Content-Type', 'text/csv; charset=utf-8');
    res.setHeader('Content-Disposition', `attachment; filename="${filename}"`);
    res.send(csv);
  });

  // Safe 3-tab Excel Workbook via exceljs
  app.get('/api/exports/xlsx', async (_req: Request, res: Response) => {
    const journal = await getJournalForExport();
    const workbook = new ExcelJS.Workbook();
    workbook.creator = 'GoldBot Paper Trading System';
    workbook.created = new Date();

    const tradeHeaders = [
      'Trade ID', 'Opened (IST)', 'Closed (IST)', 'Direction', 'Phase', 'Lot Step',
      'Quantity', 'Trigger', 'Entry', 'Exit', 'Gross P&L ($)', 'Fees ($)',
      'Funding ($)', 'Net P&L ($)', 'Exit Reason', 'Shadow Outcome', 'Mode',
    ];
    const wsReal = workbook.addWorksheet('REAL TRADES');
    wsReal.addRow(tradeHeaders);
    for (const t of journal.completed_trades.filter((x) => x.phase === 'REAL_ELIGIBLE')) {
      wsReal.addRow([
        t.trade_id, formatEpochIst(t.opened_at_epoch), formatEpochIst(t.closed_at_epoch),
        t.direction, t.phase, t.lot_step + 1, t.quantity, t.trigger_price,
        t.entry_price, t.exit_price, t.gross_pnl, t.total_fees, t.funding_fee,
        t.net_pnl, t.exit_reason, t.shadow_outcome || '', t.supervision_mode,
      ]);
    }

    const wsObs = workbook.addWorksheet('OBSERVATION');
    wsObs.addRow(tradeHeaders);
    for (const t of journal.completed_trades.filter((x) => x.phase === 'OBSERVATION')) {
      wsObs.addRow([
        t.trade_id, formatEpochIst(t.opened_at_epoch), formatEpochIst(t.closed_at_epoch),
        t.direction, t.phase, t.lot_step + 1, t.quantity, t.trigger_price,
        t.entry_price, t.exit_price, t.gross_pnl, t.total_fees, t.funding_fee,
        t.net_pnl, t.exit_reason, t.shadow_outcome || '', t.supervision_mode,
      ]);
    }

    const wsCancel = workbook.addWorksheet('CANCELLED SIGNALS');
    wsCancel.addRow([
      'Cancel ID', 'Timestamp (IST)', 'Candle (IST)', 'Direction', 'Trigger',
      'Reason', 'Phase', 'Lot Step', 'Mark Price', 'EMA 200 High', 'EMA 200 Low',
    ]);
    for (const c of journal.cancelled_records) {
      wsCancel.addRow([
        c.cancel_id, formatEpochIst(c.timestamp_epoch), formatEpochIst(c.candle_time),
        c.direction, c.trigger_price, c.reason, c.phase, c.lot_step + 1,
        c.mark_price ?? '', c.ema_200_high ?? '', c.ema_200_low ?? '',
      ]);
    }

    res.setHeader(
      'Content-Type',
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    );
    res.setHeader('Content-Disposition', 'attachment; filename="GoldBot_Strategy_Sheet.xlsx"');
    await workbook.xlsx.write(res);
    res.end();
  });

  // Safe escaped HTML report
  app.get('/api/exports/html', async (_req: Request, res: Response) => {
    const journal = await getJournalForExport();
    const renderTrades = (title: string, items: CompletedTradeView[]) => {
      if (!items.length) {
        return `<section><h2>${escapeHtml(title)}</h2><p class="empty">No recorded trades.</p></section>`;
      }
      const rows = items
        .map(
          (t) =>
            `<tr><td>${escapeHtml(t.trade_id)}</td><td>${escapeHtml(formatEpochIst(t.closed_at_epoch))}</td><td>${escapeHtml(t.direction)}</td><td>${escapeHtml(t.quantity)}</td><td>${escapeHtml(t.entry_price)}</td><td>${escapeHtml(t.exit_price)}</td><td>${escapeHtml(t.gross_pnl)}</td><td>${escapeHtml(t.total_fees)}</td><td>${escapeHtml(t.net_pnl)}</td><td>${escapeHtml(t.exit_reason)}</td></tr>`,
        )
        .join('');
      return `<section><h2>${escapeHtml(title)}</h2><table><thead><tr><th>ID</th><th>Closed (IST)</th><th>Dir</th><th>Qty</th><th>Entry</th><th>Exit</th><th>Gross</th><th>Fees</th><th>Net</th><th>Reason</th></tr></thead><tbody>${rows}</tbody></table></section>`;
    };

    const htmlDoc = `<!doctype html><html lang="en"><head><meta charset="utf-8"/><title>GoldBot Trade Journal Dashboard</title><style>body{font-family:system-ui,sans-serif;background:#0b0f17;color:#e6ecf5;margin:0;padding:32px}h1{margin:0 0 8px}p{color:#94a3b8}table{width:100%;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums;margin-bottom:24px}th,td{padding:10px 12px;border-bottom:1px solid #1e293b;text-align:left}th{color:#94a3b8;background:#111827}.empty{color:#64748b}</style></head><body><h1>GoldBot Trade Journal Dashboard</h1><p>Paper-trading audit report (Asia/Kolkata). TRADING_MODE=PAPER_ONLY. Python Engine Connected: ${escapeHtml(journal.connected)}</p>${renderTrades('Real-Eligible Trades', journal.completed_trades.filter((t) => t.phase === 'REAL_ELIGIBLE'))}${renderTrades('Observation Trades', journal.completed_trades.filter((t) => t.phase === 'OBSERVATION'))}</body></html>`;
    res.setHeader('Content-Type', 'text/html; charset=utf-8');
    res.setHeader('Content-Disposition', 'attachment; filename="GoldBot_Trade_Journal_Dashboard.html"');
    res.send(htmlDoc);
  });

  // Vite dev middleware or static dist serving
  if (process.env.NODE_ENV !== 'production') {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    const distDir = path.resolve(process.cwd(), 'dist');
    if (fs.existsSync(distDir)) {
      app.use(express.static(distDir));
      app.get('*', (_req: Request, res: Response) => {
        res.sendFile(path.join(distDir, 'index.html'));
      });
    }
  }

  const server = http.createServer(app);
  const wss = new WebSocketServer({ server, path: '/ws' });

  const broadcast = (payload: unknown) => {
    const text = JSON.stringify(payload);
    for (const client of wss.clients) {
      if (client.readyState === WebSocket.OPEN) {
        client.send(text);
      }
    }
  };

  wss.on('connection', async (socket) => {
    const engineRes = await callPythonEngine<EngineSnapshot>('GET', '/api/v1/state');
    const engineState = engineRes.ok
      ? { ...engineRes.data, engine_url_configured: true, connection_message: 'Connected to independent Python trading engine.' }
      : buildOfflineEngineSnapshot(engineRes.error);

    socket.send(
      JSON.stringify({
        type: 'init',
        market: cachedMarket,
        engine: engineState,
      }),
    );
  });

  // Boot real local Python 3.11 engine if no external PYTHON_ENGINE_URL is provided
  await ensureLocalPythonEngine();

  // Initial real market data boot + 15-second live polling loop
  await refreshLiveMarket();
  await refreshClosedCandles(true);

  setInterval(async () => {
    await ensureLocalPythonEngine();
    await refreshLiveMarket();
    await refreshClosedCandles(false);
    const engineRes = await callPythonEngine<EngineSnapshot>('GET', '/api/v1/state');
    const engineState = engineRes.ok
      ? {
          ...engineRes.data,
          engine_url_configured: true,
          connection_message: EXTERNAL_PYTHON_ENGINE_URL
            ? 'Connected to external Python FastAPI trading engine.'
            : 'Connected to local Python 3.11 engine (SQLite + paper-only).',
        }
      : buildOfflineEngineSnapshot(engineRes.error);

    broadcast({
      type: 'tick',
      market: cachedMarket,
      engine: engineState,
      ts: Math.floor(Date.now() / 1000),
    });
  }, POLL_INTERVAL_MS);

  server.listen(PORT, '0.0.0.0', () => {
    console.log(`[GoldBot] Node.js gateway listening on http://0.0.0.0:${PORT} (PAPER_ONLY)`);
  });
}

startServer().catch((err) => {
  console.error('[GoldBot] Fatal server startup error:', err);
  process.exit(1);
});
