/**
 * Metal is bought by the gram and quoted by the lot.
 *
 * A jeweller quotes gold "₹1,02,500 per 10 g" and silver "₹1,05,000 per kg";
 * the ledger stores a price per gram. Asking someone to divide before typing is
 * how a cost basis ends up out by a factor of ten — or a thousand — so every
 * field that takes a rate takes it exactly as it was quoted and converts here.
 *
 * Not a fixed divisor, because not everyone quotes the same way: jewellers and
 * the morning paper go by the lot, while digital platforms quote per gram
 * because they sell fractions of one. So it is a choice, with the right default
 * already picked for the metal and how it is held.
 */

export const RATE_BASIS_OPTIONS = [
  { value: '1', label: 'Per gram' },
  { value: '10', label: 'Per 10 grams' },
  { value: '1000', label: 'Per kilogram' },
];

const BASIS_WORDS = { 1: 'per gram', 10: 'per 10 grams', 1000: 'per kilogram' };

/** How this holding's metal is normally quoted. */
export function defaultRateBasis(detail) {
  // Digital gold and silver are sold in fractions of a gram and quoted that way.
  if (detail?.form !== 'PHYSICAL') return '1';
  return detail?.metal === 'SILVER' ? '1000' : '10';
}

/**
 * Whether the by-the-lot question applies at all.
 *
 * Only weight is quoted that way. An ETF or a sovereign bond trades in units,
 * one price per unit, and asking would just be a control to get wrong.
 */
export const quotedByWeight = (category, detail) =>
  category === 'GOLD' && detail?.unit === 'GRAM';

const asNumber = (value) => Number(String(value ?? '').replace(/,/g, ''));

/**
 * The per-gram price a quoted rate works out to, as a string for the payload.
 * Empty when there is nothing meaningful to convert yet.
 */
export function perUnitRate(quoted, basis) {
  const amount = asNumber(quoted);
  if (!Number.isFinite(amount) || amount <= 0) return '';
  const divisor = asNumber(basis) || 1;
  // Six decimals is the precision the ledger stores, and enough to keep
  // 102500 / 10 exact rather than 10249.999999999998.
  return String(Number((amount / divisor).toFixed(6)));
}

/** The other direction: a stored per-gram price, shown in the quoted basis. */
export function toQuoted(perUnit, basis) {
  const amount = asNumber(perUnit);
  if (!Number.isFinite(amount) || amount <= 0) return '';
  return String(Number((amount * (asNumber(basis) || 1)).toFixed(4)));
}

/** "per 10 grams" — for a label, so the unit sits on the control itself. */
export const basisWord = (basis) => BASIS_WORDS[basis] ?? 'per gram';

/** Label for a rate field, so the unit is on the control and not just in a hint. */
export const rateLabel = (base, basis) => `${base} (${basisWord(basis)})`;

/** What a commodity holding calls its quantity. Grams are a weight, not a count. */
export const weightLabel = (detail) =>
  detail?.unit === 'GRAM' ? 'Weight in grams' : 'Number of units';
