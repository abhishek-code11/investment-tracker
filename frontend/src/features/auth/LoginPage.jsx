import { useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from './AuthContext';
import { useSubmit } from '../../hooks/useResource';
import { Alert, Button, Card } from '../../components/Ui';
import { TextInput } from '../../components/Field';
import { ThemeToggle } from '../theme/ThemeToggle';

export function LoginPage() {
  const { login, status } = useAuth();
  const location = useLocation();
  const [identifier, setIdentifier] = useState('');
  const [password, setPassword] = useState('');
  const { submit, pending, error, fieldErrors } = useSubmit(login);

  if (status === 'authenticated') {
    return <Navigate to={location.state?.from || '/'} replace />;
  }

  const onSubmit = (event) => {
    event.preventDefault();
    submit(identifier, password).catch(() => setPassword(''));
  };

  return (
    <div className="auth-page">
      <div className="auth-card">
        <div className="auth-top">
          <ThemeToggle />
        </div>
        <div className="auth-brand">
          <span className="brand-mark brand-mark-lg" aria-hidden="true">
            ₹
          </span>
          <h1>Investment Tracker</h1>
          <p>Sign in to see your portfolio.</p>
        </div>

        <Card>
          <form onSubmit={onSubmit} className="stack" noValidate>
            {error && <Alert>{error}</Alert>}

            <TextInput
              label="Username or email"
              required
              autoComplete="username"
              autoCapitalize="none"
              autoFocus
              value={identifier}
              error={fieldErrors.identifier}
              onChange={(event) => setIdentifier(event.target.value)}
            />
            <TextInput
              label="Password"
              type="password"
              required
              autoComplete="current-password"
              value={password}
              error={fieldErrors.password}
              onChange={(event) => setPassword(event.target.value)}
            />
            <Button type="submit" className="btn-block" loading={pending}>
              {pending ? 'Signing in…' : 'Sign in'}
            </Button>
          </form>
        </Card>

        <p className="faint" style={{ textAlign: 'center', marginTop: 14 }}>
          Accounts are created by the family administrator.
        </p>
      </div>
    </div>
  );
}
