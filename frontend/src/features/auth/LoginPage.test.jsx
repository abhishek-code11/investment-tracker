import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { LoginPage } from './LoginPage';
import { AuthProvider } from './AuthContext';
import { ThemeProvider } from '../theme/ThemeContext';
import { ApiError } from '../../api/client';
import { auth } from '../../api/endpoints';

vi.mock('../../api/endpoints', () => ({
  auth: { me: vi.fn(), login: vi.fn(), logout: vi.fn(), changePassword: vi.fn() },
}));

vi.mock('../../api/client', async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, ensureCsrf: vi.fn(() => Promise.resolve()) };
});

const renderLogin = () =>
  render(
    <ThemeProvider>
      <MemoryRouter>
        <AuthProvider>
          <LoginPage />
        </AuthProvider>
      </MemoryRouter>
    </ThemeProvider>,
  );

describe('LoginPage', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.me.mockRejectedValue(new ApiError('Not signed in', { status: 403 }));
  });

  it('sends the credentials the user typed', async () => {
    auth.login.mockResolvedValue({ id: 1, username: 'alice', is_admin: false });
    renderLogin();

    await userEvent.type(screen.getByLabelText(/username or email/i), 'alice');
    await userEvent.type(screen.getByLabelText(/^password/i), 'correct-horse');
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));

    await waitFor(() => expect(auth.login).toHaveBeenCalledWith('alice', 'correct-horse'));
  });

  it('shows the server message and clears the password on a bad login', async () => {
    auth.login.mockRejectedValue(new ApiError('Invalid credentials.', { status: 400 }));
    renderLogin();

    await userEvent.type(screen.getByLabelText(/username or email/i), 'alice');
    const password = screen.getByLabelText(/^password/i);
    await userEvent.type(password, 'wrong');
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid credentials.');
    await waitFor(() => expect(password).toHaveValue(''));
    // The username survives the failure so the user does not retype it.
    expect(screen.getByLabelText(/username or email/i)).toHaveValue('alice');
  });

  it('surfaces a network failure in plain language', async () => {
    auth.login.mockRejectedValue(new ApiError('We could not reach the server. Check your connection and try again.'));
    renderLogin();

    await userEvent.type(screen.getByLabelText(/username or email/i), 'alice');
    await userEvent.type(screen.getByLabelText(/^password/i), 'secret-secret');
    await userEvent.click(screen.getByRole('button', { name: /sign in/i }));

    expect(await screen.findByRole('alert')).toHaveTextContent(/could not reach the server/i);
  });
});
