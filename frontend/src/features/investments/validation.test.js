import { describe, expect, it } from 'vitest';
import { buildCreatePayload, validateInvestment, validateTrade } from './validation';
import { today } from '../../utils/format';

const tomorrow = () => {
  const date = new Date();
  date.setDate(date.getDate() + 1);
  return date.toISOString().slice(0, 10);
};

const stockForm = (overrides = {}) => ({
  name: 'Infosys',
  opened_on: '2024-01-10',
  quantity: '10',
  price: '1000',
  charges: '50',
  currentPrice: '1200',
  notes: '',
  detail: { symbol: 'infy', exchange: 'NSE', sector: '' },
  ...overrides,
});

describe('validateInvestment', () => {
  it('accepts a complete stock entry', () => {
    expect(validateInvestment(stockForm(), { category: 'STOCK' })).toEqual({});
  });

  it('requires a name and a symbol', () => {
    const errors = validateInvestment(stockForm({ name: '  ', detail: { symbol: '' } }), {
      category: 'STOCK',
    });
    expect(errors.name).toBeTruthy();
    expect(errors['detail.symbol']).toBeTruthy();
  });

  it('rejects a future investment date', () => {
    const errors = validateInvestment(stockForm({ opened_on: tomorrow() }), { category: 'STOCK' });
    expect(errors.opened_on).toMatch(/future/i);
  });

  it('rejects zero and negative amounts', () => {
    expect(validateInvestment(stockForm({ quantity: '0' }), { category: 'STOCK' }).quantity).toBeTruthy();
    expect(validateInvestment(stockForm({ price: '-5' }), { category: 'STOCK' }).price).toBeTruthy();
    expect(validateInvestment(stockForm({ charges: '-1' }), { category: 'STOCK' }).charges).toBeTruthy();
  });

  it('rejects an FD maturing before it starts', () => {
    const form = {
      name: 'HDFC FD',
      principal: '200000',
      notes: '',
      detail: {
        institution: 'HDFC',
        interest_rate: '7.1',
        start_date: '2024-01-01',
        maturity_date: '2023-01-01',
        payout_frequency: 'CUMULATIVE',
        compounding_per_year: '4',
      },
    };
    expect(validateInvestment(form, { category: 'FIXED_DEPOSIT' })['detail.maturity_date']).toBeTruthy();
  });

  it('rejects an out-of-range interest rate', () => {
    const form = {
      name: 'FD',
      principal: '1000',
      detail: {
        institution: 'HDFC',
        interest_rate: '140',
        start_date: '2024-01-01',
        maturity_date: '2029-01-01',
      },
    };
    expect(validateInvestment(form, { category: 'FIXED_DEPOSIT' })['detail.interest_rate']).toBeTruthy();
  });

  it('skips amount checks when editing, because edits never move money', () => {
    const errors = validateInvestment(
      { name: 'Infosys', detail: { symbol: 'INFY' } },
      { category: 'STOCK', editing: true },
    );
    expect(errors).toEqual({});
  });
});

describe('buildCreatePayload', () => {
  it('sends the purchase as a ledger entry and uppercases the symbol', () => {
    const payload = buildCreatePayload(stockForm(), 'STOCK');
    expect(payload.detail.symbol).toBe('INFY');
    expect(payload.purchase).toEqual({
      txn_date: '2024-01-10',
      quantity: '10',
      price_per_unit: '1000',
      charges: '50',
    });
    expect(payload.current_price).toBe('1200');
  });

  it('omits an unset current price rather than sending an empty string', () => {
    const payload = buildCreatePayload(stockForm({ currentPrice: '' }), 'STOCK');
    expect(payload).not.toHaveProperty('current_price');
  });

  it('turns an FD principal into a single-unit purchase dated from the deposit', () => {
    const payload = buildCreatePayload(
      {
        name: 'HDFC FD',
        principal: '200000',
        notes: '',
        detail: {
          institution: 'HDFC',
          interest_rate: '7.1',
          start_date: '2024-01-01',
          maturity_date: '2029-01-01',
          payout_frequency: 'CUMULATIVE',
          compounding_per_year: '4',
        },
      },
      'FIXED_DEPOSIT',
    );
    expect(payload.purchase).toEqual({
      txn_date: '2024-01-01',
      quantity: '1',
      price_per_unit: '200000',
      charges: '0',
    });
  });
});

describe('validateTrade', () => {
  const base = { txn_date: today(), quantity: '5', price_per_unit: '1400', charges: '0' };

  it('accepts a valid sale', () => {
    expect(validateTrade(base, { maxQuantity: '10', minDate: '2024-01-10' })).toEqual({});
  });

  it('refuses to sell more than is held', () => {
    expect(validateTrade({ ...base, quantity: '11' }, { maxQuantity: '10' }).quantity).toMatch(/only hold/i);
  });

  it('refuses a sale dated before the purchase', () => {
    const errors = validateTrade({ ...base, txn_date: '2023-01-01' }, { minDate: '2024-01-10' });
    expect(errors.txn_date).toBeTruthy();
  });

  it('refuses a future date', () => {
    expect(validateTrade({ ...base, txn_date: tomorrow() }, {}).txn_date).toMatch(/future/i);
  });
});
