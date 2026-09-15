import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { NotificationsBell } from './NotificationsBell';
import { notifications } from '../../api/endpoints';

vi.mock('../../api/endpoints', () => ({
  notifications: { list: vi.fn(), mark: vi.fn() },
}));

const notice = (overrides = {}) => ({
  key: 'QUICK_GAIN:1',
  kind: 'QUICK_GAIN',
  kind_label: 'Quick gain',
  tone: 'positive',
  title: 'Infosys is up 40.00% in 1 month',
  detail: 'A gain on a holding this young is taxed as short-term if it is realised now.',
  figures: [
    { label: 'Invested', value: '10000.00' },
    { label: 'Worth now', value: '14000.00' },
  ],
  priority: 40,
  investment_id: 1,
  owner_name: 'alice',
  on: null,
  seen: false,
  ...overrides,
});

const FEED = {
  notices: [
    notice(),
    notice({
      key: 'MATURING:2',
      kind: 'MATURING',
      kind_label: 'Maturing',
      tone: 'info',
      title: 'HDFC 5 year FD matures in 12 days',
      detail: 'HDFC Bank · 7.1% · 27 Sep 2026.',
      figures: [{ label: 'Value at maturity', value: '212000.00' }],
      priority: 20,
      investment_id: 2,
    }),
  ],
  unread: 2,
  kinds: [
    { kind: 'MATURING', label: 'Maturing' },
    { kind: 'QUICK_GAIN', label: 'Quick gain' },
  ],
};

const panel = () => within(screen.getByRole('dialog'));

const renderBell = () =>
  render(
    <MemoryRouter>
      <NotificationsBell />
    </MemoryRouter>,
  );

describe('NotificationsBell', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    notifications.list.mockResolvedValue(FEED);
    notifications.mark.mockResolvedValue({ ...FEED, unread: 0 });
  });

  it('carries the unread count, and clears it on opening', async () => {
    renderBell();
    const bell = await screen.findByRole('button', { name: /2 unread/i });

    await userEvent.click(bell);
    expect(panel().getByText(/up 40.00%/)).toBeInTheDocument();
    expect(panel().getByText(/matures in 12 days/)).toBeInTheDocument();
    // Amounts are formatted here, from the decimal strings the server sends.
    expect(panel().getByText('₹14,000')).toBeInTheDocument();

    // Opening a bell is reading it.
    await waitFor(() => expect(notifications.mark).toHaveBeenCalledWith({ action: 'seen', all: true }));
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /2 unread/i })).not.toBeInTheDocument(),
    );
  });

  it('puts a single notice away on request', async () => {
    renderBell();
    await userEvent.click(await screen.findByRole('button', { name: /2 unread/i }));

    await userEvent.click(panel().getByRole('button', { name: /dismiss: infosys/i }));
    expect(notifications.mark).toHaveBeenCalledWith({
      action: 'dismiss',
      keys: ['QUICK_GAIN:1'],
    });
  });

  it('narrows the list to one kind', async () => {
    renderBell();
    await userEvent.click(await screen.findByRole('button', { name: /2 unread/i }));

    await userEvent.click(panel().getByRole('button', { name: /^maturing/i }));
    expect(panel().queryByText(/up 40.00%/)).not.toBeInTheDocument();
    expect(panel().getByText(/matures in 12 days/)).toBeInTheDocument();
  });

  it('says so plainly when there is nothing to flag', async () => {
    notifications.list.mockResolvedValue({ notices: [], unread: 0, kinds: FEED.kinds });
    renderBell();

    const bell = await screen.findByRole('button', { name: /^notifications$/i });
    await userEvent.click(bell);

    expect(panel().getByText(/nothing to flag/i)).toBeInTheDocument();
    expect(notifications.mark).not.toHaveBeenCalled();
  });
});
