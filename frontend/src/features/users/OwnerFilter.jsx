import { useCallback } from 'react';
import { users as usersApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';

/**
 * Admin-only "whose portfolio am I looking at" switch.
 *
 * It only ever sets a query parameter; the backend decides what that parameter
 * is allowed to reveal.
 */
export function OwnerFilter({ value, onChange, allLabel = 'Whole family', label }) {
  const { isAdmin } = useAuth();
  const load = useCallback((options) => usersApi.list(options), []);
  const { data, status } = useResource(load, { skip: !isAdmin });

  if (!isAdmin) return null;

  const options = data?.results || [];

  return (
    <label className="field" style={{ minWidth: 190 }}>
      <span className={label ? undefined : 'visually-hidden'}>{label || 'View portfolio for'}</span>
      <select
        className="control"
        value={value || ''}
        onChange={(event) => onChange(event.target.value || null)}
        disabled={status === 'loading'}
      >
        <option value="">{allLabel}</option>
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
