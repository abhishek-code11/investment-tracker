import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DeleteDataPage } from './DeleteDataPage';
import { investments } from '../../api/endpoints';

const auth = vi.hoisted(() => ({ isAdmin: false, isSuperAdmin: false, familyName: 'Sharma' }));

vi.mock('../../api/endpoints', () => ({
  investments: { list: vi.fn(), erase: vi.fn() },
  users: { list: vi.fn() },
  families: { list: vi.fn() },
}));
vi.mock('../auth/AuthContext', () => ({ useAuth: () => auth }));

const holding = (id, name, overrides = {}) => ({
  id,
  name,
  category: 'STOCK',
  status: 'ACTIVE',
  opened_on: '2024-01-10',
  metrics: { current_value: '12000.00' },
  ...overrides,
});

const dialog = () => within(screen.getByRole('dialog'));

describe('DeleteDataPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.isAdmin = false;
    investments.list.mockResolvedValue({
      count: 2,
      next: null,
      previous: null,
      results: [holding(1, 'Infosys'), holding(2, 'TCS', { status: 'SOLD' })],
    });
    investments.erase.mockResolvedValue({ investments: 1, transactions: 3, names: ['Infosys'] });
  });

  it('deletes only what was ticked, after confirming', async () => {
    render(<DeleteDataPage />);
    await screen.findByText('Infosys');

    await userEvent.click(screen.getByLabelText('Select Infosys'));
    await userEvent.click(screen.getByRole('button', { name: /delete 1 selected/i }));

    // The confirmation names what is about to go.
    expect(dialog().getByText('Infosys')).toBeInTheDocument();
    await userEvent.click(dialog().getByRole('button', { name: /^delete$/i }));

    await waitFor(() => expect(investments.erase).toHaveBeenCalledTimes(1));
    expect(investments.erase).toHaveBeenCalledWith({ ids: [1], owner: null });
    expect(await screen.findByText(/Deleted 1 holding and 3 trades/)).toBeInTheDocument();
  });

  it('will not sweep the lot until the word is typed', async () => {
    render(<DeleteDataPage />);
    await screen.findByText('Infosys');

    await userEvent.click(screen.getByRole('button', { name: /erase your portfolio/i }));
    const go = dialog().getByRole('button', { name: /erase everything/i });
    expect(go).toBeDisabled();

    await userEvent.type(dialog().getByLabelText(/type delete to confirm/i), 'DELETE');
    expect(go).not.toBeDisabled();

    await userEvent.click(go);
    await waitFor(() => expect(investments.erase).toHaveBeenCalledTimes(1));
    expect(investments.erase).toHaveBeenCalledWith({ all: true, confirm: 'DELETE', owner: null });
  });

  it('tells an admin that naming nobody means every portfolio they can see', async () => {
    auth.isAdmin = true;
    render(<DeleteDataPage />);
    await screen.findByText('Infosys');

    expect(
      screen.getByRole('button', { name: /erase every portfolio you can see/i }),
    ).toBeInTheDocument();
  });
});
