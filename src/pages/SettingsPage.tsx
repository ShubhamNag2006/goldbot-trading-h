import type { EngineSnapshot, MarketSnapshot, SupervisionMode } from '../../shared/apiContracts.ts';
import { humanizeLabel } from '../lib/formatters.ts';

interface SettingsPageProps {
  market: MarketSnapshot;
  engine: EngineSnapshot;
  onChangeMode: (mode: SupervisionMode) => void;
}

export function SettingsPage({ market, engine, onChangeMode }: SettingsPageProps) {
  const cycleActive = Boolean(engine.open_position || engine.pending_order || engine.shadow_watch);

  return (
    <div className="space-y-6">
      {/* Safety Invariants */}
      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
        <h2 className="font-display text-sm font-semibold text-[#E6ECF5] mb-3">
          Non-Negotiable Paper-Trading Safety Lock
        </h2>
        <p className="text-xs text-[#64748B] mb-4">
          Enforced at the Python execution layer and Node.js gateway. No UI action can bypass these locks.
        </p>
        <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs font-mono">
          <div className="rounded-md bg-[#0E141F] border border-[#1E293B] p-3.5">
            <dt className="text-[#64748B]">TRADING_MODE</dt>
            <dd className="mt-1 text-[#22A06B]">PAPER_ONLY</dd>
          </div>
          <div className="rounded-md bg-[#0E141F] border border-[#1E293B] p-3.5">
            <dt className="text-[#64748B]">ALLOW_PRIVATE_ENDPOINTS</dt>
            <dd className="mt-1 text-[#D14343]">false</dd>
          </div>
          <div className="rounded-md bg-[#0E141F] border border-[#1E293B] p-3.5">
            <dt className="text-[#64748B]">ALLOW_ORDER_PLACEMENT</dt>
            <dd className="mt-1 text-[#D14343]">false</dd>
          </div>
          <div className="rounded-md bg-[#0E141F] border border-[#1E293B] p-3.5">
            <dt className="text-[#64748B]">ALLOW_LIVE_TRADING</dt>
            <dd className="mt-1 text-[#D14343]">false</dd>
          </div>
        </dl>
      </section>

      {/* Supervision Mode */}
      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div>
            <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">Supervision Mode</h2>
            <p className="text-xs text-[#64748B] mt-0.5">
              Unresolved MANUAL_APPROVAL proposals fail closed until explicitly approved or rejected.
            </p>
          </div>
          <span className="font-mono text-xs text-[#93A1B5]">{humanizeLabel(engine.supervision_mode)}</span>
        </div>
        <div className="flex flex-wrap gap-2">
          {(['AUTOMATIC', 'MANUAL_APPROVAL', 'MONITORING_ONLY'] as SupervisionMode[]).map((m) => (
            <button
              key={m}
              type="button"
              disabled={!engine.engine_connected}
              onClick={() => onChangeMode(m)}
              className={`px-4 py-2 text-xs font-medium rounded-md transition-colors disabled:opacity-40 ${
                engine.supervision_mode === m
                  ? 'bg-[#C9A24B] text-[#0B0F17]'
                  : 'bg-[#0E141F] border border-[#1E293B] text-[#93A1B5] hover:text-[#E6ECF5]'
              }`}
            >
              {humanizeLabel(m)}
            </button>
          ))}
        </div>
      </section>

      {/* Read-only Strategy Parameters */}
      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
        <div className="flex items-center justify-between gap-4 mb-3">
          <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">
            Verified Strategy &amp; Product Parameters
          </h2>
          <span className="text-xs text-[#93A1B5]">
            {cycleActive ? 'Locked (active cycle)' : 'Read-only rulebook'}
          </span>
        </div>
        <dl className="divide-y divide-[#1E293B] text-xs font-mono tabular-nums">
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Instrument / Timeframe</dt>
            <dd className="text-[#E6ECF5]">XAUTUSD Perpetual · 5m (300s UTC)</dd>
          </div>
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Contract Value (Live Verified)</dt>
            <dd className="text-[#E6ECF5]">{market.product?.contract_value || '0.001'} XAUT</dd>
          </div>
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Price Tick Size (Live Verified)</dt>
            <dd className="text-[#E6ECF5]">${market.product?.tick_size || '0.01'}</dd>
          </div>
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Simulated Taker Fee (vs Exchange Live)</dt>
            <dd className="text-[#E6ECF5]">
              0.05% sim ({market.product ? `${(Number(market.product.exchange_taker_commission_rate) * 100).toFixed(2)}% live` : '0.01% live'})
            </dd>
          </div>
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Entry Offset / Fixed TP &amp; SL</dt>
            <dd className="text-[#E6ECF5]">±$0.10 Stop-Market / ±$20.00</dd>
          </div>
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Mark Poll / Candle Close Delay</dt>
            <dd className="text-[#E6ECF5]">15s poll / +5s after close</dd>
          </div>
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Schedule ({market.session.dst_mode})</dt>
            <dd className="text-[#E6ECF5]">
              {market.session.weekly_open_ist} – {market.session.weekly_close_ist}
            </dd>
          </div>
          <div className="py-2.5 flex justify-between">
            <dt className="text-[#64748B]">Google Sheet Sync Target</dt>
            <dd className="text-[#E6ECF5]">200EMA PIPELINE (server credentials only)</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
