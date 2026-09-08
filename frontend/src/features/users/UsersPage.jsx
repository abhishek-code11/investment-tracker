import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { users as usersApi } from '../../api/endpoints';
import { useResource, useSubmit } from '../../hooks/useResource';
import { Alert, Badge, Button, Card, Skeleton, StatePanel } from '../../components/Ui';
import { Modal } from '../../components/Modal';
import { SelectInput, TextInput } from '../../components/Field';
import { PlusIcon } from '../../components/Icons';
import { formatDate } from '../../utils/format';

/** Admin-only. The backend enforces that; this page just renders it. */
export function UsersPage() {
  const load = useCallback((options) => usersApi.list(options), []);
  const { data, status, error, reload } = useResource(load);
  const [dialog, setDialog] = useState(null);
  const [flash, setFlash] = useState(null);

  if (status === 'loading' && !data) return <Skeleton count={4} height={90} />;
  if (status === 'error') {
    return (
      <div style={{ paddingTop: 16 }}>
        <StatePanel
          state="error"
          title={error?.status === 403 ? 'Administrators only' : "We couldn't load the family list"}
          message={error?.message}
          retry={error?.status === 403 ? undefined : reload}
        />
      </div>
    );
  }

  const members = data.results || [];

  const done = (message) => {
    setDialog(null);
    setFlash(message);
    reload();
  };

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      {flash && <Alert tone="success">{flash}</Alert>}

      <div className="row-between">
        <span className="faint">{members.length} accounts</span>
        <Button size="sm" onClick={() => setDialog({ type: 'create' })}>
          <PlusIcon style={{ width: 16, height: 16 }} />
          Add member
        </Button>
      </div>

      <div className="rows">
        {members.map((member) => (
          <Card key={member.id} className="card-tight">
            <div className="row-between" style={{ alignItems: 'flex-start' }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 580 }}>{member.display_name || member.username}</div>
                <div className="faint">
                  {member.username} · {member.email}
                </div>
                <div className="faint">
                  Joined {formatDate(member.date_joined)}
                  {member.last_login ? ` · last seen ${formatDate(member.last_login)}` : ' · never signed in'}
                </div>
              </div>
              <div className="stack-sm" style={{ alignItems: 'flex-end' }}>
                {member.is_admin && <Badge tone="accent">Admin</Badge>}
                <Badge tone={member.is_active ? 'positive' : 'negative'}>
                  {member.is_active ? 'Active' : 'Disabled'}
                </Badge>
              </div>
            </div>

            <div className="row" style={{ gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
              <Link className="btn btn-secondary btn-sm" to={`/investments?owner=${member.id}`}>
                Portfolio
              </Link>
              <Button size="sm" variant="secondary" onClick={() => setDialog({ type: 'edit', member })}>
                Edit
              </Button>
              <Button size="sm" variant="secondary" onClick={() => setDialog({ type: 'password', member })}>
                Reset password
              </Button>
            </div>
          </Card>
        ))}
      </div>

      {dialog?.type === 'create' && (
        <MemberForm onClose={() => setDialog(null)} onDone={() => done('Family member created.')} />
      )}
      {dialog?.type === 'edit' && (
        <MemberForm
          member={dialog.member}
          onClose={() => setDialog(null)}
          onDone={() => done('Account updated.')}
        />
      )}
      {dialog?.type === 'password' && (
        <PasswordResetForm
          member={dialog.member}
          onClose={() => setDialog(null)}
          onDone={() => done('Password reset. Share it with them securely.')}
        />
      )}
    </div>
  );
}

const ROLE_OPTIONS = [
  { value: 'MEMBER', label: 'Family member — sees only their own investments' },
  { value: 'ADMIN', label: 'Admin — sees and manages everyone' },
];

function MemberForm({ member, onClose, onDone }) {
  const editing = Boolean(member);
  const [form, setForm] = useState({
    username: member?.username || '',
    email: member?.email || '',
    display_name: member?.display_name || '',
    first_name: member?.first_name || '',
    last_name: member?.last_name || '',
    role: member?.role || 'MEMBER',
    is_active: member ? String(member.is_active) : 'true',
    password: '',
  });
  const [errors, setErrors] = useState({});

  const action = useSubmit((payload) =>
    editing ? usersApi.update(member.id, payload) : usersApi.create(payload),
  );

  const set = (name) => (event) => {
    setForm({ ...form, [name]: event.target.value });
    setErrors({ ...errors, [name]: undefined });
  };

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = {};
    if (!editing && !form.username.trim()) found.username = 'Pick a username.';
    if (!form.email.trim()) found.email = 'An email address is required.';
    if (!editing && form.password.length < 10) {
      found.password = 'Use at least 10 characters.';
    }
    setErrors(found);
    if (Object.keys(found).length) return;

    const payload = editing
      ? {
          email: form.email.trim(),
          display_name: form.display_name,
          first_name: form.first_name,
          last_name: form.last_name,
          role: form.role,
          is_active: form.is_active === 'true',
        }
      : {
          username: form.username.trim(),
          email: form.email.trim(),
          display_name: form.display_name,
          first_name: form.first_name,
          last_name: form.last_name,
          role: form.role,
          password: form.password,
        };

    try {
      await action.submit(payload);
      onDone();
    } catch {
      /* surfaced below */
    }
  };

  const fieldError = (name) => errors[name] || action.fieldErrors[name];

  return (
    <Modal
      open
      onClose={onClose}
      title={editing ? `Edit ${member.display_name || member.username}` : 'Add a family member'}
      description={editing ? undefined : 'They will sign in with the username and password you set here.'}
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}

        {!editing && (
          <TextInput
            label="Username"
            required
            autoCapitalize="none"
            value={form.username}
            error={fieldError('username')}
            onChange={set('username')}
          />
        )}
        <TextInput
          label="Email"
          type="email"
          required
          autoCapitalize="none"
          value={form.email}
          error={fieldError('email')}
          onChange={set('email')}
        />
        <TextInput label="Display name" value={form.display_name} error={fieldError('display_name')} onChange={set('display_name')} />
        <div className="grid-2">
          <TextInput label="First name" value={form.first_name} onChange={set('first_name')} />
          <TextInput label="Last name" value={form.last_name} onChange={set('last_name')} />
        </div>
        <SelectInput label="Role" value={form.role} error={fieldError('role')} onChange={set('role')} options={ROLE_OPTIONS} />

        {editing && (
          <SelectInput
            label="Account status"
            value={form.is_active}
            error={fieldError('is_active')}
            onChange={set('is_active')}
            options={[
              { value: 'true', label: 'Active — can sign in' },
              { value: 'false', label: 'Disabled — cannot sign in' },
            ]}
          />
        )}

        {!editing && (
          <TextInput
            label="Temporary password"
            type="text"
            required
            value={form.password}
            error={fieldError('password')}
            onChange={set('password')}
            hint="At least 10 characters. Ask them to change it after signing in."
          />
        )}

        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Saving…' : editing ? 'Save changes' : 'Create account'}
        </Button>
      </form>
    </Modal>
  );
}

function PasswordResetForm({ member, onClose, onDone }) {
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const action = useSubmit((value) => usersApi.resetPassword(member.id, value));

  const onSubmit = async (event) => {
    event.preventDefault();
    if (password.length < 10) {
      setError('Use at least 10 characters.');
      return;
    }
    try {
      await action.submit(password);
      onDone();
    } catch {
      /* surfaced below */
    }
  };

  return (
    <Modal open onClose={onClose} title={`Reset password for ${member.display_name || member.username}`}>
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}
        <TextInput
          label="New password"
          type="text"
          required
          value={password}
          error={error || action.fieldErrors.new_password}
          onChange={(event) => {
            setPassword(event.target.value);
            setError(null);
          }}
          hint="Share it over a channel you trust, and ask them to change it."
        />
        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Saving…' : 'Reset password'}
        </Button>
      </form>
    </Modal>
  );
}
