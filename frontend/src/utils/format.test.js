import { describe, expect, it } from 'vitest';
import { currency, formatDate, percent, signedCurrency, toneOf } from './format';

// Non-breaking spaces appear in some Intl outputs; compare on normalised text.
const normalise = (value) => value.replace(/ /g, ' ');

describe('currency', () => {
  it('uses Indian digit grouping, not thousands grouping', () => {
    expect(normalise(currency('125000'))).toBe('₹1,25,000');
    expect(normalise(currency('10000000'))).toBe('₹1,00,00,000');
  });

  it('accepts the decimal strings the API sends', () => {
    expect(normalise(currency('10050.00'))).toBe('₹10,050');
    expect(normalise(currency('10050.00', { paise: true }))).toBe('₹10,050.00');
  });

  it('renders negatives and zero without crashing', () => {
    expect(normalise(currency('-2500'))).toContain('2,500');
    expect(normalise(currency(null))).toBe('₹0');
  });
});

describe('signedCurrency', () => {
  it('marks a gain with an explicit plus so colour is not the only cue', () => {
    expect(normalise(signedCurrency('1950.00'))).toBe('+₹1,950');
    expect(normalise(signedCurrency('-1950.00'))).toContain('-');
  });
});

describe('percent', () => {
  it('always shows two decimals and a sign', () => {
    expect(percent('19.4')).toBe('+19.40%');
    expect(percent('-3.625')).toBe('-3.63%');
    expect(percent('0')).toBe('0.00%');
  });

  it('shows a dash when the backend could not compute one', () => {
    expect(percent(null)).toBe('-');
  });
});

describe('toneOf', () => {
  it('classifies gains, losses and flat positions', () => {
    expect(toneOf('12')).toBe('positive');
    expect(toneOf('-12')).toBe('negative');
    expect(toneOf('0.00')).toBe('neutral');
  });
});

describe('formatDate', () => {
  it('renders an ISO date without shifting it across a timezone', () => {
    expect(formatDate('2024-01-01')).toMatch(/01 Jan 2024/);
    expect(formatDate('2024-12-31')).toMatch(/31 Dec 2024/);
  });

  it('handles a missing date', () => {
    expect(formatDate(null)).toBe('-');
  });
});
