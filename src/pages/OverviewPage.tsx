import type {
  CandlePoint,
  EngineJournalResponse,
  EngineSnapshot,
  MarketSnapshot,
  SignalView,
} from '../../shared/apiContracts.ts';
import { CandlestickChart } from '../components/CandlestickChart.tsx';
import {
  computeUnrealizedPnl,
  formatIstFromEpoch,
  formatPrice,
  formatUsdSigned,
  humanizeLabel,
} from '../lib/formatters.ts';

interface OverviewPageProps {
  market: MarketSnapshot;
  engine: EngineSnapshot;
  candles: CandlePoint[];
  signals: SignalView[];
  journal: EngineJournalResponse;
  onNavigate: (page: 'live-market' | 'signals' | 'trades' | 'health') => void;
}

export function OverviewPage({
  market,
  engine,
  candles,
  signals,
  journal,
  onNavigate,
}: OverviewPageProps) {
  const obsPnl = Number(engine.observation_realized_pnl || 0);
  const realPnl = Number(engine.real_eligible_realized_pnl || 0);
  const totalNet = obsPnl + realPnl;
  const latestSignal = signals[0] || null;
  const unrealized = engine.open_position
    ? computeUnrealizedPnl(
        engine.open_position.direction,
        engine.open_position.entry_price,
        market.mark_price,
        engine.open_position.quantity,
        engine.open_position.contract_value,
      )
    : null;

  return (
    <div className="space-y-6">
      {!engine.engine_connected && (
        <div className="rounded-lg border border-[#3B2E17] bg-[#16120B] px-5 py-3.5 text-sm text-[#D9A74A] flex flex-wrap items-center justify-between gap-3">
          <span>
            Live market data is active from Delta Exchange India. Independent Python trading engine is currently offline — no trades are executed in browser JavaScript.
          </span>
          <button
            type="button"
            onClick={() => onNavigate('health')}
            className="text-xs font-medium underline underline-offset-4 hover:text-[#F0C775] whitespace-nowrap"
          >
            Inspect connection
          </button>
        </div>
      )}

      {/* Primary KPI Row */}
      <section className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Live Mark Price · XAUTUSD</div>
          <div className="mt-2 font-mono text-2xl font-semibold text-[#E6ECF5] tabular-nums">
            {formatPrice(market.mark_price, 2)}
          </div>
          <div className="mt-2 text-xs text-[#93A1B5] flex items-center gap-1.5 font-mono tabular-nums">
            <span>Spot {formatPrice(market.spot_price, 2)}</span>
            <span aria-hidden="true">·</span>
            <span>{market.api_ok ? 'Delta Public' : 'Feed Error'}</span>
          </div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">EMA 200 Band · MARK 5m</div>
          <div className="mt-2 font-mono text-lg font-semibold text-[#E6ECF5] tabular-nums">
            {formatPrice(engine.ema_200_high, 2)} / {formatPrice(engine.ema_200_low, 2)}
          </div>
          <div className="mt-2 text-xs text-[#93A1B5]">
            {engine.ema_cross_paused
              ? 'Cross guard active'
              : engine.ema_ready
                ? `Warmed (${engine.ema_warmup_count} bars)`
                : 'Warming EMA buffer'}
          </div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Market Session · {market.session.dst_mode}</div>
          <div className="mt-2 font-display text-lg font-semibold text-[#E6ECF5]">
            {humanizeLabel(market.session.status)}
          </div>
          <div className="mt-2 font-mono text-xs text-[#93A1B5] tabular-nums">
            {market.session.ist_timestamp}
          </div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Net Simulated P&amp;L</div>
          <div
            className={`mt-2 font-mono text-2xl font-semibold tabular-nums ${
              totalNet > 0 ? 'text-[#22A06B]' : totalNet < 0 ? 'text-[#D14343]' : 'text-[#E6ECF5]'
            }`}
          >
            {formatUsdSigned(totalNet, 4)}
          </div>
          <div className="mt-2 text-xs text-[#93A1B5] font-mono tabular-nums">
            Obs {formatUsdSigned(obsPnl, 2)} · Real {formatUsdSigned(realPnl, 2)}
          </div>
        </div>
      </section>

      {/* Main Chart + Operational State */}
      <section className="grid grid-cols-1 xl:grid-cols-3 gap-6 items-start">
        <div className="xl:col-span-2 space-y-3">
          <div className="flex items-center justify-between gap-4">
            <div>
              <h2 className="font-display text-base font-semibold text-[#E6ECF5]">
                MARK:XAUTUSD 5-Minute Structure
              </h2>
              <p className="text-xs text-[#64748B]">
                Closed candles · EMA 200 High (gold) &amp; Low (slate blue) · Live Mark line
              </p>
            </div>
            <button
              type="button"
              onClick={() => onNavigate('live-market')}
              className="text-xs font-medium text-[#C9A24B] hover:underline underline-offset-4 whitespace-nowrap"
            >
              Expand chart
            </button>
          </div>
          <CandlestickChart
            candles={candles}
            markPrice={market.mark_price}
            pendingOrder={engine.pending_order}
            openPosition={engine.open_position}
            height={380}
          />
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] divide-y divide-[#1E293B]">
          <div className="px-5 py-4">
            <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">Engine Status</h2>
            <p className="mt-1 font-mono text-xs text-[#93A1B5]">
              {humanizeLabel(engine.engine_status)} · {humanizeLabel(engine.supervision_mode)}
            </p>
          </div>

          <div className="px-5 py-3.5 flex items-center justify-between text-xs">
            <span className="text-[#64748B]">Phase &amp; Lots</span>
            <span className="font-mono text-[#E6ECF5] tabular-nums">
              {engine.cycle_phase === 'REAL_ELIGIBLE' ? 'Real-Eligible' : 'Observation'} · {engine.current_quantity} lots
            </span>
          </div>
          <div className="px-5 py-3.5 flex items-center justify-between text-xs">
            <span className="text-[#64748B]">Observation Losses</span>
            <span className="font-mono text-[#E6ECF5] tabular-nums">{engine.observation_losses} / 3</span>
          </div>
          <div className="px-5 py-3.5 flex items-center justify-between text-xs">
            <span className="text-[#64748B]">Lot Step</span>
            <span className="font-mono text-[#E6ECF5] tabular-nums">
              Step {engine.lot_step + 1} of {engine.lot_sequence.length}
            </span>
          </div>
          <div className="px-5 py-3.5 flex items-center justify-between text-xs">
            <span className="text-[#64748B]">EMA Retest Lock</span>
            <span className={`font-mono ${engine.awaiting_ema_band_touch ? 'text-[#D99126]' : 'text-[#93A1B5]'}`}>
              {engine.awaiting_ema_band_touch ? 'Locked' : 'Unlocked'}
            </span>
          </div>
          <div className="px-5 py-3.5 flex items-center justify-between text-xs">
            <span className="text-[#64748B]">Active Position</span>
            <span className="font-mono text-[#E6ECF5] tabular-nums">
              {engine.open_position
                ? `${engine.open_position.direction} ${engine.open_position.quantity} (${unrealized !== null ? formatUsdSigned(unrealized, 2) : '—'})`
                : 'None'}
            </span>
          </div>
          <div className="px-5 py-3.5 flex items-center justify-between text-xs">
            <span className="text-[#64748B]">Pending Order</span>
            <span className="font-mono text-[#E6ECF5] tabular-nums">
              {engine.pending_order
                ? `${engine.pending_order.direction} @ ${formatPrice(engine.pending_order.trigger_price)}`
                : 'None'}
            </span>
          </div>
          <div className="px-5 py-3.5 flex items-center justify-between text-xs">
            <span className="text-[#64748B]">Market-Data Health</span>
            <span className={`font-mono ${market.api_ok && !market.stale_warning ? 'text-[#22A06B]' : 'text-[#D99126]'}`}>
              {market.api_ok ? (market.stale_warning ? 'Stale >120s' : 'Nominal') : 'Disconnected'}
            </span>
          </div>
        </div>
      </section>

      {/* Latest Signal & Recent Events */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">Latest Detected Signal</h2>
            <button
              type="button"
              onClick={() => onNavigate('signals')}
              className="text-xs text-[#C9A24B] hover:underline underline-offset-4"
            >
              View all
            </button>
          </div>
          {latestSignal ? (
            <div className="space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <span className="text-[#64748B]">Direction</span>
                <span
                  className={`font-mono font-semibold ${
                    latestSignal.direction === 'BUY' ? 'text-[#22A06B]' : 'text-[#D14343]'
                  }`}
                >
                  {latestSignal.direction}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#64748B]">Candle (IST)</span>
                <span className="font-mono text-[#E6ECF5] tabular-nums">
                  {formatIstFromEpoch(latestSignal.candle_time)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#64748B]">Reference Trigger</span>
                <span className="font-mono text-[#E6ECF5] tabular-nums">
                  {formatPrice(latestSignal.trigger_price, 2)}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[#64748B]">Source</span>
                <span className="font-mono text-[#93A1B5]">
                  {latestSignal.source === 'PYTHON_ENGINE' ? 'Python Engine' : 'Read-Only Candle Match'}
                </span>
              </div>
            </div>
          ) : (
            <p className="text-xs text-[#64748B]">No qualifying closed candles in the current chart window.</p>
          )}
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="flex items-center justify-between mb-4">
            <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">Recent Engine Journal</h2>
            <button
              type="button"
              onClick={() => onNavigate('trades')}
              className="text-xs text-[#C9A24B] hover:underline underline-offset-4"
            >
              Trade desk
            </button>
          </div>
          {journal.events.length > 0 ? (
            <ul className="divide-y divide-[#1E293B]">
              {journal.events.slice(-4).reverse().map((ev) => (
                <li key={ev.event_id} className="py-2 first:pt-0 last:pb-0 text-xs">
                  <div className="text-[#E6ECF5]">{ev.message}</div>
                  <div className="mt-0.5 font-mono text-[11px] text-[#64748B] tabular-nums">
                    {formatIstFromEpoch(ev.timestamp_epoch)} · {humanizeLabel(ev.event_type)}
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-[#64748B]">
              Engine journal events will appear here once the Python engine service is running and connected.
            </p>
          )}
        </div>
      </section>
    </div>
  );
}
