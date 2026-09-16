import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { PerformanceReport } from './PerformanceReport';
import { reports } from '../../api/endpoints';

vi.mock('../../api/endpoints', () => ({
  reports: { performance: vi.fn() },
  users: { list: vi.fn() },
  families: { list: vi.fn() },
}));
vi.mock('../auth/AuthContext', () => ({
  useAuth: () => ({ isAdmin: false, isSuperAdmin: false, familyName: 'Sharma' }),
}));

const holding = (overrides = {}) => ({
  id: 1,
  name: 'Infosys',
  category: 'STOCK',
  category_display: 'Stocks',
  owner_name: 'Alice',
  status: 'ACTIVE',
  opened_on: '2024-03-23',
  closed_on: null,
  holding_period: { days: 907, years: 2.48, label: '2 years 5 months' },
  holding_bucket: 'OVER_1Y',
  holding_buckets: ['OVER_1Y'],
  units_held: '10.000000',
  invested: '10000.00',
  current_value: '14000.00',
  compound_value: '14000.00',
  total_gain: '4000.00',
  return_pct: '40.00',
  annualised_pct: '14.20',
  returns: { simple: 40, compound: 14.2, xirr: 15.1 },
  flows: [['2024-03-23', -10000], ['2026-09-16', 14000]],
  open_lots: 1,
  purchases: 1,
  shortest_hold: null,
  valuation_source: 'MANUAL',
  ...overrides,
});

const PAYLOAD = {
  as_of: '2026-09-16',
  annualise_floor_days: 90,
  portfolio: { returns: { simple: 40, compound: 14.2, xirr: 15.1 } },
  return_bases: [
    { key: 'simple', label: 'Simple', note: 'Total gain as a share of what you put in.' },
    { key: 'compound', label: 'Compound (CAGR)', note: 'Annualised from the first day.' },
    { key: 'xirr', label: 'XIRR', note: 'Annualised over the actual dates money moved.' },
  ],
  buckets: [
    { key: '6M_TO_1Y', label: '6 months to 1 year', from_days: 183, to_days: 365 },
    { key: 'OVER_1Y', label: 'More than 1 year', from_days: 366, to_days: null },
  ],
  holdings: [holding(), holding({ id: 2, name: 'TCS', category: 'MUTUAL_FUND' })],
  lots: [holding({ id: '1-9', investment_id: 1, lot_id: 9 })],
};

/** Phone cards and the wide-screen table both render under jsdom. */
const shown = (matcher) => screen.getAllByText(matcher);

const renderReport = () =>
  render(
    <MemoryRouter>
      <PerformanceReport owner={null} family={null} />
    </MemoryRouter>,
  );

describe('PerformanceReport', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    reports.performance.mockResolvedValue(PAYLOAD);
  });

  it('survives the first render having no data yet', async () => {
    // The loading render returns early. Every hook has to run before that
    // point, or the render that *does* have data runs more of them and React
    // refuses - which took the whole tab down rather than one card.
    renderReport();
    await waitFor(() => expect(reports.performance).toHaveBeenCalled());

    expect(await screen.findByText(/whole portfolio/i)).toBeInTheDocument();
    expect(shown('Infosys').length).toBeGreaterThan(0);
  });

  it('subtotals only the rows left after a filter', async () => {
    renderReport();
    await screen.findAllByText('Infosys');

    await userEvent.selectOptions(screen.getByLabelText(/category/i), 'MUTUAL_FUND');
    expect(shown('TCS').length).toBeGreaterThan(0);
    expect(screen.queryAllByText('Infosys')).toHaveLength(0);
  });

  it('reports a failure instead of rendering half a page', async () => {
    reports.performance.mockRejectedValue(new Error('Server said no.'));
    renderReport();
    expect(await screen.findByText(/couldn't load this report/i)).toBeInTheDocument();
  });
});
