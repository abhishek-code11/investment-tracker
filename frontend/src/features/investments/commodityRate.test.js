import { describe, expect, it } from 'vitest';
import {
  defaultRateBasis,
  perUnitRate,
  quotedByWeight,
  rateLabel,
  toQuoted,
  weightLabel,
} from './commodityRate';
import { CATEGORY_SCHEMA, defaultDetail, optionsOf } from './categorySchema';
import { buildCreatePayload } from './validation';

describe('gold rate basis', () => {
  it('converts a per-10-gram quote to the per-gram price the ledger stores', () => {
    expect(perUnitRate('102500', '10')).toBe('10250');
  });

  it('leaves a per-gram quote alone', () => {
    expect(perUnitRate('10250', '1')).toBe('10250');
  });

  it('does not introduce binary dust', () => {
    // 10249.999999999998 would land in a money column.
    expect(perUnitRate('102500', '10')).not.toContain('.9999');
    expect(perUnitRate('98765', '10')).toBe('9876.5');
  });

  it('tolerates a rate typed with grouping commas', () => {
    expect(perUnitRate('1,02,500', '10')).toBe('10250');
  });

  it('has nothing to say about a blank or zero rate', () => {
    expect(perUnitRate('', '10')).toBe('');
    expect(perUnitRate('0', '10')).toBe('');
    expect(perUnitRate(undefined, '10')).toBe('');
  });

  it('round-trips a stored price back into the quoted basis', () => {
    expect(toQuoted('10250', '10')).toBe('102500');
    expect(perUnitRate(toQuoted('10250', '10'), '10')).toBe('10250');
  });

  it('defaults to how each metal is actually quoted here', () => {
    // A jeweller's board: gold by 10 grams, silver by the kilogram.
    expect(defaultRateBasis({ form: 'PHYSICAL', metal: 'GOLD' })).toBe('10');
    expect(defaultRateBasis({ form: 'PHYSICAL', metal: 'SILVER' })).toBe('1000');
    // Digital platforms sell fractions of a gram and quote per gram.
    expect(defaultRateBasis({ form: 'DIGITAL', metal: 'GOLD' })).toBe('1');
    expect(defaultRateBasis({ form: 'DIGITAL', metal: 'SILVER' })).toBe('1');
    // An ETF is one price per unit whatever it holds.
    expect(defaultRateBasis({ form: 'ETF', metal: 'GOLD' })).toBe('1');
    expect(defaultRateBasis(undefined)).toBe('1');
  });

  it('converts a per-kilogram silver quote', () => {
    expect(perUnitRate('105000', '1000')).toBe('105');
    expect(toQuoted('105', '1000')).toBe('105000');
  });

  it('only applies to gold held by weight', () => {
    expect(quotedByWeight('GOLD', { unit: 'GRAM' })).toBe(true);
    expect(quotedByWeight('GOLD', { unit: 'UNIT' })).toBe(false);
    expect(quotedByWeight('STOCK', { unit: 'GRAM' })).toBe(false);
    expect(quotedByWeight('GOLD', undefined)).toBe(false);
  });

  it('names the units on the control rather than only in a hint', () => {
    expect(rateLabel('Purchase rate', '10')).toBe('Purchase rate (per 10 grams)');
    expect(rateLabel('Purchase rate', '1000')).toBe('Purchase rate (per kilogram)');
    expect(rateLabel('Purchase rate', '1')).toBe('Purchase rate (per gram)');
    expect(weightLabel({ unit: 'GRAM' })).toBe('Weight in grams');
    expect(weightLabel({ unit: 'UNIT' })).toBe('Number of units');
  });
});

describe('buildCreatePayload for gold', () => {
  const form = {
    name: '22K chain',
    notes: '',
    opened_on: '2025-01-10',
    quantity: '10',
    price: '102500',
    charges: '3000',
    currentPrice: '104000',
    rateBasis: '10',
    detail: { form: 'PHYSICAL', unit: 'GRAM', purity: '22K', symbol: '', isin: '' },
  };

  it('sends the per-gram price, not the quoted per-10-gram rate', () => {
    const payload = buildCreatePayload(form, 'GOLD');
    expect(payload.purchase.price_per_unit).toBe('10250');
    expect(payload.purchase.quantity).toBe('10');
    expect(payload.current_price).toBe('10400');
  });

  it('sends the rate as typed when it is already per gram', () => {
    const payload = buildCreatePayload({ ...form, price: '10250', rateBasis: '1' }, 'GOLD');
    expect(payload.purchase.price_per_unit).toBe('10250');
  });

  it('never converts a holding measured in units', () => {
    const etf = {
      ...form,
      price: '85',
      rateBasis: '10',
      detail: { form: 'ETF', unit: 'UNIT', symbol: 'GOLDBEES', isin: '' },
    };
    expect(buildCreatePayload(etf, 'GOLD').purchase.price_per_unit).toBe('85');
  });

  it('leaves the other categories untouched', () => {
    const stock = {
      name: 'Infosys',
      notes: '',
      opened_on: '2025-01-10',
      quantity: '10',
      price: '1500',
      charges: '20',
      currentPrice: '',
      rateBasis: '10',
      detail: { symbol: 'INFY', exchange: 'NSE', isin: '', sector: '' },
    };
    expect(buildCreatePayload(stock, 'STOCK').purchase.price_per_unit).toBe('1500');
  });
});

describe('commodity schema options', () => {
  const purityField = CATEGORY_SCHEMA.GOLD.detail.find((f) => f.name === 'purity');
  const formField = CATEGORY_SCHEMA.GOLD.detail.find((f) => f.name === 'form');

  it('is called Commodities, not Gold', () => {
    expect(CATEGORY_SCHEMA.GOLD.label).toBe('Commodities');
  });

  it('grades gold in carats and silver in fineness', () => {
    const gold = optionsOf(purityField, { metal: 'GOLD' }).map((o) => o.value);
    const silver = optionsOf(purityField, { metal: 'SILVER' }).map((o) => o.value);
    expect(gold).toContain('22K');
    expect(gold).not.toContain('925');
    expect(silver).toContain('925');
    expect(silver).not.toContain('22K');
  });

  it('offers a sovereign bond for gold only', () => {
    expect(optionsOf(formField, { metal: 'GOLD' }).map((o) => o.value)).toContain('SGB');
    expect(optionsOf(formField, { metal: 'SILVER' }).map((o) => o.value)).not.toContain('SGB');
  });

  it('falls back to static options for fields that have them', () => {
    const metalField = CATEGORY_SCHEMA.GOLD.detail.find((f) => f.name === 'metal');
    expect(optionsOf(metalField, {}).map((o) => o.value)).toEqual(['GOLD', 'SILVER']);
  });

  it('defaults a new commodity to gold in grams', () => {
    const detail = defaultDetail('GOLD');
    expect(detail.metal).toBe('GOLD');
    expect(detail.unit).toBe('GRAM');
    expect(quotedByWeight('GOLD', detail)).toBe(true);
  });
});
