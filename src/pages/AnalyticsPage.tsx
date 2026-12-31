import type { CompletedTradeView, EngineJournalResponse } from '../../shared/apiContracts.ts';
import { formatUsdSigned } from '../lib/formatters.ts';

interface AnalyticsPageProps {
  journal: EngineJournalResponse;
}

function summarize(trades: CompletedTradeView[]) {
  const valid = trades.filter((t) => Number.isFinite(Number(t.net_pnl)) && Number.isFinite(Number(t.gross_pnl)));
  const count = valid.length;
  const wins = valid.filter((t) => Number(t.net_pnl) > 0);
  const losses = valid.filter((t) => Number(t.net_pnl) <= 0);
  const gross = valid.reduce((a, t) => a + Number(t.gross_pnl), 0);
  const fees = valid.reduce((a, t) => a + Number(t.total_fees), 0);
  const net = valid.reduce((a, t) => a + Number(t.net_pnl), 0);
  const avgWin = wins.length ? wins.reduce((a, t) => a + Number(t.net_pnl), 0) / wins.length : null;
  const avgLoss = losses.length ? losses.reduce((a, t) => a + Number(t.net_pnl), 0) / losses.length : null;

  let peak = 0;
  let equity = 0;
  let maxDd = 0;
  for (const t of [...valid].sort((a, b) => a.closed_at_epoch - b.closed_at_epoch)) {
    equity += Number(t.net_pnl);
    if (equity > peak) peak = equity;
    const dd = peak - equity;
    if (dd > maxDd) maxDd = dd;
  }

  return {
    count,
    wins: wins.length,
    losses: losses.length,
    winRate: count ? (wins.length / count) * 100 : null,
    gross,
    fees,
    net,
    avgWin,
    avgLoss,
    maxDd,
  };
}

export function AnalyticsPage({ journal }: AnalyticsPageProps) {
  const all = summarize(journal.completed_trades);
  const obs = summarize(journal.completed_trades.filter((t) => t.phase === 'OBSERVATION'));
  const real = summarize(journal.completed_trades.filter((t) => t.phase === 'REAL_ELIGIBLE'));

  const monthlyMap = new Map<string, { trades: number; net: number; fees: number }>();
  for (const t of journal.completed_trades) {
    const dt = new Date(t.closed_at_epoch * 1000);
    const key = dt.toISOString().slice(0, 7);
    const prev = monthlyMap.get(key) || { trades: 0, net: 0, fees: 0 };
    monthlyMap.set(key, {
      trades: prev.trades + 1,
      net: prev.net + Number(t.net_pnl),
      fees: prev.fees + Number(t.total_fees),
    });
  }
  const monthlyRows = Array.from(monthlyMap.entries()).sort((a, b) => b[0].localeCompare(a[0]));

  if (all.count === 0) {
    return (
      <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-10 text-center space-y-2">
        <h2 className="font-display text-base font-semibold text-[#E6ECF5]">Insufficient Complete Trade Records</h2>
        <p className="text-sm text-[#64748B] max-w-lg mx-auto">
          GoldBot refuses to calculate win rate, drawdown, or monthly performance from missing, incomplete, or fabricated records. Statistics will populate automatically as verified paper trades close.
        </p>
      </div>
    );
  }

  const statCards = [
    { label: 'Total Trades', value: String(all.count) },
    { label: 'Wins / Losses', value: `${all.wins} / ${all.losses}` },
    { label: 'Win Rate', value: all.winRate !== null ? `${all.winRate.toFixed(1)}%` : '—' },
    { label: 'Gross P&L', value: formatUsdSigned(all.gross, 4) },
    { label: 'Total Fees', value: `$${all.fees.toFixed(4)}` },
    { label: 'Net P&L', value: formatUsdSigned(all.net, 4) },
    { label: 'Average Win', value: all.avgWin !== null ? formatUsdSigned(all.avgWin, 4) : '—' },
    { label: 'Average Loss', value: all.avgLoss !== null ? formatUsdSigned(all.avgLoss, 4) : '—' },
    { label: 'Maximum Drawdown', value: `$${all.maxDd.toFixed(4)}` },
  ];

  return (
    <div className="space-y-6">
      <section className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        {statCards.map((c) => (
          <div key={c.label} className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
            <div className="text-xs text-[#64748B]">{c.label}</div>
            <div className="mt-2 font-mono text-xl font-semibold text-[#E6ECF5] tabular-nums">{c.value}</div>
          </div>
        ))}
      </section>

      <section className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <h2 className="font-display text-sm font-semibold text-[#E6ECF5] mb-3">Observation Statistics</h2>
          <dl className="divide-y divide-[#1E293B] text-xs font-mono tabular-nums">
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Trades</dt><dd>{obs.count}</dd></div>
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Win Rate</dt><dd>{obs.winRate !== null ? `${obs.winRate.toFixed(1)}%` : '—'}</dd></div>
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Net P&amp;L</dt><dd>{formatUsdSigned(obs.net, 4)}</dd></div>
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Fees</dt><dd>${obs.fees.toFixed(4)}</dd></div>
          </dl>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <h2 className="font-display text-sm font-semibold text-[#E6ECF5] mb-3">Real-Eligible Statistics</h2>
          <dl className="divide-y divide-[#1E293B] text-xs font-mono tabular-nums">
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Trades</dt><dd>{real.count}</dd></div>
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Win Rate</dt><dd>{real.winRate !== null ? `${real.winRate.toFixed(1)}%` : '—'}</dd></div>
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Net P&amp;L</dt><dd>{formatUsdSigned(real.net, 4)}</dd></div>
            <div className="py-2 flex justify-between"><dt className="text-[#64748B]">Fees</dt><dd>${real.fees.toFixed(4)}</dd></div>
          </dl>
        </div>
      </section>

      <section className="rounded-lg border border-[#1E293B] bg-[#101722] overflow-x-auto">
        <div className="px-5 py-4 border-b border-[#1E293B]">
          <h2 className="font-display text-sm font-semibold text-[#E6ECF5]">Monthly Performance (UTC)</h2>
        </div>
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-[#1E293B] text-[#64748B]">
              <th className="px-4 py-3 text-left font-medium">Month</th>
              <th className="px-4 py-3 text-right font-medium">Trades</th>
              <th className="px-4 py-3 text-right font-medium">Fees</th>
              <th className="px-4 py-3 text-right font-medium">Net P&amp;L</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1E293B] font-mono tabular-nums">
            {monthlyRows.map(([month, data]) => (
              <tr key={month}>
                <td className="px-4 py-2.5 text-[#CBD5E1]">{month}</td>
                <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{data.trades}</td>
                <td className="px-4 py-2.5 text-right text-[#93A1B5]">${data.fees.toFixed(4)}</td>
                <td className={`px-4 py-2.5 text-right font-semibold ${data.net >= 0 ? 'text-[#22A06B]' : 'text-[#D14343]'}`}>
                  {formatUsdSigned(data.net, 4)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
