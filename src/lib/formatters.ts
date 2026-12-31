export function formatIstFromEpoch(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return '—';
  const dt = new Date(epochSeconds * 1000);
  const fmt = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Kolkata',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hour12: false,
  });
  const parts = fmt.formatToParts(dt);
  const m: Record<string, string> = {};
  for (const p of parts) {
    if (p.type !== 'literal') m[p.type] = p.value;
  }
  const hh = String(Number(m.hour || 0) % 24).padStart(2, '0');
  return `${m.year}-${m.month}-${m.day} ${hh}:${m.minute}:${m.second} IST`;
}

export function formatUtcFromEpoch(epochSeconds: number | null | undefined): string {
  if (!epochSeconds) return '—';
  const dt = new Date(epochSeconds * 1000);
  return `${dt.toISOString().replace('T', ' ').slice(0, 19)} UTC`;
}

export function formatPrice(val: string | number | null | undefined, decimals = 2): string {
  if (val === null || val === undefined || val === '') return '—';
  const n = Number(val);
  if (!Number.isFinite(n)) return '—';
  return `$${n.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`;
}

export function formatUsdSigned(val: string | number | null | undefined, decimals = 4): string {
  if (val === null || val === undefined || val === '') return '—';
  const n = Number(val);
  if (!Number.isFinite(n)) return '—';
  const sign = n > 0 ? '+' : n < 0 ? '-' : '';
  return `${sign}$${Math.abs(n).toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })}`;
}

export function formatNumber(val: string | number | null | undefined, decimals = 2): string {
  if (val === null || val === undefined || val === '') return '—';
  const n = Number(val);
  if (!Number.isFinite(n)) return '—';
  return n.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

export function humanizeLabel(raw: string | null | undefined): string {
  if (!raw) return '—';
  return raw
    .replace(/_/g, ' ')
    .toLowerCase()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function computeUnrealizedPnl(
  direction: 'BUY' | 'SELL',
  entryPrice: string | number,
  markPrice: string | number | null,
  quantity: number,
  contractValue: string | number,
): number | null {
  if (markPrice === null || markPrice === '') return null;
  const entry = Number(entryPrice);
  const mark = Number(markPrice);
  const cv = Number(contractValue);
  if (!Number.isFinite(entry) || !Number.isFinite(mark) || !Number.isFinite(cv)) return null;
  const diff = direction === 'BUY' ? mark - entry : entry - mark;
  return diff * quantity * cv;
}
