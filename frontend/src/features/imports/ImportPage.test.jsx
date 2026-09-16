import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { ImportPage } from './ImportPage';
import { imports, users } from '../../api/endpoints';

const auth = vi.hoisted(() => ({ isAdmin: false, isSuperAdmin: false, familyName: 'Sharma' }));

vi.mock('../../api/endpoints', () => ({
  imports: { upload: vi.fn() },
  users: { list: vi.fn() },
  families: { list: vi.fn() },
}));
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }));

const DETECTED = {
  file: 'tradebook.csv',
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
      sources: ['tradebook.csv'],
      first_date: '2024-02-05',
      last_date: '2024-03-05',
      problem: '',
      isin: 'INE009A01021',
      splits: [{ txn_date: '2024-03-01', ratio: '10.000000' }],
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
      sources: ['tradebook.csv'],
      first_date: null,
      last_date: null,
      problem: 'This file sells 5 units of TCS that were never bought in it.',
      isin: 'INE467B01029',
      splits: [],
    },
  ],
  row_problems: [
    { row: 7, symbol: 'NIFTY24FEB', reason: 'FO is not an equity trade.', file: 'tradebook.csv' },
  ],
  totals: {
    instruments: 2,
    new_holdings: 1,
    existing_holdings: 0,
    trades: 2,
    duplicates: 0,
    skipped_rows: 1,
    blocked: 1,
    splits: 1,
    invested: '23000.00',
  },
};

const file = (name = 'tradebook.csv') =>
  new File(['symbol,quantity\nINFY,10\n'], name, { type: 'text/csv' });

/** Phone cards and the wide-screen table both render under jsdom. */
const shown = (matcher) => screen.getAllByText(matcher);
const missing = (matcher) => screen.queryAllByText(matcher);

const renderPage = () =>
  render(
    <MemoryRouter>
      <ImportPage />
    </MemoryRouter>,
  );

const upload = async (chosen = file()) => {
  renderPage();
  await userEvent.upload(screen.getByLabelText(/tradebooks/i), chosen);
};

describe('ImportPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.isAdmin = false;
    imports.upload.mockResolvedValue({ detections: [DETECTED], preview: PREVIEW });
    users.list.mockResolvedValue({ results: [{ id: 7, display_name: 'Bhavna', is_active: true }] });
  });

  it('previews the file on choosing it, without importing anything', async () => {
    await upload();

    await screen.findByText('tradebook.csv');
    expect(imports.upload).toHaveBeenCalledTimes(1);
    expect(imports.upload.mock.calls[0][1]).not.toMatchObject({ confirm: true });

    expect(shown('Infosys').length).toBeGreaterThan(0);
    expect(shown('New holding').length).toBeGreaterThan(0);
    // The instrument whose sales have no purchases is shown as blocked, with why.
    expect(shown('Blocked').length).toBeGreaterThan(0);
    expect(shown(/never bought in it/).length).toBeGreaterThan(0);
    // ...and a row the parser refused is in the same list, not hidden elsewhere.
    expect(shown(/not an equity trade/).length).toBeGreaterThan(0);
  });

  it('shows a split as a split rather than a sale', async () => {
    await upload();
    await screen.findByText('tradebook.csv');

    // A broker writes a split as a sale of the whole holding and a repurchase.
    // Saying so is what stops it reading as a disposal that never happened.
    expect(shown(/1:10 split/).length).toBeGreaterThan(0);
    expect(shown(/recorded as a split, not a sale/).length).toBeGreaterThan(0);
    expect(shown(/1 stock split was recognised/).length).toBeGreaterThan(0);
  });

  it('sends an opening purchase for a blocked instrument and re-reads the preview', async () => {
    await upload();
    await screen.findByText('tradebook.csv');
    expect(imports.upload).toHaveBeenCalledTimes(1);

    // The blocked instrument is the only one offered a way out, and it asks
    // where the units came from before it asks anything else.
    await userEvent.click(screen.getAllByRole('button', { name: /i bought them earlier/i })[0]);
    const dates = screen.getAllByLabelText(/bought on/i);
    await userEvent.type(dates[0], '2023-01-10');
    await userEvent.type(screen.getAllByLabelText(/units/i)[0], '5');
    await userEvent.type(screen.getAllByLabelText(/cost per unit/i)[0], '400');
    await userEvent.click(screen.getAllByRole('button', { name: /record opening purchase/i })[0]);

    expect(imports.upload).toHaveBeenCalledTimes(2);
    expect(imports.upload.mock.calls[1][1].openings).toEqual([
      {
        symbol: 'TCS',
        isin: 'INE467B01029',
        txn_date: '2023-01-10',
        quantity: '5',
        price_per_unit: '400',
      },
    ]);
    // It is a preview, not an import: nothing is committed by answering.
    expect(imports.upload.mock.calls[1][1]).not.toMatchObject({ confirm: true });
  });

  it('sends a demerger for a blocked instrument, naming the holding it came out of', async () => {
    await upload();
    await screen.findByText('tradebook.csv');
    expect(imports.upload).toHaveBeenCalledTimes(1);

    await userEvent.click(screen.getAllByRole('button', { name: /came from a demerger/i })[0]);
    // Only instruments that actually bought something can be a parent.
    await userEvent.selectOptions(screen.getAllByLabelText(/demerged from/i)[0], 'INFY');
    await userEvent.type(screen.getAllByLabelText(/demerged on/i)[0], '2024-02-15');
    await userEvent.type(screen.getAllByLabelText(/units received/i)[0], '44');
    await userEvent.type(screen.getAllByLabelText(/share of cost/i)[0], '20');
    await userEvent.click(screen.getAllByRole('button', { name: /^record demerger$/i })[0]);

    expect(imports.upload).toHaveBeenCalledTimes(2);
    expect(imports.upload.mock.calls[1][1].demergers).toEqual([
      {
        child_symbol: 'TCS',
        child_isin: 'INE467B01029',
        parent_symbol: 'INFY',
        parent_isin: 'INE009A01021',
        txn_date: '2024-02-15',
        units: '44',
        cost_percent: '20',
      },
    ]);
    // Still a preview: naming it commits nothing.
    expect(imports.upload.mock.calls[1][1]).not.toMatchObject({ confirm: true });
  });

  it('imports only when the button is pressed, and says what it did', async () => {
    await upload();
    const button = await screen.findByRole('button', { name: /import 2 trades/i });

    imports.upload.mockResolvedValue({
      detections: [DETECTED],
      preview: PREVIEW,
      applied: { trades_added: 2, holdings_created: 1, holdings_updated: 0, created: [], updated: [] },
    });
    await userEvent.click(button);

    await waitFor(() => expect(imports.upload).toHaveBeenCalledTimes(2));
    expect(imports.upload.mock.calls[1][1]).toMatchObject({ confirm: true });
    expect(await screen.findByText(/Imported 2 trades/)).toBeInTheDocument();
  });

  it('filters the lines down to one kind, and searches them', async () => {
    await upload();
    await screen.findByText('tradebook.csv');

    await userEvent.click(screen.getByRole('button', { name: /^blocked/i }));
    expect(missing('Infosys')).toHaveLength(0);
    expect(shown('TCS').length).toBeGreaterThan(0);

    await userEvent.click(screen.getByRole('button', { name: /^all/i }));
    await userEvent.type(screen.getByLabelText(/search this file/i), 'infy');
    expect(shown('Infosys').length).toBeGreaterThan(0);
    expect(missing(/never bought in it/)).toHaveLength(0);
  });

  it('reads several files as one batch and says which file a line came from', async () => {
    imports.upload.mockResolvedValue({
      detections: [DETECTED, { ...DETECTED, file: 'q2.csv' }],
      preview: {
        ...PREVIEW,
        groups: [{ ...PREVIEW.groups[0], sources: ['tradebook.csv', 'q2.csv'] }],
        row_problems: [],
      },
    });
    await upload([file(), file('q2.csv')]);

    await screen.findByText('2 files');
    expect(imports.upload.mock.calls[0][0]).toHaveLength(2);
    expect(shown(/q2\.csv/).length).toBeGreaterThan(0);
    // One of several files can be looked at on its own.
    expect(screen.getByLabelText(/which file/i)).toBeInTheDocument();
  });

  it('asks which broker it is rather than guessing', async () => {
    imports.upload.mockResolvedValue({
      detections: [
        {
          ...DETECTED,
          broker: null,
          broker_label: null,
          needs_choice: true,
          reason: 'The columns in that file only partly match a report we know.',
        },
      ],
    });
    await upload();

    expect(await screen.findByText('Not recognised')).toBeInTheDocument();
    expect(shown(/only partly match/).length).toBeGreaterThan(0);
    // No preview and no import button until the user says what the file is.
    expect(screen.queryByRole('button', { name: /^import/i })).not.toBeInTheDocument();

    imports.upload.mockResolvedValue({ detections: [DETECTED], preview: PREVIEW });
    await userEvent.selectOptions(screen.getByLabelText(/read it as/i), 'UPSTOX');
    await userEvent.click(screen.getByRole('button', { name: /read the file/i }));

    await waitFor(() => expect(imports.upload).toHaveBeenCalledTimes(2));
    expect(imports.upload.mock.calls[1][1]).toMatchObject({ broker: 'UPSTOX' });
    expect(await screen.findByRole('button', { name: /import 2 trades/i })).toBeInTheDocument();
  });

  it('reads the file again when an admin changes whose portfolio it lands in', async () => {
    // Otherwise one person's preview sits above another person's import.
    auth.isAdmin = true;
    await upload();
    await screen.findByText('tradebook.csv');

    const picker = await screen.findByLabelText(/import into/i);
    await waitFor(() => expect(picker).not.toBeDisabled());
    await userEvent.selectOptions(picker, '7');

    await waitFor(() => expect(imports.upload).toHaveBeenCalledTimes(2));
    expect(imports.upload.mock.calls[1][1]).toMatchObject({ owner: '7' });
    expect(imports.upload.mock.calls[1][1].confirm).toBeUndefined();
  });

  it('shows what the server says about a file it cannot read', async () => {
    imports.upload.mockRejectedValue(new Error('That file could not be opened as a spreadsheet.'));
    await upload();
    expect(await screen.findByText(/could not be opened/)).toBeInTheDocument();
  });
});
