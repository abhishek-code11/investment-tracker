import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { InvestmentRow } from './InvestmentRow';

const investment = (overrides = {}, metricOverrides = {}) => ({
  id: 1,
  name: 'Infosys',
  category: 'STOCK',
  category_display: 'Stocks',
  status: 'ACTIVE',
  status_display: 'Active',
  opened_on: '2024-01-10',
  owner_name: 'Alice',
  metrics: {
    invested: '10050.00',
    current_value: '12000.00',
    total_gain: '1950.00',
    return_pct: '19.40',
    valuation_source: 'MANUAL',
    holding_period: { days: 400, years: 1.1, label: '1 year 1 month' },
    ...metricOverrides,
  },
  ...overrides,
});

describe('InvestmentRow', () => {
  it('shows the value, the gain and the holding period', () => {
    render(<InvestmentRow investment={investment()} onOpen={() => {}} />);
    expect(screen.getByText(/Infosys/)).toBeInTheDocument();
    expect(screen.getByText(/1 year 1 month/)).toBeInTheDocument();
    expect(screen.getByText(/\+.*1,950/)).toBeInTheDocument();
    expect(screen.getByText(/19\.40%/)).toBeInTheDocument();
  });

  it('after a part-sale, shows the gain on what is held and the booked profit apart', () => {
    render(
      <InvestmentRow
        investment={investment(
          {},
          {
            invested: '23888.50',
            current_value: '75605.60',
            unrealized_gain: '51717.10',
            unrealized_return_pct: '216.49',
            booked_gain: '218825.40',
            total_gain: '270542.50',
            return_pct: '441.03',
          },
        )}
        onOpen={() => {}}
      />,
    );
    expect(screen.getByText(/51,717/)).toBeInTheDocument();
    expect(screen.getByText(/216\.49%/)).toBeInTheDocument();
    expect(screen.getByText(/2,18,825.*booked/)).toBeInTheDocument();
    expect(screen.queryByText(/441\.03%/)).not.toBeInTheDocument();
  });

  it('labels a loss in words as well as colour', () => {
    render(
      <InvestmentRow
        investment={investment({}, { total_gain: '-1950.00', return_pct: '-19.40' })}
        onOpen={() => {}}
      />,
    );
    expect(screen.getByText(/Loss of/)).toBeInTheDocument();
  });

  it('warns when no price has been recorded, so cost is not mistaken for value', () => {
    render(
      <InvestmentRow
        investment={investment({}, { valuation_source: 'COST', total_gain: '0.00' })}
        onOpen={() => {}}
      />,
    );
    expect(screen.getByText('No price yet')).toBeInTheDocument();
  });

  it('shows the owner only when asked (admin viewing the whole family)', () => {
    const { rerender } = render(<InvestmentRow investment={investment()} onOpen={() => {}} />);
    expect(screen.queryByText(/Alice/)).not.toBeInTheDocument();
    rerender(<InvestmentRow investment={investment()} showOwner onOpen={() => {}} />);
    expect(screen.getByText(/Alice/)).toBeInTheDocument();
  });

  it('shows what went in and came back for a closed holding, not zeros', () => {
    render(
      <InvestmentRow
        investment={investment(
          { status: 'SOLD', status_display: 'Sold' },
          { invested: '0.00', current_value: '0.00', total_invested: '954.00', total_proceeds: '630.00' },
        )}
        onOpen={() => {}}
      />,
    );
    expect(screen.getByText(/Invested .*954/)).toBeInTheDocument();
    expect(screen.getByText(/630/)).toBeInTheDocument();
    expect(screen.getByText('realised')).toBeInTheDocument();
  });

  it('opens the investment when activated', async () => {
    const onOpen = vi.fn();
    render(<InvestmentRow investment={investment()} onOpen={onOpen} />);
    await userEvent.click(screen.getByRole('button'));
    expect(onOpen).toHaveBeenCalledOnce();
  });
});
