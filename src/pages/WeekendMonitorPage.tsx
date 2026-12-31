import type { EngineJournalResponse, EngineSnapshot, MarketSnapshot } from '../../shared/apiContracts.ts';
import { formatIstFromEpoch, formatPrice, formatUsdSigned, humanizeLabel } from '../lib/formatters.ts';

interface WeekendMonitorPageProps {
  market: MarketSnapshot;
  engine: EngineSnapshot;
  journal: EngineJournalResponse;
}

export function WeekendMonitorPage({ market, engine, journal }: WeekendMonitorPageProps) {
  const sw = engine.shadow_watch;
  const satTrades = journal.completed_trades.filter(
    (t) =>
      t.exit_reason === 'SATURDAY_FORCE_CLOSE_PROFIT' ||
      t.exit_reason === 'SATURDAY_FORCE_CLOSE_SHADOW',
  );

  return (
    <div className="space-y-6">
      <section className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Active DST Regime</div>
          <div className="mt-2 font-display text-lg font-semibold text-[#E6ECF5]">
            US {market.session.dst_mode}
          </div>
          <div className="mt-1 text-xs text-[#93A1B5]">Computed dynamically via America/New_York</div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Saturday Force-Close Window</div>
          <div className="mt-2 font-mono text-base font-semibold text-[#E6ECF5]">
            {market.session.weekly_close_ist}
          </div>
          <div className="mt-1 text-xs text-[#93A1B5]">Reopens {market.session.weekly_open_ist}</div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Daily Rollover Break (Tue–Fri)</div>
          <div className="mt-2 font-mono text-base font-semibold text-[#E6ECF5]">
            {market.session.daily_rollover_ist}
          </div>
          <div className="mt-1 text-xs text-[#93A1B5]">Excludes 12 bars · keeps positions open</div>
        </div>
      </section>

      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
        <h2 className="font-display text-sm font-semibold text-[#E6ECF5] mb-3">
          Active Weekend Shadow Watch
        </h2>
        {sw ? (
          <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs font-mono tabular-nums">
            <div>
              <dt className="text-[#64748B]">Status / Direction</dt>
              <dd className="mt-1 text-[#C9A24B]">
                {humanizeLabel(sw.status)} · {sw.direction}
              </dd>
            </div>
            <div>
              <dt className="text-[#64748B]">Original Entry / Trigger</dt>
              <dd className="mt-1 text-[#E6ECF5]">
                {formatPrice(sw.original_entry_price)} / {formatPrice(sw.original_trigger_price)}
              </dd>
            </div>
            <div>
              <dt className="text-[#64748B]">Preserved TP / SL</dt>
              <dd className="mt-1 text-[#E6ECF5]">
                {formatPrice(sw.tp_price)} / {formatPrice(sw.sl_price)}
              </dd>
            </div>
            <div>
              <dt className="text-[#64748B]">Actual Saturday Close P&amp;L</dt>
              <dd className="mt-1 text-[#D14343]">{formatUsdSigned(sw.actual_close_net_pnl, 4)}</dd>
            </div>
          </dl>
        ) : (
          <p className="text-xs text-[#64748B]">
            No active weekend shadow watch plan. Positions closing flat or negative on Saturday automatically enter WEEKEND_SHADOW_WATCH until Monday opening resolves the preserved $20 TP/SL levels.
          </p>
        )}
      </section>

      <section className="rounded-lg border border-[#1E293B] bg-[#101722] overflow-x-auto">
        <div className="px-5 py-4 border-b border-[#1E293B]">
          <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">Saturday Force-Close History</h2>
        </div>
        {satTrades.length > 0 ? (
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-[#1E293B] text-[#64748B]">
                <th className="px-4 py-3 text-left font-medium">Closed (IST)</th>
                <th className="px-4 py-3 text-left font-medium">Direction</th>
                <th className="px-4 py-3 text-right font-medium">Entry / Close</th>
                <th className="px-4 py-3 text-right font-medium">Original TP / SL</th>
                <th className="px-4 py-3 text-right font-medium">Actual Net P&amp;L</th>
                <th className="px-4 py-3 text-left font-medium">Shadow Outcome</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1E293B] font-mono tabular-nums">
              {satTrades.map((t) => (
                <tr key={t.trade_id} className="hover:bg-[#141D2B]">
                  <td className="px-4 py-2.5 text-[#CBD5E1]">{formatIstFromEpoch(t.closed_at_epoch)}</td>
                  <td className={t.direction === 'BUY' ? 'px-4 py-2.5 text-[#22A06B]' : 'px-4 py-2.5 text-[#D14343]'}>
                    {t.direction}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#E6ECF5]">
                    {formatPrice(t.entry_price)} / {formatPrice(t.exit_price)}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#93A1B5]">
                    {formatPrice(t.tp_price)} / {formatPrice(t.sl_price)}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatUsdSigned(t.net_pnl, 4)}</td>
                  <td className="px-4 py-2.5 text-[#93A1B5]">{humanizeLabel(t.shadow_outcome)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="p-8 text-center text-xs text-[#64748B]">
            No Saturday force-close executions recorded yet.
          </div>
        )}
      </section>
    </div>
  );
}
