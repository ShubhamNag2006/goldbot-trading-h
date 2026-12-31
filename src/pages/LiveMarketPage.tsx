import { useState } from 'react';
import type { CandlePoint, EngineSnapshot, MarketSnapshot } from '../../shared/apiContracts.ts';
import { CandlestickChart } from '../components/CandlestickChart.tsx';
import { formatIstFromEpoch, formatNumber, formatPrice, formatUtcFromEpoch } from '../lib/formatters.ts';

interface LiveMarketPageProps {
  market: MarketSnapshot;
  engine: EngineSnapshot;
  candles: CandlePoint[];
}

export function LiveMarketPage({ market, engine, candles }: LiveMarketPageProps) {
  const [barCount, setBarCount] = useState<number>(200);
  const visible = candles.slice(-barCount);
  const latest = visible[visible.length - 1] || null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="text-xs text-[#93A1B5] flex flex-wrap items-center gap-2 font-mono tabular-nums">
          <span>Source A: MARK:XAUTUSD</span>
          <span aria-hidden="true">·</span>
          <span>Source B: XAUTUSD</span>
          <span aria-hidden="true">·</span>
          <span>Source C: Live Mark ({formatPrice(market.mark_price, 2)})</span>
        </div>

        <div className="flex items-center gap-1 p-1 rounded-md bg-[#101722] border border-[#1E293B]">
          {[100, 200, 350, 500].map((n) => (
            <button
              key={n}
              type="button"
              onClick={() => setBarCount(n)}
              className={`px-3 py-1 text-xs font-mono rounded transition-colors ${
                barCount === n ? 'bg-[#1C283C] text-[#E6ECF5]' : 'text-[#64748B] hover:text-[#CBD5E1]'
              }`}
            >
              {n} bars
            </button>
          ))}
        </div>
      </div>

      <CandlestickChart
        candles={visible}
        markPrice={market.mark_price}
        pendingOrder={engine.pending_order}
        openPosition={engine.open_position}
        height={520}
      />

      <section className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-4">
          <div className="text-xs text-[#64748B]">Last Closed Candle (IST)</div>
          <div className="mt-1.5 font-mono text-sm text-[#E6ECF5] tabular-nums">
            {latest ? formatIstFromEpoch(latest.time) : '—'}
          </div>
          <div className="mt-1 font-mono text-[11px] text-[#64748B] tabular-nums">
            {latest ? formatUtcFromEpoch(latest.time) : '—'}
          </div>
        </div>
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-4">
          <div className="text-xs text-[#64748B]">Mark OHLC (Closed 5m)</div>
          <div className="mt-1.5 font-mono text-xs text-[#E6ECF5] tabular-nums leading-relaxed">
            {latest
              ? `O ${formatPrice(latest.open)} · H ${formatPrice(latest.high)} · L ${formatPrice(latest.low)} · C ${formatPrice(latest.close)}`
              : '—'}
          </div>
        </div>
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-4">
          <div className="text-xs text-[#64748B]">Traded Reference High / Low</div>
          <div className="mt-1.5 font-mono text-sm text-[#E6ECF5] tabular-nums">
            {latest ? `${formatPrice(latest.traded_high)} / ${formatPrice(latest.traded_low)}` : '—'}
          </div>
          <div className="mt-1 text-[11px] text-[#64748B]">Exact 300s UTC match</div>
        </div>
        <div className="rounded-lg border border-[#1E293B] bg-[#101722] p-4">
          <div className="text-xs text-[#64748B]">24h Range · Volume</div>
          <div className="mt-1.5 font-mono text-sm text-[#E6ECF5] tabular-nums">
            {formatPrice(market.day_low)} – {formatPrice(market.day_high)}
          </div>
          <div className="mt-1 font-mono text-[11px] text-[#64748B] tabular-nums">
            Vol {formatNumber(market.volume, 2)}
          </div>
        </div>
      </section>

      <div className="rounded-lg border border-[#1E293B] bg-[#101722] overflow-x-auto">
        <table className="w-full text-xs">
          <thead>
            <tr className="border-b border-[#1E293B] text-[#64748B]">
              <th className="px-4 py-3 text-left font-medium">Open Time (IST)</th>
              <th className="px-4 py-3 text-right font-medium">Mark Open</th>
              <th className="px-4 py-3 text-right font-medium">Mark High</th>
              <th className="px-4 py-3 text-right font-medium">Mark Low</th>
              <th className="px-4 py-3 text-right font-medium">Mark Close</th>
              <th className="px-4 py-3 text-right font-medium">Traded High / Low</th>
              <th className="px-4 py-3 text-right font-medium">EMA 200 H / L</th>
              <th className="px-4 py-3 text-left font-medium">Session</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#1E293B] font-mono tabular-nums">
            {[...visible].reverse().slice(0, 20).map((c) => (
              <tr key={c.time} className="hover:bg-[#141D2B]">
                <td className="px-4 py-2.5 text-[#CBD5E1] whitespace-nowrap">{formatIstFromEpoch(c.time)}</td>
                <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatPrice(c.open)}</td>
                <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatPrice(c.high)}</td>
                <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatPrice(c.low)}</td>
                <td className="px-4 py-2.5 text-right text-[#E6ECF5]">{formatPrice(c.close)}</td>
                <td className="px-4 py-2.5 text-right text-[#93A1B5]">
                  {formatPrice(c.traded_high)} / {formatPrice(c.traded_low)}
                </td>
                <td className="px-4 py-2.5 text-right text-[#C9A24B]">
                  {formatPrice(c.ema_200_high)} / {formatPrice(c.ema_200_low)}
                </td>
                <td className="px-4 py-2.5 text-[#93A1B5] whitespace-nowrap">
                  {c.valid_session ? 'Valid' : 'Excluded'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
