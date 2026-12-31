import type { EngineJournalResponse, EngineSnapshot } from '../../shared/apiContracts.ts';
import { formatIstFromEpoch, formatUsdSigned, humanizeLabel } from '../lib/formatters.ts';

interface LotManagementPageProps {
  engine: EngineSnapshot;
  journal: EngineJournalResponse;
}

export function LotManagementPage({ engine, journal }: LotManagementPageProps) {
  const resets = journal.events.filter(
    (e) =>
      e.event_type === 'PENDING_CANCELLED_OPPOSITE_20' ||
      e.event_type === 'POSITION_CLOSED' ||
      e.event_type === 'SHADOW_RESOLVED_WIN' ||
      e.event_type === 'SHADOW_RESOLVED_LOSS',
  );

  return (
    <div className="space-y-6">
      <section className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Current Phase</div>
          <div className="mt-2 font-display text-lg font-semibold text-[#E6ECF5]">
            {engine.cycle_phase === 'REAL_ELIGIBLE' ? 'Real-Eligible' : 'Observation'}
          </div>
          <div className="mt-1 text-xs text-[#93A1B5]">Tracked strictly separately</div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Observation Losses</div>
          <div className="mt-2 font-mono text-2xl font-semibold text-[#E6ECF5] tabular-nums">
            {engine.observation_losses} / 3
          </div>
          <div className="mt-1 text-xs text-[#93A1B5]">3 consecutive promotes to Real</div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Observation Realized P&amp;L</div>
          <div
            className={`mt-2 font-mono text-xl font-semibold tabular-nums ${
              Number(engine.observation_realized_pnl) > 0
                ? 'text-[#22A06B]'
                : Number(engine.observation_realized_pnl) < 0
                  ? 'text-[#D14343]'
                  : 'text-[#E6ECF5]'
            }`}
          >
            {formatUsdSigned(engine.observation_realized_pnl, 4)}
          </div>
          <div className="mt-1 text-xs text-[#93A1B5]">Paper observation ledger</div>
        </div>

        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
          <div className="text-xs text-[#64748B]">Real-Eligible Realized P&amp;L</div>
          <div
            className={`mt-2 font-mono text-xl font-semibold tabular-nums ${
              Number(engine.real_eligible_realized_pnl) > 0
                ? 'text-[#22A06B]'
                : Number(engine.real_eligible_realized_pnl) < 0
                  ? 'text-[#D14343]'
                  : 'text-[#E6ECF5]'
            }`}
          >
            {formatUsdSigned(engine.real_eligible_realized_pnl, 4)}
          </div>
          <div className="mt-1 text-xs text-[#93A1B5]">Next quantity: {engine.current_quantity} lots</div>
        </div>
      </section>

      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
        <h2 className="font-display text-sm font-semibold text-[#E6ECF5] mb-1">
          Five-Step Lot Progression Sequence
        </h2>
        <p className="text-xs text-[#64748B] mb-5">
          Each stop-loss advances one step. A loss at 1,800 lots or any profit resets immediately to Observation 0/3 (100 lots) with EMA retest lock.
        </p>
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
          {engine.lot_sequence.map((lots, idx) => {
            const isCurrent = engine.cycle_phase === 'REAL_ELIGIBLE' && engine.lot_step === idx;
            return (
              <div
                key={lots}
                className={`rounded-md border p-4 text-center ${
                  isCurrent
                    ? 'border-[#C9A24B] bg-[#1A1A14]'
                    : 'border-[#1E293B] bg-[#0E141F]'
                }`}
              >
                <div className="text-xs text-[#64748B]">Step {idx + 1}</div>
                <div className="mt-1 font-mono text-xl font-semibold text-[#E6ECF5] tabular-nums">
                  {lots}
                </div>
                <div className="mt-1 text-[11px] text-[#93A1B5]">lots</div>
              </div>
            );
          })}
        </div>
      </section>

      <section className="rounded-lg border border-[#1E293B] bg-[#101722] p-5">
        <h2 className="font-display text-sm font-semibold text-[#E6ECF5] mb-4">Reset &amp; Transition History</h2>
        {resets.length > 0 ? (
          <ul className="divide-y divide-[#1E293B] text-xs">
            {resets.slice().reverse().map((ev) => (
              <li key={ev.event_id} className="py-2.5 flex flex-wrap justify-between gap-2">
                <span className="text-[#E6ECF5]">{ev.message}</span>
                <span className="font-mono text-[#64748B] tabular-nums">
                  {formatIstFromEpoch(ev.timestamp_epoch)} · {humanizeLabel(ev.event_type)}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-[#64748B]">
            No lot progression or observation reset events recorded yet.
          </p>
        )}
      </section>
    </div>
  );
}
