import { describe, expect, it } from 'vitest';
import { cagr, daysBetween, groupReturns, xirr } from './returns';

const FLOOR = 90;

describe('xirr', () => {
  it('matches the known answers the server is tested against', () => {
    expect(
      xirr([['2024-01-01', '-1000'], ['2024-12-31', '1100']], FLOOR),
    ).toBeCloseTo(10.0, 2);
    expect(
      xirr([['2024-01-01', '-1000'], ['2025-12-31', '2000']], FLOOR),
    ).toBeCloseTo(41.42, 2);
    expect(
      xirr([['2024-01-01', '-1000'], ['2024-12-31', '500']], FLOOR),
    ).toBeCloseTo(-50.0, 2);
  });

  it('reproduces the server figure for a SIP to two decimal places', () => {
    // The same series as the backend test: 12 x 1000 monthly, worth 13000.
    const flows = [];
    for (let month = 1; month <= 12; month += 1) {
      flows.push([`2024-${String(month).padStart(2, '0')}-01`, '-1000']);
    }
    flows.push(['2025-01-01', '13000']);

    // Backend asserts exactly 15.66.
    expect(xirr(flows, FLOOR)).toBeCloseTo(15.66, 2);
  });

  it('gives no answer where the server gives none', () => {
    expect(xirr([['2024-01-01', '-1000']], FLOOR)).toBeNull();
    expect(xirr([], FLOOR)).toBeNull();
    // All the money went the same way.
    expect(xirr([['2024-01-01', '-1000'], ['2025-01-01', '-500']], FLOOR)).toBeNull();
    // Too short a period to annualise.
    expect(xirr([['2024-01-01', '-1000'], ['2024-02-01', '1100']], FLOOR)).toBeNull();
    // A total loss has no finite rate.
    expect(xirr([['2024-01-01', '-1000'], ['2025-01-01', '0']], FLOOR)).toBeNull();
  });

  it('ignores flows it cannot read rather than producing a wrong rate', () => {
    expect(
      xirr([['2024-01-01', '-1000'], ['not-a-date', '999'], ['2024-12-31', '1100']], FLOOR),
    ).toBeCloseTo(10.0, 2);
  });
});

describe('cagr', () => {
  it('matches the server', () => {
    expect(cagr(100, 200, 730, FLOOR)).toBeCloseTo(41.42, 2);
    expect(cagr(100, 110, 365, FLOOR)).toBeCloseTo(10.0, 2);
  });

  it('refuses to annualise a short run', () => {
    expect(cagr(100, 200, 89, FLOOR)).toBeNull();
  });

  it('has nothing to say without a cost or a value', () => {
    expect(cagr(0, 200, 400, FLOOR)).toBeNull();
    expect(cagr(100, 0, 400, FLOOR)).toBeNull();
  });
});

describe('groupReturns', () => {
  // Two holdings with opposite timing, shaped like the API sends them.
  const ROWS = [
    {
      invested: '1000.00',
      current_value: '2000.00',
      total_gain: '1000.00',
      compound_value: '2000.00',
      flows: [['2023-01-01', '-1000.00'], ['2025-01-01', '2000.00']],
    },
    {
      invested: '1000.00',
      current_value: '1100.00',
      total_gain: '100.00',
      compound_value: '1100.00',
      flows: [['2024-10-01', '-1000.00'], ['2025-01-01', '1100.00']],
    },
  ];
  const OPTIONS = { asOf: '2025-01-01', floorDays: FLOOR };

  it('adds the money up from the server figures', () => {
    const group = groupReturns(ROWS, OPTIONS);
    expect(group.invested).toBe(2000);
    expect(group.value).toBe(3100);
    expect(group.gain).toBe(1100);
  });

  it('simple is a ratio of sums', () => {
    expect(groupReturns(ROWS, OPTIONS).simple).toBeCloseTo(55.0, 2);
  });

  it('solves one rate over the merged flows rather than averaging two', () => {
    const group = groupReturns(ROWS, OPTIONS);
    const each = ROWS.map((row) => xirr(row.flows, FLOOR)).sort((a, b) => a - b);

    expect(group.xirr).not.toBeCloseTo((each[0] + each[1]) / 2, 2);
    // But it does sit between the worst and the best holding.
    expect(group.xirr).toBeGreaterThan(each[0]);
    expect(group.xirr).toBeLessThan(each[1]);
  });

  it('annualises from the earliest date money went in', () => {
    const group = groupReturns(ROWS, OPTIONS);
    expect(group.compound).toBeCloseTo(
      cagr(2000, 3100, daysBetween('2023-01-01', '2025-01-01'), FLOOR),
      6,
    );
  });

  it('has no rate for an empty filter', () => {
    const group = groupReturns([], OPTIONS);
    expect(group.simple).toBeNull();
    expect(group.xirr).toBeNull();
    expect(group.compound).toBeNull();
  });

  it('suppresses the annualised measures for a holding held too briefly', () => {
    const brief = [
      {
        invested: '1000.00',
        current_value: '1100.00',
        total_gain: '100.00',
        compound_value: '1100.00',
        flows: [['2024-12-01', '-1000.00'], ['2025-01-01', '1100.00']],
      },
    ];
    const group = groupReturns(brief, OPTIONS);
    expect(group.simple).toBeCloseTo(10.0, 2);
    expect(group.xirr).toBeNull();
    expect(group.compound).toBeNull();
  });
});
