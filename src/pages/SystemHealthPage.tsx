import type { EngineJournalResponse, EngineSnapshot, MarketSnapshot } from '../../shared/apiContracts.ts';
import { formatIstFromEpoch, humanizeLabel } from '../lib/formatters.ts';

interface SystemHealthPageProps {
  market: MarketSnapshot;
  engine: EngineSnapshot;
  journal: EngineJournalResponse;
  wsConnected: boolean;
}

export function SystemHealthPage({
  market,
  engine,
  journal,
  wsConnected,
}: SystemHealthPageProps) {
  const rows = [
    {
      label: 'Delta Exchange India Public API',
      value: market.api_ok ? 'Connected (Read-Only)' : 'Error',
      ok: market.api_ok,
    },
    {
      label: 'Dashboard WebSocket Stream',
      value: wsConnected ? 'Connected' : 'Reconnecting',
      ok: wsConnected,
    },
    {
      label: 'Last Mark Price Timestamp',
      value: market.timestamp_epoch ? formatIstFromEpoch(market.timestamp_epoch) : 'Unavailable',
      ok: !market.stale_warning,
    },
    {
      label: 'Stale-Price Guard (>120s)',
      value: market.stale_warning ? 'Warning — Skipping Evaluation' : 'Fresh',
      ok: !market.stale_warning,
    },
    {
      label: 'EMA 200 Calculation Status',
      value: engine.ema_ready ? `Ready (${engine.ema_warmup_count} valid bars)` : 'Warming Up',
      ok: engine.ema_ready,
    },
    {
      label: 'Python Engine Heartbeat',
      value: engine.engine_connected
        ? formatIstFromEpoch(engine.health.heartbeat_epoch)
        : 'Offline — Deploy /python_engine',
      ok: engine.engine_connected,
    },
    {
      label: 'Authoritative SQL Database',
      value: engine.health.db_ok ? 'Connected' : 'Awaiting Python Engine',
      ok: engine.health.db_ok,
    },
    {
      label: 'Crash Recovery Review',
      value: engine.recovery_review_required ? 'Operator Review Required' : 'Clear',
      ok: !engine.recovery_review_required,
    },
    {
      label: 'Current Market Session',
      value: `${humanizeLabel(market.session.status)} (${market.session.dst_mode})`,
      ok: true,
    },
  ];

  return (
    <div className="space-y-6">
      <div className="rounded-lg border border-[#1E293B] bg-[#101722] divide-y divide-[#1E293B]">
        {rows.map((r) => (
          <div key={r.label} className="px-5 py-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-[#93A1B5]">{r.label}</span>
            <span className={`font-mono tabular-nums ${r.ok ? 'text-[#22A06B]' : 'text-[#D99126]'}`}>
              {r.value}
            </span>
          </div>
        ))}
      </div>

      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5 space-y-2">
        <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">Diagnostic &amp; Connection Notes</h2>
        <p className="text-xs text-[#93A1B5] font-mono break-words">
          {market.error || engine.connection_message || 'No active errors.'}
        </p>
        {journal.events.length > 0 && (
          <ul className="mt-4 divide-y divide-[#1E293B] text-xs max-h-64 overflow-y-auto">
            {journal.events.slice(-15).reverse().map((ev) => (
              <li key={ev.event_id} className="py-2 flex flex-wrap justify-between gap-2">
                <span className="text-[#CBD5E1]">{ev.message}</span>
                <span className="font-mono text-[#64748B] tabular-nums">
                  {formatIstFromEpoch(ev.timestamp_epoch)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
