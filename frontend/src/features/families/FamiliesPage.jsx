import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { families as familiesApi } from '../../api/endpoints';
import { useResource, useSubmit } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { Alert, Badge, Button, Card, Skeleton, StatePanel } from '../../components/Ui';
import { Modal } from '../../components/Modal';
import { SelectInput, TextArea, TextInput } from '../../components/Field';
import { PlusIcon, UsersIcon } from '../../components/Icons';
import { formatDate } from '../../utils/format';

/**
 * Households. Super admins manage them all; a family admin lands here to see
 * their own. The server decides which - this page renders whatever comes back.
 */
export function FamiliesPage() {
  const { isSuperAdmin } = useAuth();
  const load = useCallback((options) => familiesApi.list(options), []);
  const { data, status, error, reload } = useResource(load);
  const [dialog, setDialog] = useState(null);
  const [flash, setFlash] = useState(null);

  if (status === 'loading' && !data) return <Skeleton count={3} height={104} />;
  if (status === 'error') {
    return (
      <div style={{ paddingTop: 16 }}>
        <StatePanel
          state="error"
          title={error?.status === 403 ? 'Administrators only' : "We couldn't load the families"}
          message={error?.message}
          retry={error?.status === 403 ? undefined : reload}
        />
      </div>
    );
  }

  const rows = data.results || [];

  const done = (message) => {
    setDialog(null);
    setFlash(message);
    reload();
  };

  if (!rows.length) {
    return (
      <div style={{ paddingTop: 16 }}>
        <StatePanel
          title="No families yet"
          message="A family groups the people whose portfolios belong together. Create one, then assign members to it."
          action={
            isSuperAdmin ? (
              <Button onClick={() => setDialog({ type: 'create' })}>
                <PlusIcon style={{ width: 16, height: 16 }} />
                Create a family
              </Button>
            ) : undefined
          }
        />
        {dialog?.type === 'create' && (
          <FamilyForm onClose={() => setDialog(null)} onDone={() => done('Family created.')} />
        )}
      </div>
    );
  }

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      {flash && <Alert tone="success">{flash}</Alert>}

      <div className="row-between">
        <span className="faint">
          {rows.length} {rows.length === 1 ? 'family' : 'families'}
        </span>
        {isSuperAdmin && (
          <Button size="sm" onClick={() => setDialog({ type: 'create' })}>
            <PlusIcon style={{ width: 16, height: 16 }} />
            Add family
          </Button>
        )}
      </div>

      <div className="rows">
        {rows.map((family) => (
          <Card key={family.id} className="card-tight">
            <div className="row-between" style={{ alignItems: 'flex-start' }}>
              <div style={{ minWidth: 0 }}>
                <div style={{ fontWeight: 580 }}>{family.name}</div>
                <div className="faint">
                  {family.member_count} {family.member_count === 1 ? 'member' : 'members'} · created{' '}
                  {formatDate(family.created_at)}
                </div>
                {family.notes && (
                  <div className="faint" style={{ marginTop: 4, whiteSpace: 'pre-wrap' }}>
                    {family.notes}
                  </div>
                )}
              </div>
              <Badge tone={family.is_active ? 'positive' : 'negative'}>
                {family.is_active ? 'Active' : 'Inactive'}
              </Badge>
            </div>

            <div className="row" style={{ gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
              <Link className="btn btn-secondary btn-sm" to={`/users?family=${family.id}`}>
                <UsersIcon style={{ width: 15, height: 15 }} />
                Members
              </Link>
              <Link className="btn btn-secondary btn-sm" to={`/investments?family=${family.id}`}>
                Portfolio
              </Link>
              {isSuperAdmin && (
                <>
                  <Button size="sm" variant="secondary" onClick={() => setDialog({ type: 'edit', family })}>
                    Edit
                  </Button>
                  {family.member_count === 0 && (
                    <Button size="sm" variant="danger" onClick={() => setDialog({ type: 'delete', family })}>
                      Delete
                    </Button>
                  )}
                </>
              )}
            </div>
          </Card>
        ))}
      </div>

      {dialog?.type === 'create' && (
        <FamilyForm onClose={() => setDialog(null)} onDone={() => done('Family created.')} />
      )}
      {dialog?.type === 'edit' && (
        <FamilyForm
          family={dialog.family}
          onClose={() => setDialog(null)}
          onDone={() => done('Family updated.')}
        />
      )}
      {dialog?.type === 'delete' && (
        <DeleteFamily
          family={dialog.family}
          onClose={() => setDialog(null)}
          onDone={() => done('Family deleted.')}
        />
      )}
    </div>
  );
}

function FamilyForm({ family, onClose, onDone }) {
  const editing = Boolean(family);
  const [form, setForm] = useState({
    name: family?.name || '',
    notes: family?.notes || '',
    is_active: family ? String(family.is_active) : 'true',
  });
  const [errors, setErrors] = useState({});

  const action = useSubmit((payload) =>
    editing ? familiesApi.update(family.id, payload) : familiesApi.create(payload),
  );

  const set = (name) => (event) => {
    setForm({ ...form, [name]: event.target.value });
    setErrors({ ...errors, [name]: undefined });
  };

  const onSubmit = async (event) => {
    event.preventDefault();
    if (!form.name.trim()) {
      setErrors({ name: 'Give the family a name.' });
      return;
    }
    try {
      await action.submit({
        name: form.name.trim(),
        notes: form.notes,
        is_active: form.is_active === 'true',
      });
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
      title={editing ? `Edit ${family.name}` : 'Add a family'}
      description={editing ? undefined : 'Members you assign to it will share a family admin.'}
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}

        <TextInput
          label="Family name"
          required
          value={form.name}
          error={fieldError('name')}
          onChange={set('name')}
          placeholder="e.g. Sharma family"
        />
        <TextArea
          label="Notes"
          value={form.notes}
          error={fieldError('notes')}
          onChange={set('notes')}
          hint="Optional — anything worth remembering about this household."
        />
        {editing && (
          <SelectInput
            label="Status"
            value={form.is_active}
            error={fieldError('is_active')}
            onChange={set('is_active')}
            options={[
              { value: 'true', label: 'Active' },
              { value: 'false', label: 'Inactive — kept for its history' },
            ]}
          />
        )}

        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Saving…' : editing ? 'Save changes' : 'Create family'}
        </Button>
      </form>
    </Modal>
  );
}

function DeleteFamily({ family, onClose, onDone }) {
  const action = useSubmit(() => familiesApi.remove(family.id));

  const onConfirm = async () => {
    try {
      await action.submit();
      onDone();
    } catch {
      /* surfaced below */
    }
  };

  return (
    <Modal open onClose={onClose} title={`Delete ${family.name}?`}>
      <div className="stack">
        {action.error && <Alert>{action.error}</Alert>}
        <p className="muted">
          This family has no members, so nothing is lost. If you might want it back, set it to
          inactive instead.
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
