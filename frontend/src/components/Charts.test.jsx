import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { TrendChart } from './Charts';
import { currencyCompact, formatDate } from '../utils/format';

const POINTS = [
  { date: '2026-07-31', invested: '100000.00', current_value: '105000.00', realized_gain: '0.00' },
  { date: '2026-08-31', invested: '150000.00', current_value: '160000.00', realized_gain: '2000.00' },
  { date: '2026-09-13', invested: '150000.00', current_value: '171000.00', realized_gain: '2000.00' },
];

describe('TrendChart', () => {
  it('reads out the last month, and any other one from the keyboard', async () => {
    render(<TrendChart points={POINTS} />);
    expect(screen.getByText(formatDate('2026-09-13'))).toBeInTheDocument();
    expect(screen.getByText(currencyCompact('171000.00'))).toBeInTheDocument();

    await userEvent.tab();
    expect(document.activeElement).toBe(screen.getByRole('img'));
    await userEvent.keyboard('{ArrowLeft}');

    expect(screen.getByText(formatDate('2026-08-31'))).toBeInTheDocument();
    expect(screen.getByText(currencyCompact('160000.00'))).toBeInTheDocument();
  });

  it('plots the gain those two lines imply', () => {
    render(<TrendChart points={POINTS} mode="gain" />);
    // 171000 held - 150000 put in + 2000 already booked.
    expect(screen.getByText(currencyCompact(23000))).toBeInTheDocument();
    expect(screen.queryByText(currencyCompact('150000.00'))).not.toBeInTheDocument();
  });
});
