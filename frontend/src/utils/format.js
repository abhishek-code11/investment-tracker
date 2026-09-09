/**
 * Display formatting. The backend sends amounts as decimal *strings*; nothing
 * here does arithmetic on money, it only renders it.
 */

const INR = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  minimumFractionDigits: 0,
  maximumFractionDigits: 0,
});

const INR_PAISE = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const COMPACT = new Intl.NumberFormat('en-IN', {
  style: 'currency',
  currency: 'INR',
  notation: 'compact',
  maximumFractionDigits: 2,
});

const QUANTITY = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 4 });

export const toNumber = (value) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : 0;
};

/** ₹1,25,000 - Indian digit grouping, from the platform rather than by hand. */
export const currency = (value, { paise = false } = {}) =>
  (paise ? INR_PAISE : INR).format(toNumber(value));

/** ₹1.25L / ₹1.2Cr - for tiles where the exact paise would be noise. */
export const currencyCompact = (value) => {
  const amount = toNumber(value);
  return Math.abs(amount) >= 100000 ? COMPACT.format(amount) : INR.format(amount);
};

export const signedCurrency = (value, options) => {
  const amount = toNumber(value);
  return `${amount > 0 ? '+' : ''}${currency(amount, options)}`;
};

export const percent = (value) => {
  if (value === null || value === undefined || value === '') return '—';
  const amount = toNumber(value);
  return `${amount > 0 ? '+' : ''}${amount.toFixed(2)}%`;
};

export const quantity = (value) => QUANTITY.format(toNumber(value));

/** 'positive' | 'negative' | 'neutral' - drives colour *and* an icon/sign. */
export const toneOf = (value) => {
  const amount = toNumber(value);
  if (amount > 0) return 'positive';
  if (amount < 0) return 'negative';
  return 'neutral';
};

/** Dates arrive as ISO 'YYYY-MM-DD' and are rendered without timezone shifts. */
export const formatDate = (value, { long = false } = {}) => {
  if (!value) return '—';
  const [year, month, day] = String(value).slice(0, 10).split('-').map(Number);
  if (!year) return '—';
  const date = new Date(year, month - 1, day);
  return date.toLocaleDateString('en-IN', {
    day: '2-digit',
    month: long ? 'long' : 'short',
    year: 'numeric',
  });
};

export const formatMonth = (value) => {
  if (!value) return '—';
  const [year, month] = value.split('-').map(Number);
  return new Date(year, month - 1, 1).toLocaleDateString('en-IN', {
    month: 'short',
    year: '2-digit',
  });
};

export const today = () => {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
};

export const CATEGORY_LABELS = {
  STOCK: 'Stocks',
  MUTUAL_FUND: 'Mutual funds',
  FIXED_DEPOSIT: 'Fixed deposits',
  GOLD: 'Commodities',
};

/** Where a "current value" came from, in words the user can act on. */
export const VALUATION_NOTES = {
  MANUAL: null,
  API: null, // shown as a "Live price" badge instead of a warning
  COST: 'No price recorded yet — showing what you paid.',
  REFERENCE:
    'Indicative Indian rate per gram: international spot landed here through customs duty and GST, scaled to the purity recorded above. It carries no making charge, so a jeweller buying back will pay less.',
  ESTIMATED: 'Estimated from the interest rate, not a market price.',
  CLOSED: null,
};
