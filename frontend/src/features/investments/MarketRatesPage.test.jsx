import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { MarketRatesPage } from './MarketRatesPage';
import { marketPrices } from '../../api/endpoints';

vi.mock('../../api/endpoints', () => ({
  marketPrices: { list: vi.fn(), set: vi.fn() },
}));

const GROUPS = [
  {
    key: 'METAL:GOLD',
    name: 'Gold',
    label: 'Gold (per gram, pure)',
    kind: 'METAL',
    metal: 'GOLD',
    holdings: 3,
    names: ['22K chain', '24K coin', 'SafeGold'],
    reference: '14940.0000',
    as_of: '2026-09-07',
    source: 'REFERENCE',
  },
  {
    key: 'METAL:SILVER',
    name: 'Silver',
    label: 'Silver (per gram, pure)',
    kind: 'METAL',
    metal: 'SILVER',
    holdings: 1,
    names: ['Silver bowl'],
    reference: null,
    as_of: null,
    source: null,
  },
  {
    key: 'TICKER:INFY.NS',
    name: 'INFY.NS',
    label: 'INFY.NS',
    kind: 'TICKER',
    metal: null,
    holdings: 2,
    names: ['Infosys demat', 'Infosys old folio'],
    reference: '1650.0000',
    as_of: '2026-09-08',
    source: 'API',
  },
];

const renderPage = () =>
  render(
    <MemoryRouter>
      <MarketRatesPage />
    </MemoryRouter>,
  );

describe('MarketRatesPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    marketPrices.list.mockResolvedValue({ groups: GROUPS });
    marketPrices.set.mockResolvedValue({ detail: 'Gold set for 3 holdings.', count: 3 });
  });

  it('shows metals up front and folds the listed markets away', async () => {
    renderPage();
    await screen.findByText('Gold');
    expect(screen.getByText('Silver')).toBeInTheDocument();
    // Shares are normally fetched live, so they start collapsed.
    expect(screen.queryByText('INFY.NS')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /show 1/i }));
    expect(screen.getByText('INFY.NS')).toBeInTheDocument();
  });

  it('prefills gold per 10 grams and silver per kilogram', async () => {
    renderPage();
    await screen.findByText('Gold');
    const [gold, silver] = screen.getAllByLabelText(/New rate/);
    // 14940/g is what a jeweller calls 149400 per 10 g.
    expect(gold).toHaveValue(149400);
    expect(silver).toHaveValue(null); // no rate on file yet
    expect(screen.getByDisplayValue('Per 10 grams')).toBeInTheDocument();
    expect(screen.getByDisplayValue('Per kilogram')).toBeInTheDocument();
  });

  it('will not offer to save until something actually changes', async () => {
    renderPage();
    await screen.findByText('Gold');
    expect(screen.getByRole('button', { name: /no changes to save/i })).toBeDisabled();
  });

  it('counts only the rates that moved, and saves just those', async () => {
    renderPage();
    await screen.findByText('Gold');

    const [gold] = screen.getAllByLabelText(/New rate/);
    await userEvent.clear(gold);
    await userEvent.type(gold, '150000');

    const save = await screen.findByRole('button', { name: /save 1 rate/i });
    await userEvent.click(save);

    await waitFor(() => expect(marketPrices.set).toHaveBeenCalledTimes(1));
    // Converted to the per-gram figure the ledger stores, not the quoted rate.
    expect(marketPrices.set).toHaveBeenCalledWith('METAL:GOLD', '15000', expect.any(String));
    expect(await screen.findByText(/Gold set for 3 holdings/)).toBeInTheDocument();
  });

  it('restates the same rate when the lot size changes, rather than repricing', async () => {
    renderPage();
    await screen.findByText('Gold');

    await userEvent.selectOptions(screen.getByDisplayValue('Per 10 grams'), '1');
    const [gold] = screen.getAllByLabelText(/New rate/);
    // Still 14940 a gram - switching the unit must not move the price.
    expect(gold).toHaveValue(14940);
    expect(screen.getByRole('button', { name: /no changes to save/i })).toBeDisabled();
  });

  it('searches every market by its own name or a holding priced off it', async () => {
    renderPage();
    await screen.findByText('Gold');

    const box = screen.getByLabelText(/search rates/i);
    // A holding name, and a folded-away market - the search unfolds it.
    await userEvent.type(box, 'infosys');
    expect(screen.getByText('INFY.NS')).toBeInTheDocument();
    expect(screen.queryByText('Gold')).not.toBeInTheDocument();

    await userEvent.clear(box);
    await userEvent.type(box, 'platinum');
    expect(await screen.findByText('No matches')).toBeInTheDocument();
  });

  it('says so when there is nothing to price yet', async () => {
    marketPrices.list.mockResolvedValue({ groups: [] });
    renderPage();
    expect(await screen.findByText(/No rates to set yet/)).toBeInTheDocument();
  });

  it('reports a market that failed without hiding the ones that worked', async () => {
    marketPrices.set.mockRejectedValue(Object.assign(new Error('Too many attempts.'), {}));
    renderPage();
    await screen.findByText('Gold');

    const [gold] = screen.getAllByLabelText(/New rate/);
    await userEvent.clear(gold);
    await userEvent.type(gold, '150000');
    await userEvent.click(await screen.findByRole('button', { name: /save 1 rate/i }));

    expect(await screen.findByText(/Gold — Too many attempts\./)).toBeInTheDocument();
  });
});
