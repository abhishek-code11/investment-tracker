import { useCallback, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { families as familiesApi, users as usersApi } from '../../api/endpoints';
import { useDebounced, useResource, useSubmit } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { Alert, Badge, Button, Card, Skeleton, StatePanel } from '../../components/Ui';
import { Modal } from '../../components/Modal';
import { SelectInput, TextInput } from '../../components/Field';
import { PlusIcon, SearchIcon } from '../../components/Icons';
import { formatDate } from '../../utils/format';
import { FamilyFilter } from './OwnerFilter';

/**
 * Admin-only. A family admin gets their own family, a super admin gets everyone
 * and can filter by family. The backend enforces that scope; this page renders
 * whatever it is handed.
 */
export function UsersPage() {
  const { user, isSuperAdmin, familyName } = useAuth();
  // Arriving from the families page as ?family=<id>.
  const [searchParams] = useSearchParams();
  const [family, setFamily] = useState(searchParams.get('family'));
  const [search, setSearch] = useState('');

  // Debounced so typing does not fire a request per keystroke. The search runs
  // server-side because the list is paginated - filtering the page we happen to
  // be holding would quietly miss anyone further down.
  const debouncedSearch = useDebounced(search);

  const load = useCallback(
    (options) => usersApi.list(options, { family, search: debouncedSearch }),
    [family, debouncedSearch],
  );
  const { data, status, error, reload } = useResource(load);
  const [dialog, setDialog] = useState(null);
  const [flash, setFlash] = useState(null);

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

  const members = data?.results || [];
  const total = data?.count ?? members.length;
  const searching = Boolean(debouncedSearch.trim());
  // Only blank the rows on the first load; later fetches keep the list in place
  // so the search box does not jump around under the cursor.
  const loading = status === 'loading' && !data;

  const done = (message) => {
    setDialog(null);
    setFlash(message);
    reload();
  };

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      {flash && <Alert tone="success">{flash}</Alert>}

      <div className="row-between" style={{ flexWrap: 'wrap', gap: 8 }}>
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <FamilyFilter value={family} onChange={setFamily} />
          <span className="faint">
            {total} {total === 1 ? 'account' : 'accounts'}
            {searching ? ' found' : !isSuperAdmin && familyName ? ` in ${familyName}` : ''}
          </span>
        </div>
        <Button size="sm" onClick={() => setDialog({ type: 'create' })}>
          <PlusIcon style={{ width: 16, height: 16 }} />
          Add member
        </Button>
      </div>

      <div className="prefix-wrap">
        <SearchIcon className="prefix" style={{ width: 17, height: 17 }} />
        <input
          className="control"
          type="search"
          placeholder={isSuperAdmin ? 'Search by name, email or family' : 'Search by name or email'}
          aria-label="Search members"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      </div>

      {loading ? (
        <Skeleton count={3} height={132} />
      ) : !members.length ? (
        <StatePanel
          title={searching ? 'No one matches that' : 'No accounts yet'}
          message={
            searching
              ? `Nothing found for "${search.trim()}". Try part of a name, a username or an email address.`
              : 'Add a family member and they will appear here.'
          }
          action={
            searching ? (
              <Button variant="secondary" size="sm" onClick={() => setSearch('')}>
                Clear search
              </Button>
            ) : undefined
          }
        />
      ) : (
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
                    {member.family_name || 'No family assigned'}
                  </div>
                  <div className="faint">
                    Joined {formatDate(member.date_joined)}
                    {member.last_login ? ` · last seen ${formatDate(member.last_login)}` : ' · never signed in'}
                  </div>
                </div>
                <div className="stack-sm" style={{ alignItems: 'flex-end' }}>
                  {member.is_super_admin && <Badge tone="accent">Super admin</Badge>}
                  {member.is_family_admin && <Badge tone="accent">Family admin</Badge>}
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
                {/* The server refuses both of these too; hiding them just avoids a dead button. */}
                {member.id !== user?.id && (isSuperAdmin || !member.is_super_admin) && (
                  <Button size="sm" variant="danger" onClick={() => setDialog({ type: 'delete', member })}>
                    Delete
                  </Button>
                )}
              </div>
            </Card>
          ))}
        </div>
      )}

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
      {dialog?.type === 'delete' && (
        <DeleteMember
          member={dialog.member}
          onClose={() => setDialog(null)}
          onDone={() => done('Account deleted.')}
        />
      )}
    </div>
  );
}

const MEMBER_ROLE = { value: 'MEMBER', label: 'Family member: sees only their own investments' };
const FAMILY_ADMIN_ROLE = {
  value: 'FAMILY_ADMIN',
  label: 'Family admin: sees and manages their whole family',
};
const SUPER_ADMIN_ROLE = {
  value: 'SUPER_ADMIN',
  label: 'Super admin: sees and manages every family',
};

function MemberForm({ member, onClose, onDone }) {
  const editing = Boolean(member);
  const { isSuperAdmin, familyId, familyName } = useAuth();

  // Only a super admin can mint another one, or move anybody between families.
  const roleOptions = isSuperAdmin
    ? [MEMBER_ROLE, FAMILY_ADMIN_ROLE, SUPER_ADMIN_ROLE]
    : [MEMBER_ROLE, FAMILY_ADMIN_ROLE];

  const loadFamilies = useCallback((options) => familiesApi.list(options), []);
  const { data: familyData } = useResource(loadFamilies, { skip: !isSuperAdmin });
  const familyOptions = [
    { value: '', label: 'No family' },
    ...(familyData?.results || []).map((row) => ({ value: String(row.id), label: row.name })),
  ];
  const [form, setForm] = useState({
    username: member?.username || '',
    email: member?.email || '',
    display_name: member?.display_name || '',
    first_name: member?.first_name || '',
    last_name: member?.last_name || '',
    role: member?.role || 'MEMBER',
    family: member?.family ? String(member.family) : isSuperAdmin ? '' : String(familyId || ''),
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

    // A family admin never sends a family: the server fills in their own, which
    // is the only one they are allowed to write to anyway.
    const familyField = isSuperAdmin ? { family: form.family ? Number(form.family) : null } : {};

    const payload = editing
      ? {
          email: form.email.trim(),
          display_name: form.display_name,
          first_name: form.first_name,
          last_name: form.last_name,
          role: form.role,
          is_active: form.is_active === 'true',
          ...familyField,
        }
      : {
          username: form.username.trim(),
          email: form.email.trim(),
          display_name: form.display_name,
          first_name: form.first_name,
          last_name: form.last_name,
          role: form.role,
          password: form.password,
          ...familyField,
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
        <SelectInput
          label="Role"
          value={form.role}
          error={fieldError('role')}
          onChange={set('role')}
          options={roleOptions}
        />

        {isSuperAdmin ? (
          <SelectInput
            label="Family"
            value={form.family}
            error={fieldError('family')}
            onChange={set('family')}
            options={familyOptions}
            hint="A family admin needs a family to administer."
          />
        ) : (
          <p className="field-hint">
            This account joins {familyName || 'your family'}.
          </p>
        )}

        {editing && (
          <SelectInput
            label="Account status"
            value={form.is_active}
            error={fieldError('is_active')}
            onChange={set('is_active')}
            options={[
              { value: 'true', label: 'Active: can sign in' },
              { value: 'false', label: 'Disabled: cannot sign in' },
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

function DeleteMember({ member, onClose, onDone }) {
  const action = useSubmit(() => usersApi.remove(member.id));
  const name = member.display_name || member.username;

  const onConfirm = async () => {
    try {
      await action.submit();
      onDone();
    } catch {
      /* surfaced below */
    }
  };

  return (
    <Modal open onClose={onClose} title={`Delete ${name}?`}>
      <div className="stack">
        {action.error && <Alert>{action.error}</Alert>}
        <p className="muted">
          This removes the account for good. An account that still owns investments is kept: clear
          its holdings from Delete data first, or disable it instead if you might want it back.
        </p>
        <div className="row" style={{ gap: 8 }}>
          <Button variant="secondary" onClick={onClose} className="btn-block">
            Keep it
          </Button>
          <Button variant="danger" onClick={onConfirm} loading={action.pending} className="btn-block">
            {action.pending ? 'Deleting…' : 'Delete'}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
