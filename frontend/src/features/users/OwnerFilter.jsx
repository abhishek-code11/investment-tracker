import { useCallback } from 'react';
import { families as familiesApi, users as usersApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';

/**
 * Admin-only "whose portfolio am I looking at" switch.
 *
 * It only ever sets a query parameter; the backend decides what that parameter
 * is allowed to reveal. `family` narrows the roster for a super admin - a
 * family admin's list is already pinned to their own family server-side.
 */
export function OwnerFilter({ value, onChange, allLabel, family, label }) {
  const { isAdmin, isSuperAdmin, familyName } = useAuth();
  const load = useCallback(
    (options) => usersApi.list(options, family ? { family } : undefined),
    [family],
  );
  const { data, status } = useResource(load, { skip: !isAdmin });

  if (!isAdmin) return null;

  const options = data?.results || [];
  // A super admin looking across families is not looking at "the family".
  const everyone = allLabel || (isSuperAdmin && !family ? 'Everyone' : `Whole ${familyName || 'family'}`);

  return (
    <label className="field" style={{ minWidth: 190 }}>
      <span className={label ? undefined : 'visually-hidden'}>{label || 'View portfolio for'}</span>
      <select
        className="control"
        value={value || ''}
        onChange={(event) => onChange(event.target.value || null)}
        disabled={status === 'loading'}
      >
        <option value="">{everyone}</option>
        {options.map((user) => (
          <option key={user.id} value={user.id}>
            {user.display_name || user.username}
            {user.is_active ? '' : ' (disabled)'}
          </option>
        ))}
      </select>
    </label>
  );
}

/**
 * Which family am I looking at. Super admins only - a family admin has exactly
 * one and the server pins them to it, so a control would be a no-op.
 */
export function FamilyFilter({ value, onChange, label }) {
  const { isSuperAdmin } = useAuth();
  const load = useCallback((options) => familiesApi.list(options), []);
  const { data, status } = useResource(load, { skip: !isSuperAdmin });

  if (!isSuperAdmin) return null;

  const options = data?.results || [];

  return (
    <label className="field" style={{ minWidth: 170 }}>
      <span className={label ? undefined : 'visually-hidden'}>{label || 'View family'}</span>
      <select
        className="control"
        value={value || ''}
        onChange={(event) => onChange(event.target.value || null)}
        disabled={status === 'loading'}
      >
        <option value="">All families</option>
        {options.map((family) => (
          <option key={family.id} value={family.id}>
            {family.name}
            {family.is_active ? '' : ' (inactive)'}
          </option>
        ))}
      </select>
    </label>
  );
}
