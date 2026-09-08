import { percent, signedCurrency, toneOf } from '../utils/format';
import { AlertIcon, EmptyIcon } from './Icons';

export function Card({ children, className = '', ...rest }) {
  return (
    <section className={`card ${className}`} {...rest}>
      {children}
    </section>
  );
}

export function Button({ variant = 'primary', size, loading, children, className = '', ...rest }) {
  const variants = {
    primary: '',
    secondary: 'btn-secondary',
    ghost: 'btn-ghost',
    danger: 'btn-danger',
  };
  return (
    <button
      type="button"
      className={`btn ${variants[variant]} ${size === 'sm' ? 'btn-sm' : ''} ${className}`}
      disabled={loading || rest.disabled}
      {...rest}
    >
      {loading && <span className="spinner" aria-hidden="true" />}
      {children}
    </button>
  );
}

export function Badge({ tone = 'neutral', children }) {
  const tones = {
    neutral: '',
    positive: 'badge-positive',
    negative: 'badge-negative',
    warning: 'badge-warning',
    accent: 'badge-accent',
  };
  return <span className={`badge ${tones[tone]}`}>{children}</span>;
}

export function Alert({ tone = 'error', children }) {
  return (
    <div className={`alert alert-${tone}`} role={tone === 'error' ? 'alert' : 'status'}>
      {tone === 'error' && <AlertIcon style={{ width: 17, height: 17, flex: '0 0 auto', marginTop: 1 }} />}
      <span>{children}</span>
    </div>
  );
}

/**
 * A gain or loss. The sign and an explicit up/down word carry the meaning, so
 * the colour is reinforcement rather than the only cue.
 */
export function Delta({ amount, pct, className = '' }) {
  const tone = toneOf(amount);
  const label = tone === 'positive' ? 'Gain' : tone === 'negative' ? 'Loss' : 'No change';
  return (
    <span className={`num tone-${tone} ${className}`}>
      <span className="visually-hidden">{label} of </span>
      {signedCurrency(amount)}
      {pct !== undefined && pct !== null && <> ({percent(pct)})</>}
    </span>
  );
}

export function Stat({ label, value, hint, tone }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className={`stat-value num ${tone ? `tone-${tone}` : ''}`}>{value}</div>
      {hint && <div className="faint">{hint}</div>}
    </div>
  );
}

/** Loading / empty / error, so no screen can end up blank. */
export function StatePanel({ state, title, message, action, retry }) {
  if (state === 'loading') {
    return (
      <div className="state" role="status">
        <span className="spinner" />
        <h3>{title || 'Loading…'}</h3>
        {message && <p>{message}</p>}
      </div>
    );
  }
  if (state === 'error') {
    return (
      <div className="state" role="alert">
        <AlertIcon style={{ width: 26, height: 26, color: 'var(--negative)' }} />
        <h3>{title || 'Something went wrong'}</h3>
        <p>{message || 'We could not load this. Please try again.'}</p>
        {retry && (
          <Button variant="secondary" size="sm" onClick={retry}>
            Try again
          </Button>
        )}
      </div>
    );
  }
  return (
    <div className="state">
      <EmptyIcon style={{ width: 26, height: 26, color: 'var(--text-faint)' }} />
      <h3>{title || 'Nothing here yet'}</h3>
      {message && <p>{message}</p>}
      {action}
    </div>
  );
}

export function Skeleton({ height = 74, count = 3 }) {
  return (
    <div className="rows" aria-hidden="true">
      {Array.from({ length: count }, (_, index) => (
        <div key={index} className="skeleton" style={{ height }} />
      ))}
    </div>
  );
}
