import { useState } from 'react';
import { auth } from '../../api/endpoints';
import { useAuth } from '../auth/AuthContext';
import { useSubmit } from '../../hooks/useResource';
import { Alert, Badge, Button, Card } from '../../components/Ui';
import { TextInput } from '../../components/Field';
import { formatDate } from '../../utils/format';

const ROLE_LABELS = {
  SUPER_ADMIN: 'Super admin',
  FAMILY_ADMIN: 'Family admin',
  MEMBER: 'Family member',
};

const ACCESS_LABELS = {
  SUPER_ADMIN: 'Every family and every portfolio',
  FAMILY_ADMIN: 'Your whole family',
  MEMBER: 'Your own investments',
};

export function ProfilePage() {
  const { user, logout, isAdmin } = useAuth();
  const [form, setForm] = useState({ current_password: '', new_password: '', confirm: '' });
  const [errors, setErrors] = useState({});
  const [done, setDone] = useState(false);

  const change = useSubmit(() => auth.changePassword(form.current_password, form.new_password));

  const set = (name) => (event) => {
    setForm({ ...form, [name]: event.target.value });
    setErrors({ ...errors, [name]: undefined });
    setDone(false);
  };

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = {};
    if (!form.current_password) found.current_password = 'Enter your current password.';
    if (form.new_password.length < 10) found.new_password = 'Use at least 10 characters.';
    if (form.new_password !== form.confirm) found.confirm = 'The two passwords do not match.';
    setErrors(found);
    if (Object.keys(found).length) return;

    try {
      await change.submit();
      setForm({ current_password: '', new_password: '', confirm: '' });
      setDone(true);
    } catch {
      /* surfaced below */
    }
  };

  const fieldError = (name) => errors[name] || change.fieldErrors[name];

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <Card>
        <div className="row-between" style={{ alignItems: 'flex-start' }}>
          <div>
            <h2 style={{ fontSize: 17, fontWeight: 620 }}>{user.display_name || user.username}</h2>
            <div className="faint">{user.email}</div>
          </div>
          {isAdmin && <Badge tone="accent">{ROLE_LABELS[user.role] || 'Admin'}</Badge>}
        </div>
        <dl style={{ marginTop: 12 }}>
          <div className="kv">
            <dt>Username</dt>
            <dd>{user.username}</dd>
          </div>
          <div className="kv">
            <dt>Member since</dt>
            <dd>{formatDate(user.date_joined)}</dd>
          </div>
          <div className="kv">
            <dt>Family</dt>
            <dd>{user.family_name || 'Not assigned'}</dd>
          </div>
          <div className="kv">
            <dt>Role</dt>
            <dd>{ROLE_LABELS[user.role] || 'Family member'}</dd>
          </div>
          <div className="kv">
            <dt>Can see</dt>
            <dd>{ACCESS_LABELS[user.role] || 'Your own investments'}</dd>
          </div>
        </dl>
      </Card>

      <Card>
        <div className="card-head">
          <h2>Change password</h2>
        </div>
        <form onSubmit={onSubmit} className="stack" noValidate>
          {change.error && <Alert>{change.error}</Alert>}
          {done && <Alert tone="success">Password changed.</Alert>}

          <TextInput
            label="Current password"
            type="password"
            autoComplete="current-password"
            required
            value={form.current_password}
            error={fieldError('current_password')}
            onChange={set('current_password')}
          />
          <TextInput
            label="New password"
            type="password"
            autoComplete="new-password"
            required
            value={form.new_password}
            error={fieldError('new_password')}
            onChange={set('new_password')}
            hint="At least 10 characters, and not a common password."
          />
          <TextInput
            label="Confirm new password"
            type="password"
            autoComplete="new-password"
            required
            value={form.confirm}
            error={fieldError('confirm')}
            onChange={set('confirm')}
          />
          <Button type="submit" loading={change.pending}>
            {change.pending ? 'Saving…' : 'Change password'}
          </Button>
        </form>
      </Card>

      <Button variant="secondary" onClick={logout}>
        Sign out
      </Button>
    </div>
  );
}
