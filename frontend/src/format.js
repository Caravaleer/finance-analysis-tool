const DECIMAL_STRING = /^(-?)(\d+)(?:\.(\d+))?$/;

/**
 * Format a money value for display.
 *
 * The API sends amounts as exact decimal strings ("1234.50"). Those are
 * formatted digit-by-digit so the UI shows precisely what the ledger stores;
 * plain numbers (chart ticks, derived ratios) fall back to toFixed(2).
 */
export function formatCurrency(value, { signed = false } = {}) {
  const raw = typeof value === 'string' ? value.trim() : Number(value ?? 0).toFixed(2);
  const match = raw.match(DECIMAL_STRING) || ['', '', '0', '00'];
  const [, minus, whole, frac = ''] = match;
  const cents = `${frac}00`.slice(0, 2);
  const grouped = BigInt(whole).toLocaleString('en-US');
  const isZero = /^0+$/.test(whole) && cents === '00';
  const body = `$${grouped}.${cents}`;

  if (minus && !isZero) return `-${body}`;
  if (signed && !isZero) return `+${body}`;
  return body;
}

export function formatCompactCurrency(value) {
  const num = Number(value || 0);
  if (!Number.isFinite(num)) return '$0';
  if (Math.abs(num) >= 1000000) return `$${(num / 1000000).toFixed(1)}M`;
  if (Math.abs(num) >= 1000) return `$${(num / 1000).toFixed(1)}k`;
  return `$${num.toFixed(0)}`;
}

export function todayISO() {
  const d = new Date();
  const yr = d.getFullYear();
  const mo = String(d.getMonth() + 1).padStart(2, '0');
  const dy = String(d.getDate()).padStart(2, '0');
  return `${yr}-${mo}-${dy}`;
}

export function daysAgoISO(days) {
  const d = new Date();
  d.setDate(d.getDate() - days);
  const yr = d.getFullYear();
  const mo = String(d.getMonth() + 1).padStart(2, '0');
  const dy = String(d.getDate()).padStart(2, '0');
  return `${yr}-${mo}-${dy}`;
}
