import { useEffect, useRef } from 'react';
import {
  CandlestickSeries,
  ColorType,
  LineSeries,
  createChart,
  type IChartApi,
  type ISeriesApi,
  type Time,
} from 'lightweight-charts';
import type { CandlePoint, OpenPositionView, PendingOrderView } from '../../shared/apiContracts.ts';

interface CandlestickChartProps {
  candles: CandlePoint[];
  markPrice: string | null;
  pendingOrder: PendingOrderView | null;
  openPosition: OpenPositionView | null;
  height?: number;
}

export function CandlestickChart({
  candles,
  markPrice,
  pendingOrder,
  openPosition,
  height = 460,
}: CandlestickChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const emaHighSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const emaLowSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const priceLinesRef = useRef<Array<ReturnType<ISeriesApi<'Candlestick'>['createPriceLine']>>>([]);
  const disposedRef = useRef(true);
  const hasFittedRef = useRef(false);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    disposedRef.current = false;
    hasFittedRef.current = false;

    const chart = createChart(el, {
      width: el.clientWidth || 600,
      height,
      layout: {
        background: { type: ColorType.Solid, color: '#0E141F' },
        textColor: '#93A1B5',
        fontFamily: '"IBM Plex Mono", ui-monospace, monospace',
        fontSize: 11,
      },
      grid: {
        vertLines: { color: '#182233' },
        horzLines: { color: '#182233' },
      },
      crosshair: {
        vertLine: { color: '#475569', labelBackgroundColor: '#1E293B' },
        horzLine: { color: '#475569', labelBackgroundColor: '#1E293B' },
      },
      rightPriceScale: {
        borderColor: '#1E293B',
      },
      timeScale: {
        borderColor: '#1E293B',
        timeVisible: true,
        secondsVisible: false,
      },
    });

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: '#22A06B',
      downColor: '#D14343',
      borderVisible: false,
      wickUpColor: '#22A06B',
      wickDownColor: '#D14343',
    });

    const emaHighSeries = chart.addSeries(LineSeries, {
      color: '#C9A24B',
      lineWidth: 2,
      title: 'EMA 200 H',
      priceLineVisible: false,
      lastValueVisible: true,
    });

    const emaLowSeries = chart.addSeries(LineSeries, {
      color: '#6488B4',
      lineWidth: 2,
      title: 'EMA 200 L',
      priceLineVisible: false,
      lastValueVisible: true,
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    emaHighSeriesRef.current = emaHighSeries;
    emaLowSeriesRef.current = emaLowSeries;

    const handleResize = () => {
      if (disposedRef.current || !containerRef.current || !chartRef.current) return;
      const w = containerRef.current.clientWidth;
      if (w > 0) {
        chartRef.current.applyOptions({ width: w });
      }
    };

    const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(handleResize) : null;
    observer?.observe(el);
    window.addEventListener('resize', handleResize);

    return () => {
      // Mark disposed BEFORE removing so later effect cleanups never call removePriceLine()
      // and schedule a fresh requestAnimationFrame on a disposed ChartWidget.
      disposedRef.current = true;
      observer?.disconnect();
      window.removeEventListener('resize', handleResize);
      priceLinesRef.current = [];
      chartRef.current = null;
      candleSeriesRef.current = null;
      emaHighSeriesRef.current = null;
      emaLowSeriesRef.current = null;
      try {
        chart.remove();
      } catch {
        // Ignore if already disposed
      }
    };
  }, []);

  useEffect(() => {
    if (disposedRef.current || !chartRef.current) return;
    chartRef.current.applyOptions({ height });
  }, [height]);

  useEffect(() => {
    if (disposedRef.current) return;
    const cs = candleSeriesRef.current;
    const eh = emaHighSeriesRef.current;
    const el = emaLowSeriesRef.current;
    if (!cs || !eh || !el || candles.length === 0) return;

    const sorted = [...candles].sort((a, b) => a.time - b.time);
    cs.setData(
      sorted.map((c) => ({
        time: c.time as Time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );
    eh.setData(
      sorted
        .filter((c) => c.ema_200_high !== null)
        .map((c) => ({ time: c.time as Time, value: c.ema_200_high as number })),
    );
    el.setData(
      sorted
        .filter((c) => c.ema_200_low !== null)
        .map((c) => ({ time: c.time as Time, value: c.ema_200_low as number })),
    );

    if (!hasFittedRef.current && chartRef.current) {
      chartRef.current.timeScale().fitContent();
      hasFittedRef.current = true;
    }
  }, [candles]);

  useEffect(() => {
    if (disposedRef.current) return;
    const cs = candleSeriesRef.current;
    if (!cs || !chartRef.current) return;

    // Clear previously attached price lines safely while chart is alive
    for (const prev of priceLinesRef.current) {
      try {
        cs.removePriceLine(prev);
      } catch {
        // Ignore stale price line handle
      }
    }
    const nextLines: Array<ReturnType<typeof cs.createPriceLine>> = [];

    if (markPrice && Number.isFinite(Number(markPrice))) {
      nextLines.push(
        cs.createPriceLine({
          price: Number(markPrice),
          color: '#E6ECF5',
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: 'Mark',
        }),
      );
    }

    const active = openPosition || pendingOrder;
    if (active) {
      nextLines.push(
        cs.createPriceLine({
          price: Number(openPosition ? openPosition.entry_price : active.trigger_price),
          color: '#C9A24B',
          lineWidth: 1,
          lineStyle: 0,
          axisLabelVisible: true,
          title: openPosition ? 'Entry' : 'Trigger',
        }),
      );
      nextLines.push(
        cs.createPriceLine({
          price: Number(active.tp_price),
          color: '#22A06B',
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: 'TP +$20',
        }),
      );
      nextLines.push(
        cs.createPriceLine({
          price: Number(active.sl_price),
          color: '#D14343',
          lineWidth: 1,
          lineStyle: 2,
          axisLabelVisible: true,
          title: 'SL -$20',
        }),
      );
    }

    priceLinesRef.current = nextLines;

    return () => {
      if (disposedRef.current || !chartRef.current || candleSeriesRef.current !== cs) return;
      for (const l of nextLines) {
        try {
          cs.removePriceLine(l);
        } catch {
          // chart already disposed
        }
      }
      if (priceLinesRef.current === nextLines) {
        priceLinesRef.current = [];
      }
    };
  }, [markPrice, pendingOrder, openPosition]);

  return (
    <div className="relative w-full overflow-hidden rounded-lg border border-[#1E293B] bg-[#0E141F]">
      <div ref={containerRef} className="w-full" style={{ height }} />
      {candles.length === 0 && (
        <div className="absolute inset-0 flex items-center justify-center bg-[#0E141F]/90 text-sm text-[#64748B]">
          Loading closed MARK:XAUTUSD 5-minute candles from Delta Exchange India…
        </div>
      )}
    </div>
  );
}
