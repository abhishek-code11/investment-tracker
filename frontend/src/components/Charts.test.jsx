import { describe, expect, it } from 'vitest';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { TrendChart } from './Charts';
import { currencyCompact, formatDate } from '../utils/format';

const POINTS = [
  { date: '2026-07-31', invested: '100000.00', current_value: '105000.00', realized_gain: '0.00' },
  { date: '2026-08-31', invested: '150000.00', current_value: '160000.00', realized_gain: '2000.00' },
  { date: '2026-09-13', invested: '150000.00', current_value: '171000.00', realized_gain: '2000.00' },
];

/** The axis gutter repeats the max and min, so read-out assertions scope to the caption. */
const readout = () => within(document.querySelector('figcaption'));

/** Months valued at cost because no price had been recorded yet. */
const COST_FIRST = [
  { date: '2026-07-31', invested: '100000.00', current_value: '100000.00', realized_gain: '0.00', estimated: '100000.00' },
  { date: '2026-08-31', invested: '150000.00', current_value: '150000.00', realized_gain: '0.00', estimated: '150000.00' },
  { date: '2026-09-13', invested: '150000.00', current_value: '171000.00', realized_gain: '0.00', estimated: '0.00' },
];

describe('TrendChart', () => {
  it('reads out the last month, and any other one from the keyboard', async () => {
    render(<TrendChart points={POINTS} />);
    expect(screen.getByText(formatDate('2026-09-13'))).toBeInTheDocument();
    expect(readout().getByText(currencyCompact('171000.00'))).toBeInTheDocument();

    await userEvent.tab();
    expect(document.activeElement).toBe(screen.getByRole('img'));
    await userEvent.keyboard('{ArrowLeft}');

    expect(screen.getByText(formatDate('2026-08-31'))).toBeInTheDocument();
    expect(readout().getByText(currencyCompact('160000.00'))).toBeInTheDocument();
  });

  it('measures from the first pinned point, and keeps measuring as the cursor moves', async () => {
    render(<TrendChart points={POINTS} />);
    await userEvent.tab();

    // Pin the latest month, then read backwards from it.
    await userEvent.keyboard('{Enter}');
    await userEvent.keyboard('{ArrowLeft}');
    expect(
      screen.getByText(`${formatDate('2026-08-31')} → ${formatDate('2026-09-13')}`),
    ).toBeInTheDocument();
    // Invested did not move over that month, so the whole rise is gain -
    // the same figure twice, against Value and against Gain.
    expect(screen.getAllByText(`+${currencyCompact(11000)}`)).toHaveLength(2);

    // Still un-committed: moving again re-reads the change from the same pin.
    await userEvent.keyboard('{ArrowLeft}');
    expect(
      screen.getByText(`${formatDate('2026-07-31')} → ${formatDate('2026-09-13')}`),
    ).toBeInTheDocument();
    expect(screen.getByText(`+${currencyCompact(66000)}`)).toBeInTheDocument();

    // The second commit freezes it; the third clears back to a plain read-out.
    await userEvent.keyboard('{Enter}');
    expect(screen.getByText('Click to clear')).toBeInTheDocument();
    await userEvent.keyboard('{Enter}');
    expect(readout().getByText(currencyCompact('105000.00'))).toBeInTheDocument();
  });

  it('reads a pin on either side of the cursor from the earlier date to the later', async () => {
    render(<TrendChart points={POINTS} />);
    await userEvent.tab();

    // Pinned first, compared second - the opposite order to the test above.
    await userEvent.keyboard('{Home}');
    await userEvent.keyboard('{Enter}');
    await userEvent.keyboard('{End}');

    expect(
      screen.getByText(`${formatDate('2026-07-31')} → ${formatDate('2026-09-13')}`),
    ).toBeInTheDocument();
    expect(screen.getByText(`+${currencyCompact(66000)}`)).toBeInTheDocument();

    await userEvent.keyboard('{Escape}');
    expect(screen.queryByText(`+${currencyCompact(66000)}`)).not.toBeInTheDocument();
  });

  it('scales the axis to the data rather than pinning it to zero', () => {
    // Values in the lakhs measured from zero are a flat line in the top tenth
    // of the plot, which is exactly the movement the chart exists to show.
    render(<TrendChart points={POINTS} />);
    expect(screen.queryByText('₹0')).not.toBeInTheDocument();
    // 171000 high, 100000 low, padded by 6% of the span they cover.
    expect(screen.getByText(currencyCompact(175260))).toBeInTheDocument();
  });

  it('says which months are carried at cost rather than priced', () => {
    render(<TrendChart points={COST_FIRST} />);
    // The date it names is the first priced month, not the last cost one.
    expect(
      screen.getByText(`Dashed until ${formatDate('2026-09-13')} — no price was recorded before then, so those months are carried at cost.`),
    ).toBeInTheDocument();
  });

  it('says so plainly when nothing has ever been priced', () => {
    const all = COST_FIRST.map((point) => ({ ...point, estimated: point.current_value }));
    render(<TrendChart points={all} />);
    expect(screen.getByText(/what you paid, not what it is worth/i)).toBeInTheDocument();
  });

  it('discloses a partly unpriced month, which is the usual case', () => {
    // A few holdings with no price yet, carried at cost inside a real total:
    // nothing about the line shows it, and the step when the price arrives
    // reads as a market move.
    const partly = [
      { ...COST_FIRST[0], current_value: '100000.00', estimated: '9000.00' },
      { ...COST_FIRST[1], current_value: '150000.00', estimated: '12000.00' },
      { ...COST_FIRST[2], estimated: '0.00' },
    ];
    render(<TrendChart points={partly} />);
    expect(screen.getByText(/up to 9% of the value was carried at cost/i)).toBeInTheDocument();
    expect(screen.getByText(/the price arriving rather than the market moving/i)).toBeInTheDocument();
  });

  it('plots the gain those two lines imply', () => {
    render(<TrendChart points={POINTS} mode="gain" />);
    // 171000 held - 150000 put in + 2000 already booked.
    expect(readout().getByText(currencyCompact(23000))).toBeInTheDocument();
    expect(screen.queryByText(currencyCompact('150000.00'))).not.toBeInTheDocument();
  });
});
