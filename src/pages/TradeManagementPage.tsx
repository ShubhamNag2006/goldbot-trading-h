import type { EngineSnapshot, MarketSnapshot, SupervisionMode } from '../../shared/apiContracts.ts';
import {
  computeUnrealizedPnl,
  formatIstFromEpoch,
  formatPrice,
  formatUsdSigned,
  humanizeLabel,
} from '../lib/formatters.ts';

interface TradeManagementPageProps {
  engine: EngineSnapshot;
  market: MarketSnapshot;
  onStartEngine: () => void;
  onPauseEntries: () => void;
  onResumeEntries: () => void;
  onChangeMode: (mode: SupervisionMode) => void;
}

export function TradeManagementPage({
  engine,
  market,
  onStartEngine,
  onPauseEntries,
  onResumeEntries,
  onChangeMode,
}: TradeManagementPageProps) {
  const pos = engine.open_position;
  const ord = engine.pending_order;
  const unrealized = pos
    ? computeUnrealizedPnl(pos.direction, pos.entry_price, market.mark_price, pos.quantity, pos.contract_value)
    : null;

  return (
    <div className="space-y-6">
      {/* Operator Supervision Controls */}
      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <h2 className="font-display text-base font-semibold text-[#E6ECF5]">Hybrid Supervision Controls</h2>
            <p className="text-xs text-[#64748B] mt-0.5">
              Pausing new entries never abandons management of an open paper position or weekend shadow watch.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={!engine.engine_connected}
              onClick={onStartEngine}
              className="px-3.5 py-2 text-xs font-medium rounded-md border border-[#2B3A50] text-[#E6ECF5] hover:bg-[#172133] disabled:opacity-40"
            >
              Start Engine
            </button>
            <button
              type="button"
              disabled={!engine.engine_connected}
              onClick={engine.entries_paused ? onResumeEntries : onPauseEntries}
              className={`px-3.5 py-2 text-xs font-medium rounded-md text-white disabled:opacity-40 ${
                engine.entries_paused ? 'bg-[#22A06B] hover:bg-[#1A8458]' : 'bg-[#D14343] hover:bg-[#B83232]'
              }`}
            >
              {engine.entries_paused ? 'Resume Entries' : 'Pause New Entries'}
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-[#1E293B]">
          <span className="text-xs text-[#64748B] mr-2">Supervision mode:</span>
          {(['AUTOMATIC', 'MANUAL_APPROVAL', 'MONITORING_ONLY'] as SupervisionMode[]).map((mode) => {
            const active = engine.supervision_mode === mode;
            return (
              <button
                key={mode}
                type="button"
                disabled={!engine.engine_connected}
                onClick={() => onChangeMode(mode)}
                className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors disabled:opacity-40 ${
                  active
                    ? 'bg-[#C9A24B] text-[#0B0F17]'
                    : 'bg-[#141D2B] text-[#93A1B5] hover:text-[#E6ECF5] border border-[#1E293B]'
                }`}
              >
                {humanizeLabel(mode)}
              </button>
            );
          })}
        </div>
      </section>

      {/* Active Position & Pending Order */}
      <section className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <h3 className="font-display text-sm font-semibold text-[#E6ECF5] mb-4">Open Paper Position</h3>
          {pos ? (
            <dl className="divide-y divide-[#1E293B] text-xs font-mono tabular-nums">
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Direction / Phase</dt>
                <dd className={pos.direction === 'BUY' ? 'text-[#22A06B]' : 'text-[#D14343]'}>
                  {pos.direction} · {pos.phase}
                </dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Quantity (lots)</dt>
                <dd className="text-[#E6ECF5]">{pos.quantity} (× {pos.contract_value} XAUT)</dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Trigger / Fill Entry</dt>
                <dd className="text-[#E6ECF5]">
                  {formatPrice(pos.trigger_price)} / {formatPrice(pos.entry_price)}
                </dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Take Profit / Stop Loss</dt>
                <dd className="text-[#E6ECF5]">
                  {formatPrice(pos.tp_price)} / {formatPrice(pos.sl_price)}
                </dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Unrealized Gross P&amp;L</dt>
                <dd
                  className={
                    unrealized !== null && unrealized > 0
                      ? 'text-[#22A06B]'
                      : unrealized !== null && unrealized < 0
                        ? 'text-[#D14343]'
                        : 'text-[#E6ECF5]'
                  }
                >
                  {unrealized !== null ? formatUsdSigned(unrealized, 4) : '—'}
                </dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Opened (IST)</dt>
                <dd className="text-[#93A1B5]">{formatIstFromEpoch(pos.opened_at_epoch)}</dd>
              </div>
            </dl>
          ) : (
            <p className="text-xs text-[#64748B] py-6">
              No active open paper position. Maximum 1 concurrent trade cycle is enforced.
            </p>
          )}
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <h3 className="font-display text-sm font-semibold text-[#E6ECF5] mb-4">Pending Stop-Market Order</h3>
          {ord ? (
            <dl className="divide-y divide-[#1E293B] text-xs font-mono tabular-nums">
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Status</dt>
                <dd className="text-[#C9A24B]">{humanizeLabel(ord.status)}</dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Direction / Qty</dt>
                <dd className="text-[#E6ECF5]">
                  {ord.direction} · {ord.quantity} lots
                </dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Trigger Price</dt>
                <dd className="text-[#E6ECF5]">{formatPrice(ord.trigger_price)}</dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">TP / SL ($20 Fixed)</dt>
                <dd className="text-[#E6ECF5]">
                  {formatPrice(ord.tp_price)} / {formatPrice(ord.sl_price)}
                </dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Trails / Auto-Retries</dt>
                <dd className="text-[#93A1B5]">
                  {ord.trail_count} / {ord.retry_count}
                </dd>
              </div>
              <div className="py-2.5 flex justify-between">
                <dt className="text-[#64748B]">Created (IST)</dt>
                <dd className="text-[#93A1B5]">{formatIstFromEpoch(ord.created_at_epoch)}</dd>
              </div>
            </dl>
          ) : (
            <p className="text-xs text-[#64748B] py-6">
              No pending stop-market entry order. Safe auto-retry holds orders in PENDING_ORDER_SUBMIT when Mark Price already crosses the trigger.
            </p>
          )}
        </div>
      </section>
    </div>
  );
}
