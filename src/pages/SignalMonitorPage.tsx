import { useState } from 'react';
import type { EngineSnapshot, SignalView } from '../../shared/apiContracts.ts';
import { formatIstFromEpoch, formatPrice, humanizeLabel } from '../lib/formatters.ts';

interface SignalMonitorPageProps {
  signals: SignalView[];
  engine: EngineSnapshot;
  onApprove: (proposalId: string) => void;
  onReject: (proposalId: string) => void;
}

export function SignalMonitorPage({
  signals,
  engine,
  onApprove,
  onReject,
}: SignalMonitorPageProps) {
  const [filter, setFilter] = useState<'ALL' | 'BUY' | 'SELL'>('ALL');
  const filtered = signals.filter((s) => filter === 'ALL' || s.direction === filter);
  const prop = engine.pending_proposal;

  return (
    <div className="space-y-6">
      {prop && prop.status === 'AWAITING_APPROVAL' && (
        <section className="rounded-lg border border-[#3B2E17] bg-[#15120C] p-5">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <h2 className="font-display text-base font-semibold text-[#E6ECF5]">
                Trade Proposal Awaiting Human Approval
              </h2>
              <p className="mt-1 text-xs text-[#93A1B5] font-mono tabular-nums">
                {prop.direction} · Trigger {formatPrice(prop.trigger_price)} · TP {formatPrice(prop.tp_price)} · SL{' '}
                {formatPrice(prop.sl_price)} · {prop.quantity} lots ({prop.phase})
              </p>
              <p className="mt-1 text-xs text-[#64748B]">
                Fail-closed policy active: unresolved proposals never auto-execute or change lot progression.
              </p>
            </div>
            <div className="flex items-center gap-3 shrink-0">
              <button
                type="button"
                onClick={() => onReject(prop.proposal_id)}
                className="px-4 py-2 text-xs font-medium rounded-md border border-[#D14343]/60 text-[#E57373] hover:bg-[#D14343]/15"
              >
                Reject
              </button>
              <button
                type="button"
                onClick={() => onApprove(prop.proposal_id)}
                className="px-4 py-2 text-xs font-medium rounded-md bg-[#22A06B] text-white hover:bg-[#1A8458]"
              >
                Approve Entry
              </button>
            </div>
          </div>
        </section>
      )}

      <div className="flex flex-wrap items-center justify-between gap-4">
        <p className="text-xs text-[#93A1B5]">
          Closed MARK:XAUTUSD 5-minute candles qualifying strictly outside the EMA 200 band.
        </p>
        <div className="flex items-center gap-1 p-1 rounded-md bg-[#101722] border border-[#1E293B]">
          {(['ALL', 'BUY', 'SELL'] as const).map((f) => (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={`px-3 py-1 text-xs font-medium rounded transition-colors ${
                filter === f ? 'bg-[#1C283C] text-[#E6ECF5]' : 'text-[#64748B] hover:text-[#CBD5E1]'
              }`}
            >
              {f === 'ALL' ? 'All Signals' : f}
            </button>
          ))}
        </div>
      </div>

      <div className="rounded-lg border border-[#1E293B] bg-[#101722] overflow-x-auto">
        {filtered.length > 0 ? (
          <table className="w-full text-xs">
            <thead>
              <tr className="border-b border-[#1E293B] text-[#64748B]">
                <th className="px-4 py-3 text-left font-medium">Timestamp (IST)</th>
                <th className="px-4 py-3 text-left font-medium">Direction</th>
                <th className="px-4 py-3 text-right font-medium">Mark O / C</th>
                <th className="px-4 py-3 text-right font-medium">EMA 200 H / L</th>
                <th className="px-4 py-3 text-right font-medium">Traded Ref</th>
                <th className="px-4 py-3 text-right font-medium">Entry Trigger</th>
                <th className="px-4 py-3 text-left font-medium">Validity</th>
                <th className="px-4 py-3 text-left font-medium">Approval</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#1E293B] font-mono tabular-nums">
              {filtered.map((s) => (
                <tr key={s.signal_id} className="hover:bg-[#141D2B]">
                  <td className="px-4 py-2.5 text-[#CBD5E1] whitespace-nowrap">
                    {formatIstFromEpoch(s.candle_time)}
                  </td>
                  <td
                    className={`px-4 py-2.5 font-semibold ${
                      s.direction === 'BUY' ? 'text-[#22A06B]' : 'text-[#D14343]'
                    }`}
                  >
                    {s.direction}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#E6ECF5]">
                    {formatPrice(s.mark_open)} / {formatPrice(s.mark_close)}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#C9A24B]">
                    {formatPrice(s.ema_200_high)} / {formatPrice(s.ema_200_low)}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#93A1B5]">
                    {formatPrice(s.traded_ref)}
                  </td>
                  <td className="px-4 py-2.5 text-right text-[#E6ECF5]">
                    {formatPrice(s.trigger_price)}
                  </td>
                  <td className="px-4 py-2.5 text-[#93A1B5] whitespace-nowrap">
                    {humanizeLabel(s.validity)}
                  </td>
                  <td className="px-4 py-2.5 text-[#64748B] whitespace-nowrap">
                    {humanizeLabel(s.approval_status)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="p-10 text-center text-sm text-[#64748B]">
            No matching BUY or SELL signals found in the current market candle window.
          </div>
        )}
      </div>
    </div>
  );
}
