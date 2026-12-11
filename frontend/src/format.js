export const CURRENCY_SYMBOL = '₹';

const DECIMAL_STRING = /^(-?)(\d+)(?:\.(\d+))?$/;

/**
 * Group an integer digit string the Indian way: the last three digits, then
 * pairs (thousand, lakh, crore). "1234567" -> "12,34,567".
 */
function groupIndian(digits) {
  const whole = digits.replace(/^0+(?=\d)/, '');
  if (whole.length <= 3) return whole;
  const tail = whole.slice(-3);
  const head = whole.slice(0, -3).replace(/\B(?=(\d{2})+$)/g, ',');
  return `${head},${tail}`;
}

/**
 * Format a rupee amount for display, e.g. "₹12,34,567.89".
 *
 * The API sends amounts as exact decimal strings ("1234.50"). Those are
 * formatted digit-by-digit so the UI shows precisely what the ledger stores;
 * plain numbers (chart ticks, derived ratios) fall back to toFixed(2).
 */
export function formatCurrency(value, { signed = false } = {}) {
  const raw = typeof value === 'string' ? value.trim() : Number(value ?? 0).toFixed(2);
  const match = raw.match(DECIMAL_STRING) || ['', '', '0', '00'];
  const [, minus, whole, frac = ''] = match;
  const paise = `${frac}00`.slice(0, 2);
  const isZero = /^0+$/.test(whole) && paise === '00';
  const body = `${CURRENCY_SYMBOL}${groupIndian(whole)}.${paise}`;

  if (minus && !isZero) return `-${body}`;
  if (signed && !isZero) return `+${body}`;
  return body;
}

/** Short axis/tick label using Indian units: ₹950, ₹12.5k, ₹3.2L (lakh), ₹1.4Cr (crore). */
export function formatCompactCurrency(value) {
  const num = Number(value || 0);
  if (!Number.isFinite(num)) return `${CURRENCY_SYMBOL}0`;
  const abs = Math.abs(num);
  const sign = num < 0 ? '-' : '';
  if (abs >= 1e7) return `${sign}${CURRENCY_SYMBOL}${(abs / 1e7).toFixed(1)}Cr`;
  if (abs >= 1e5) return `${sign}${CURRENCY_SYMBOL}${(abs / 1e5).toFixed(1)}L`;
  if (abs >= 1e3) return `${sign}${CURRENCY_SYMBOL}${(abs / 1e3).toFixed(1)}k`;
  return `${sign}${CURRENCY_SYMBOL}${abs.toFixed(0)}`;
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
