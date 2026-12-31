import { useState } from 'react';
import { Download } from 'lucide-react';
import type { EngineJournalResponse } from '../../shared/apiContracts.ts';
import { formatIstFromEpoch, formatPrice, formatUsdSigned, humanizeLabel } from '../lib/formatters.ts';

interface TradeJournalPageProps {
  journal: EngineJournalResponse;
  onSyncSheets: () => void;
  engineConnected: boolean;
}

export function TradeJournalPage({ journal, onSyncSheets, engineConnected }: TradeJournalPageProps) {
  const [tab, setTab] = useState<'ALL' | 'REAL' | 'OBSERVATION' | 'CANCELLED'>('ALL');
  const trades = journal.completed_trades.filter((t) => {
    if (tab === 'REAL') return t.phase === 'REAL_ELIGIBLE';
    if (tab === 'OBSERVATION') return t.phase === 'OBSERVATION';
    return tab === 'ALL';
  });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-1 p-1 rounded-md bg-[#101722] border border-[#1E293B]">
          {(['ALL', 'REAL', 'OBSERVATION', 'CANCELLED'] as const).map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTab(t)}
              className={`px-3 py-1 text-xs font-medium rounded transition-colors ${
                tab === t ? 'bg-[#1C283C] text-[#E6ECF5]' : 'text-[#64748B] hover:text-[#CBD5E1]'
              }`}
            >
              {t === 'ALL' ? 'All Trades' : t === 'REAL' ? 'Real Trades' : humanizeLabel(t)}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <a
            href="/api/exports/csv/real"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#CBD5E1] border border-[#1E293B] rounded-md hover:bg-[#172133]"
          >
            <Download className="h-3.5 w-3.5" /> Real CSV
          </a>
          <a
            href="/api/exports/csv/observation"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#CBD5E1] border border-[#1E293B] rounded-md hover:bg-[#172133]"
          >
            <Download className="h-3.5 w-3.5" /> Obs CSV
          </a>
          <a
            href="/api/exports/csv/cancelled"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#CBD5E1] border border-[#1E293B] rounded-md hover:bg-[#172133]"
          >
            <Download className="h-3.5 w-3.5" /> Cancelled CSV
          </a>
          <a
            href="/api/exports/xlsx"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#CBD5E1] border border-[#1E293B] rounded-md hover:bg-[#172133]"
          >
            <Download className="h-3.5 w-3.5" /> Strategy Excel
          </a>
          <a
            href="/api/exports/html"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#CBD5E1] border border-[#1E293B] rounded-md hover:bg-[#172133]"
          >
            <Download className="h-3.5 w-3.5" /> HTML Report
          </a>
          <button
            type="button"
            disabled={!engineConnected}
            onClick={onSyncSheets}
            className="px-3 py-1.5 text-xs font-medium rounded-md bg-[#172133] border border-[#2B3A50] text-[#E6ECF5] hover:bg-[#1F2C44] disabled:opacity-40"
          >
            Sync 200EMA PIPELINE
          </button>
        </div>
      </div>

      {tab === 'CANCELLED' ? (
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] overflow-x-auto">
          {journal.cancelled_records.length > 0 ? (
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-[#1E293B] text-[#64748B]">
                  <th className="px-4 py-3 text-left font-medium">Timestamp (IST)</th>
                  <th className="px-4 py-3 text-left font-medium">Direction</th>
                  <th className="px-4 py-3 text-right font-medium">Trigger</th>
                  <th className="px-4 py-3 text-left font-medium">Reason</th>
                  <th className="px-4 py-3 text-left font-medium">Phase</th>
                  <th className="px-4 py-3 text-right font-medium">Mark Price</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E293B] font-mono tabular-nums">
                {journal.cancelled_records.map((c) => (
                  <tr key={c.cancel_id} className="hover:bg-[#141D2B]">
                    <td className="px-4 py-2.5 text-[#CBD5E1] whitespace-nowrap">
                      {formatIstFromEpoch(c.timestamp_epoch)}
                    </td>
                    <td className={c.direction === 'BUY' ? 'px-4 py-2.5 text-[#22A06B]' : 'px-4 py-2.5 text-[#D14343]'}>
                      {c.direction}
                    </td>
                    <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatPrice(c.trigger_price)}</td>
                    <td className="px-4 py-2.5 text-[#93A1B5]">{humanizeLabel(c.reason)}</td>
                    <td className="px-4 py-2.5 text-[#64748B]">{humanizeLabel(c.phase)}</td>
                    <td className="px-4 py-2.5 text-right text-[#93A1B5]">{formatPrice(c.mark_price)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <div className="p-10 text-center text-sm text-[#64748B]">
              No cancelled signals recorded. GoldBot never populates fake trade or cancellation history.
            </div>
          )}
        </div>
      ) : (
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] overflow-x-auto">
          {trades.length > 0 ? (
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-[#1E293B] text-[#64748B]">
                  <th className="px-4 py-3 text-left font-medium">Closed (IST)</th>
                  <th className="px-4 py-3 text-left font-medium">Direction</th>
                  <th className="px-4 py-3 text-left font-medium">Phase</th>
                  <th className="px-4 py-3 text-right font-medium">Entry</th>
                  <th className="px-4 py-3 text-right font-medium">Exit</th>
                  <th className="px-4 py-3 text-right font-medium">Qty</th>
                  <th className="px-4 py-3 text-right font-medium">Gross P&amp;L</th>
                  <th className="px-4 py-3 text-right font-medium">Fees</th>
                  <th className="px-4 py-3 text-right font-medium">Net P&amp;L</th>
                  <th className="px-4 py-3 text-left font-medium">Exit Reason</th>
                  <th className="px-4 py-3 text-left font-medium">Mode</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1E293B] font-mono tabular-nums">
                {trades.map((t) => {
                  const net = Number(t.net_pnl);
                  return (
                    <tr key={t.trade_id} className="hover:bg-[#141D2B]">
                      <td className="px-4 py-2.5 text-[#CBD5E1] whitespace-nowrap">
                        {formatIstFromEpoch(t.closed_at_epoch)}
                      </td>
                      <td className={t.direction === 'BUY' ? 'px-4 py-2.5 text-[#22A06B]' : 'px-4 py-2.5 text-[#D14343]'}>
                        {t.direction}
                      </td>
                      <td className="px-4 py-2.5 text-[#93A1B5]">{humanizeLabel(t.phase)}</td>
                      <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatPrice(t.entry_price)}</td>
                      <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatPrice(t.exit_price)}</td>
                      <td className="px-4 py-2.5 text-right text-[#93A1B5]">{t.quantity}</td>
                      <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatUsdSigned(t.gross_pnl, 4)}</td>
                      <td className="px-4 py-2.5 text-right text-[#93A1B5]">${Number(t.total_fees).toFixed(4)}</td>
                      <td className={`px-4 py-2.5 text-right font-semibold ${net > 0 ? 'text-[#22A06B]' : net < 0 ? 'text-[#D14343]' : 'text-[#E6ECF5]'}`}>
                        {formatUsdSigned(t.net_pnl, 4)}
                      </td>
                      <td className="px-4 py-2.5 text-[#93A1B5] whitespace-nowrap">{humanizeLabel(t.exit_reason)}</td>
                      <td className="px-4 py-2.5 text-[#64748B] whitespace-nowrap">{humanizeLabel(t.supervision_mode)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : (
            <div className="p-10 text-center text-sm text-[#64748B]">
              No completed paper trades recorded yet. Connect the independent Python engine to begin recording live paper executions.
            </div>
          )}
        </div>
      )}
    </div>
  );
}
