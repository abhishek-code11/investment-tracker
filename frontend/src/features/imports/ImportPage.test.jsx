import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ImportPage } from './ImportPage';
import { imports } from '../../api/endpoints';

vi.mock('../../api/endpoints', () => ({ imports: { upload: vi.fn() } }));
vi.mock('../auth/AuthContext', () => ({ useAuth: () => ({ isAdmin: false }) }));

const DETECTED = {
  broker: 'ZERODHA',
  broker_label: 'Zerodha (Kite)',
  report: 'TRADEBOOK',
  report_label: 'Tradebook',
  confidence: 0.83,
  needs_choice: false,
  reason: '',
  sheet: 'tradebook',
  columns: { symbol: 'symbol', quantity: 'quantity' },
  choices: [
    { broker: 'ZERODHA', broker_label: 'Zerodha (Kite)', report: 'TRADEBOOK', report_label: 'Tradebook' },
    { broker: 'UPSTOX', broker_label: 'Upstox', report: 'TRADEBOOK', report_label: 'Tradebook' },
  ],
};

const PREVIEW = {
  groups: [
    {
      key: 'INE009A01021',
      symbol: 'INFY',
      name: 'Infosys',
      action: 'CREATE',
      new_trades: 2,
      duplicates: 0,
      buys: 2,
      sells: 0,
      units_in: '15.000000',
      units_out: '0.000000',
      invested: '23000.00',
      first_date: '2024-02-05',
      last_date: '2024-03-05',
      problem: '',
    },
    {
      key: 'INE467B01029',
      symbol: 'TCS',
      name: 'TCS',
      action: 'SKIP',
      new_trades: 0,
      duplicates: 0,
      buys: 0,
      sells: 1,
      units_in: '0.000000',
      units_out: '5.000000',
      invested: '0.00',
      first_date: null,
      last_date: null,
      problem: 'This file sells 5 units of TCS that were never bought in it.',
    },
  ],
  row_problems: [{ row: 7, symbol: 'NIFTY24FEB', reason: 'FO is not an equity trade.' }],
  totals: {
    instruments: 2,
    new_holdings: 1,
    existing_holdings: 0,
    trades: 2,
    duplicates: 0,
    skipped_rows: 1,
    blocked: 1,
    invested: '23000.00',
  },
};

const file = (name = 'tradebook.csv') =>
  new File(['symbol,quantity\nINFY,10\n'], name, { type: 'text/csv' });

const renderPage = () =>
  render(
    <MemoryRouter>
      <ImportPage />
    </MemoryRouter>,
  );

const upload = async () => {
  renderPage();
  await userEvent.upload(screen.getByLabelText(/tradebook/i), file());
};

describe('ImportPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    imports.upload.mockResolvedValue({ detection: DETECTED, preview: PREVIEW });
  });

  it('previews the file on choosing it, without importing anything', async () => {
    await upload();

    await screen.findByText('Zerodha (Kite)');
    expect(imports.upload).toHaveBeenCalledTimes(1);
    expect(imports.upload.mock.calls[0][1]).not.toMatchObject({ confirm: true });

    expect(screen.getByText('Infosys')).toBeInTheDocument();
    expect(screen.getByText('New holding')).toBeInTheDocument();
    // The instrument whose sales have no purchases is shown as skipped, with why.
    expect(screen.getByText('Skipped')).toBeInTheDocument();
    expect(screen.getByText(/never bought in it/)).toBeInTheDocument();
    expect(screen.getByText(/not an equity trade/)).toBeInTheDocument();
  });

  it('imports only when the button is pressed, and says what it did', async () => {
    await upload();
    const button = await screen.findByRole('button', { name: /import 2 trades/i });

    imports.upload.mockResolvedValue({
      detection: DETECTED,
      preview: PREVIEW,
      applied: { trades_added: 2, holdings_created: 1, holdings_updated: 0, created: [], updated: [] },
    });
    await userEvent.click(button);

    await waitFor(() => expect(imports.upload).toHaveBeenCalledTimes(2));
    expect(imports.upload.mock.calls[1][1]).toMatchObject({ confirm: true });
    expect(await screen.findByText(/Imported 2 trades/)).toBeInTheDocument();
  });

  it('asks which broker it is rather than guessing', async () => {
    imports.upload.mockResolvedValue({
      detection: {
        ...DETECTED,
        broker: null,
        broker_label: null,
        needs_choice: true,
        reason: 'The columns in that file only partly match a report we know.',
      },
    });
    await upload();

    expect(await screen.findByText(/only partly match/)).toBeInTheDocument();
    // No preview and no import button until the user says what the file is.
    expect(screen.queryByRole('button', { name: /^import/i })).not.toBeInTheDocument();

    imports.upload.mockResolvedValue({ detection: DETECTED, preview: PREVIEW });
    await userEvent.selectOptions(screen.getByLabelText(/read it as/i), 'UPSTOX');
    await userEvent.click(screen.getByRole('button', { name: /read the file/i }));

    await waitFor(() => expect(imports.upload).toHaveBeenCalledTimes(2));
    expect(imports.upload.mock.calls[1][1]).toMatchObject({ broker: 'UPSTOX' });
    expect(await screen.findByRole('button', { name: /import 2 trades/i })).toBeInTheDocument();
  });

  it('shows what the server says about a file it cannot read', async () => {
    imports.upload.mockRejectedValue(new Error('That file could not be opened as a spreadsheet.'));
    await upload();
    expect(await screen.findByText(/could not be opened/)).toBeInTheDocument();
  });
});
