import type {
  CandlePoint,
  EngineJournalResponse,
  EngineSnapshot,
  MarketSnapshot,
  SignalView,
  SupervisionMode,
} from '../../shared/apiContracts.ts';

export async function fetchMarketSnapshot(): Promise<MarketSnapshot> {
  const res = await fetch('/api/market/snapshot');
  if (!res.ok) throw new Error('Failed to load live market snapshot');
  return res.json();
}

export async function fetchMarketCandles(
  limit = 250,
): Promise<{ source: string; candles: CandlePoint[]; signals: SignalView[]; note: string }> {
  const res = await fetch(`/api/market/candles?limit=${limit}`);
  if (!res.ok) throw new Error('Failed to load market candles');
  return res.json();
}

export async function fetchEngineState(): Promise<EngineSnapshot> {
  const res = await fetch('/api/engine/state');
  if (!res.ok) throw new Error('Failed to load engine state');
  return res.json();
}

export async function fetchEngineJournal(): Promise<EngineJournalResponse> {
  const res = await fetch('/api/engine/journal');
  if (!res.ok) throw new Error('Failed to load trading journal');
  return res.json();
}

export type OperatorActionPayload =
  | { action: 'start' }
  | { action: 'pause'; reason?: string }
  | { action: 'resume' }
  | { action: 'mode'; mode: SupervisionMode }
  | { action: 'approve'; proposal_id: string; note?: string }
  | { action: 'reject'; proposal_id: string; note?: string }
  | { action: 'sync_sheets' }
  | { action: 'generate_exports' };

export async function sendOperatorAction(
  payload: OperatorActionPayload,
  passcode?: string,
): Promise<{ ok: boolean; error?: string; result?: unknown }> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (passcode) headers['X-Operator-Passcode'] = passcode;
  const res = await fetch('/api/engine/action', {
    method: 'POST',
    headers,
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
  if (!res.ok) {
    return { ok: false, error: data?.error || `Request failed (${res.status})` };
  }
  return data;
}
