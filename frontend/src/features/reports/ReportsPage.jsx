import { useCallback, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { reports as reportsApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { FamilyFilter, OwnerFilter } from '../users/OwnerFilter';
import { ChurnReport } from './ChurnReport';
import { PerformanceReport } from './PerformanceReport';
import { MaturityReport } from './MaturityReport';
import { BarList, CATEGORY_COLORS, Donut, SERIES_COLORS } from '../../components/Charts';
import { Badge, Card, Delta, Skeleton, StatePanel } from '../../components/Ui';
import {
  CATEGORY_LABELS,
  currency,
  currencyCompact,
  formatDate,
  formatMonth,
  percent,
  toneOf,
} from '../../utils/format';

export function ReportsPage() {
  const { isAdmin } = useAuth();
  const [params, setParams] = useSearchParams();
  const tab = params.get('tab') || 'categories';
  const [owner, setOwner] = useState(null);
  const [family, setFamily] = useState(null);

  const changeFamily = (next) => {
    setFamily(next);
    setOwner(null);
  };

  const tabs = [
    { key: 'categories', label: 'Categories' },
    { key: 'performance', label: 'Performance' },
    { key: 'churn', label: 'Churn' },
    { key: 'maturities', label: 'FD maturities' },
    ...(isAdmin ? [{ key: 'users', label: 'Family' }] : []),
    { key: 'history', label: 'History' },
  ];

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <div className="chips" role="tablist" aria-label="Report">
        {tabs.map((item) => (
          <button
            key={item.key}
            type="button"
            role="tab"
            className="chip"
            aria-pressed={tab === item.key}
            aria-selected={tab === item.key}
            onClick={() => setParams({ tab: item.key })}
          >
            {item.label}
          </button>
        ))}
      </div>

      {isAdmin && (
        <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
          <FamilyFilter value={family} onChange={changeFamily} />
          {tab !== 'users' && <OwnerFilter value={owner} onChange={setOwner} family={family} />}
        </div>
      )}

      {tab === 'categories' && <CategoryReport owner={owner} family={family} />}
      {tab === 'performance' && <PerformanceReport owner={owner} family={family} />}
      {tab === 'churn' && <ChurnReport owner={owner} family={family} />}
      {tab === 'maturities' && <MaturityReport owner={owner} family={family} />}
      {tab === 'users' && isAdmin && <UserReport family={family} />}
      {tab === 'history' && <HistoryReport owner={owner} family={family} />}
    </div>
  );
}

function CategoryReport({ owner, family }) {
  const load = useCallback(
    (options) => reportsApi.categories({ owner, family }, options),
    [owner, family],
  );
  const { data, status, error, reload } = useResource(load);

  if (status === 'loading' && !data) return <Skeleton count={3} height={130} />;
  if (status === 'error') {
    return <StatePanel state="error" title="We couldn't load this report" message={error?.message} retry={reload} />;
  }

  const { totals, categories } = data;
  const held = categories.filter((row) => row.count > 0);

  if (!held.length) {
    return <StatePanel title="Nothing to report yet" message="Add an investment and this fills in automatically." />;
  }

  return (
    <>
      <section className="hero">
        <div className="hero-label">Portfolio value</div>
        <div className="hero-value num">{currency(totals.current_value)}</div>
        <div className="hero-delta">
          <Delta amount={totals.total_gain} pct={totals.return_pct} />
        </div>
        <p className="faint" style={{ marginTop: 8 }}>
          {currency(totals.total_invested)} invested · {totals.active_count} active ·{' '}
          {totals.closed_count} closed
        </p>
      </section>

      <Card>
        <div className="card-head">
          <h2>Allocation</h2>
        </div>
        <Donut
          total={totals.current_value}
          centerLabel="Value"
          slices={held.map((row) => ({
            key: row.category,
            label: row.label,
            value: row.current_value,
            color: CATEGORY_COLORS[row.category],
          }))}
        />
      </Card>

      <Card>
        <div className="card-head">
          <h2>Gain and loss</h2>
        </div>
        <BarList items={held.map((row) => ({ key: row.category, label: row.label, value: row.total_gain }))} />
      </Card>

      {held.map((row) => (
        <Card key={row.category}>
          <div className="card-head">
            <h2>
              <span
                className="legend-dot"
                style={{ background: CATEGORY_COLORS[row.category], display: 'inline-block', marginRight: 7 }}
                aria-hidden="true"
              />
              {row.label}
            </h2>
            <Badge tone={toneOf(row.total_gain)}>{percent(row.return_pct)}</Badge>
          </div>

          <div className="grid-2" style={{ gap: 12 }}>
            <div>
              <div className="stat-label">Invested</div>
              <div className="stat-value num">{currency(row.total_invested)}</div>
            </div>
            <div>
              <div className="stat-label">Current value</div>
              <div className="stat-value num">{currency(row.current_value)}</div>
            </div>
            <div>
              <div className="stat-label">Gain / loss</div>
              <div className={`stat-value num tone-${toneOf(row.total_gain)}`}>
                {currency(row.total_gain)}
              </div>
            </div>
            <div>
              <div className="stat-label">Investments</div>
              <div className="stat-value num">
                {row.count}
                <span className="faint"> ({row.active_count} active)</span>
              </div>
            </div>
          </div>

          {(row.best || row.worst) && (
            <dl style={{ marginTop: 12, borderTop: '1px solid var(--border)', paddingTop: 4 }}>
              {row.best && (
                <div className="kv">
                  <dt>Best performer</dt>
                  <dd>
                    <Link to={`/investments/${row.best.id}`}>{row.best.name}</Link>{' '}
                    <span className={`num tone-${toneOf(row.best.return_pct)}`}>
                      {percent(row.best.return_pct)}
                    </span>
                  </dd>
                </div>
              )}
              {row.worst && (
                <div className="kv">
                  <dt>Weakest</dt>
                  <dd>
                    <Link to={`/investments/${row.worst.id}`}>{row.worst.name}</Link>{' '}
                    <span className={`num tone-${toneOf(row.worst.return_pct)}`}>
                      {percent(row.worst.return_pct)}
                    </span>
                  </dd>
                </div>
              )}
            </dl>
          )}
        </Card>
      ))}
    </>
  );
}

// Members are the default, so only the admin roles are worth calling out here.
const ROLE_SUFFIX = { SUPER_ADMIN: 'Super admin', FAMILY_ADMIN: 'Family admin' };

function UserReport({ family }) {
  const load = useCallback((options) => reportsApi.users(options, { family }), [family]);
  const { data, status, error, reload } = useResource(load);

  if (status === 'loading' && !data) return <Skeleton count={3} height={110} />;
  if (status === 'error') {
    return <StatePanel state="error" title="We couldn't load this report" message={error?.message} retry={reload} />;
  }

  const { totals, users } = data;

  return (
    <>
      <section className="hero">
        <div className="hero-label">Family portfolio</div>
        <div className="hero-value num">{currency(totals.current_value)}</div>
        <div className="hero-delta">
          <Delta amount={totals.total_gain} pct={totals.return_pct} />
        </div>
        <p className="faint" style={{ marginTop: 8 }}>
          {currency(totals.total_invested)} invested across {totals.investment_count} investments
        </p>
      </section>

      <Card>
        <div className="card-head">
          <h2>Share of portfolio</h2>
        </div>
        <Donut
          total={totals.current_value}
          centerLabel="Value"
          slices={users
            .filter((row) => Number(row.current_value) > 0)
            .map((row, index) => ({
              key: row.user_id,
              label: row.display_name,
              value: row.current_value,
              color: SERIES_COLORS[index % SERIES_COLORS.length],
            }))}
        />
      </Card>

      <div className="rows">
        {users.map((row) => (
          <Card key={row.user_id} className="card-tight">
            <div className="row-between">
              <div>
                <div style={{ fontWeight: 580 }}>
                  {row.display_name}
                  {ROLE_SUFFIX[row.role] && (
                    <span className="faint"> · {ROLE_SUFFIX[row.role]}</span>
                  )}
                  {!row.is_active && (
                    <>
                      {' '}
                      <Badge>Disabled</Badge>
                    </>
                  )}
                </div>
                <div className="faint">
                  {row.investment_count} investments · {currency(row.total_invested)} invested
                </div>
              </div>
              <div style={{ textAlign: 'right' }}>
                <div className="num" style={{ fontWeight: 600 }}>
                  {currency(row.current_value)}
                </div>
                <div className={`num tone-${toneOf(row.total_gain)}`} style={{ fontSize: 13 }}>
                  {percent(row.return_pct)}
                </div>
              </div>
            </div>
            <div style={{ marginTop: 10 }}>
              <Link to={`/investments?owner=${row.user_id}`} className="faint">
                View investments →
              </Link>
            </div>
          </Card>
        ))}
      </div>
    </>
  );
}

function HistoryReport({ owner, family }) {
  const load = useCallback(
    (options) => reportsApi.history({ owner, family }, options),
    [owner, family],
  );
  const { data, status, error, reload } = useResource(load);

  if (status === 'loading' && !data) return <Skeleton count={3} height={120} />;
  if (status === 'error') {
    return <StatePanel state="error" title="We couldn't load this report" message={error?.message} retry={reload} />;
  }

  const { monthly, events, closed } = data;

  if (!events.length) {
    return <StatePanel title="No activity yet" message="Purchases and sales show up here as you record them." />;
  }

  return (
    <>
      <Card>
        <div className="card-head">
          <h2>Money in and out by month</h2>
        </div>
        <BarList
          items={monthly.map((row) => ({
            key: row.month,
            label: `${formatMonth(row.month)} · ${row.buys} in / ${row.sells} out`,
            value: row.invested,
            color: 'var(--accent)',
          }))}
        />
      </Card>

      {closed.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Closed investments</h2>
            <span className="faint">{closed.length}</span>
          </div>
          <div className="rows">
            {closed.map((row) => (
              <Link
                key={row.id}
                to={`/investments/${row.id}`}
                className="row-card"
                style={{ display: 'block' }}
              >
                <div className="row-card-top">
                  <div style={{ minWidth: 0 }}>
                    <div className="row-card-name legend-name">{row.name}</div>
                    <div className="row-card-meta">
                      {CATEGORY_LABELS[row.category]} · {formatDate(row.opened_on)} →{' '}
                      {formatDate(row.closed_on)} · {row.holding_period.label}
                    </div>
                  </div>
                  <Badge>{row.status}</Badge>
                </div>
                <div className="row-card-bottom">
                  <span className="muted num">
                    {currency(row.total_invested)} → {currency(row.total_proceeds)}
                  </span>
                  <Delta amount={row.realized_gain} pct={row.return_pct} />
                </div>
              </Link>
            ))}
          </div>
        </Card>
      )}

      <Card>
        <div className="card-head">
          <h2>All transactions</h2>
        </div>
        <div>
          {events.map((event, index) => (
            <div className="timeline-item" key={`${event.investment_id}-${event.date}-${index}`}>
              <span
                className="timeline-marker"
                style={{
                  background: event.kind === 'BUY' ? 'var(--accent-soft)' : 'var(--positive-soft)',
                  color: event.kind === 'BUY' ? 'var(--accent-text)' : 'var(--positive)',
                }}
                aria-hidden="true"
              >
                {event.kind === 'BUY' ? 'IN' : 'OUT'}
              </span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="row-between">
                  <Link
                    to={`/investments/${event.investment_id}`}
                    className="legend-name"
                    style={{ fontWeight: 555, color: 'inherit' }}
                  >
                    {event.investment_name}
                  </Link>
                  <span className="num" style={{ fontWeight: 555 }}>{currencyCompact(event.amount)}</span>
                </div>
                <div className="faint">
                  {event.kind === 'BUY' ? 'Purchased' : 'Sold'} · {formatDate(event.date)} ·{' '}
                  {event.owner_name}
                  {event.realized_gain !== null && (
                    <span className={`tone-${toneOf(event.realized_gain)}`}>
                      {' '}· realised {currency(event.realized_gain)}
                    </span>
                  )}
                </div>
              </div>
            </div>
          ))}
        </div>
      </Card>
    </>
  );
}
