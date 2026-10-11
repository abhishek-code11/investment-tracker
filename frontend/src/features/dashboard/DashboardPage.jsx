import { useCallback, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { dashboard as dashboardApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { FamilyFilter, OwnerFilter } from '../users/OwnerFilter';
import { BarList, CATEGORY_COLORS, Donut, TrendChart } from '../../components/Charts';
import { Button, Card, Delta, Skeleton, StatePanel, Stat } from '../../components/Ui';
import { PlusIcon } from '../../components/Icons';
import { IpoGmpCard } from './IpoGmpCard';
import { CATEGORY_LABELS, currency, currencyCompact, formatDate, percent, toneOf } from '../../utils/format';

// How far back the value chart looks. "All" is ten years, which the server
// clamps to anyway; months with no holdings in them are dropped, not plotted.
const TIMELINE_RANGES = [
  { key: 6, label: '6M' },
  { key: 12, label: '1Y' },
  { key: 36, label: '3Y' },
  { key: 120, label: 'All' },
];

const TREND_VIEWS = [
  { key: 'value', label: 'Value vs invested' },
  { key: 'gain', label: 'Gain' },
];

/** One row of chips, pressed state and all. */
function ChipGroup({ label, options, value, onChange }) {
  return (
    <div className="chips" role="group" aria-label={label}>
      {options.map((option) => (
        <button
          key={option.key}
          type="button"
          className="chip"
          aria-pressed={value === option.key}
          onClick={() => onChange(option.key)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

export function DashboardPage() {
  const { isAdmin } = useAuth();
  const navigate = useNavigate();
  const [owner, setOwner] = useState(null);
  const [family, setFamily] = useState(null);
  const [months, setMonths] = useState(12);
  const [trendMode, setTrendMode] = useState('value');

  const changeFamily = (next) => {
    setFamily(next);
    setOwner(null);
  };

  const load = useCallback(
    (options) => dashboardApi.load({ owner, family, months }, options),
    [owner, family, months],
  );
  const { data, status, error, reload } = useResource(load);

  if (status === 'loading' && !data) {
    return (
      <div className="stack" style={{ paddingTop: 16 }}>
        <div className="skeleton" style={{ height: 116 }} />
        <div className="skeleton" style={{ height: 92 }} />
        <Skeleton count={2} height={150} />
      </div>
    );
  }

  if (status === 'error') {
    return (
      <div style={{ paddingTop: 16 }}>
        <StatePanel
          state="error"
          title="We couldn't load your portfolio"
          message={error?.message}
          retry={reload}
        />
      </div>
    );
  }

  const { totals, categories, timeline, recent, scope } = data;
  const held = categories.filter((row) => row.count > 0);
  const isEmpty = totals.investment_count === 0;

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      {isAdmin && (
        <div className="row-between" style={{ flexWrap: 'wrap', gap: 8 }}>
          <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
            <FamilyFilter value={family} onChange={changeFamily} />
            <OwnerFilter value={owner} onChange={setOwner} family={family} />
          </div>
          <span className="faint">{scope.user_name}</span>
        </div>
      )}

      {isEmpty ? (
        <StatePanel
          title="No investments yet"
          message={
            owner
              ? 'This family member has not recorded any investments.'
              : 'Add your first investment to start tracking how it performs.'
          }
          action={
            !owner && (
              <Button onClick={() => navigate('/investments/new')}>
                <PlusIcon style={{ width: 17, height: 17 }} />
                Add investment
              </Button>
            )
          }
        />
      ) : (
        <>
          <section className="hero">
            <div className="hero-label">Current value</div>
            <div className="hero-value num">{currency(totals.current_value)}</div>
            <div className="hero-delta">
              <Delta amount={totals.total_gain} pct={totals.return_pct} />
            </div>
            <p className="faint" style={{ marginTop: 8 }}>
              {currency(totals.total_invested)} invested across {totals.investment_count}{' '}
              {totals.investment_count === 1 ? 'investment' : 'investments'}
            </p>
          </section>

          <div className="stat-grid stat-grid-4">
            <Stat label="Invested" value={currencyCompact(totals.invested)} />
            <Stat
              label="Unrealised"
              value={currencyCompact(totals.unrealized_gain)}
              tone={toneOf(totals.unrealized_gain)}
              hint={percent(totals.unrealized_return_pct)}
            />
            <Stat
              label="Realised"
              value={currencyCompact(totals.realized_gain)}
              tone={toneOf(totals.realized_gain)}
              hint="Booked on exit"
            />
            <Stat
              label="Holdings"
              value={`${totals.active_count} active`}
              hint={`${totals.closed_count} closed`}
            />
          </div>

          <Card>
            <div className="card-head">
              <h2>Allocation</h2>
              <Link to="/reports" className="faint">
                Full report
              </Link>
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

          <IpoGmpCard />

          {held.length > 0 && (
            <Card>
              <div className="card-head">
                <h2>Gain and loss by category</h2>
              </div>
              <BarList
                items={held.map((row) => ({
                  key: row.category,
                  label: row.label,
                  value: row.total_gain,
                }))}
              />
            </Card>
          )}

          <Card>
            <div className="card-head">
              <h2>Value over time</h2>
            </div>
            <div
              className="row-between"
              style={{ gap: 8, flexWrap: 'wrap', marginBottom: 12 }}
            >
              <ChipGroup label="Range" options={TIMELINE_RANGES} value={months} onChange={setMonths} />
              <ChipGroup label="Series" options={TREND_VIEWS} value={trendMode} onChange={setTrendMode} />
            </div>
            <TrendChart points={timeline} mode={trendMode} />
          </Card>

          {recent.length > 0 && (
            <Card>
              <div className="card-head">
                <h2>Recent activity</h2>
                <Link to="/reports?tab=history" className="faint">
                  History
                </Link>
              </div>
              <div>
                {recent.map((event, index) => (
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
                        <Link to={`/investments/${event.investment_id}`} className="legend-name" style={{ fontWeight: 560, color: 'inherit' }}>
                          {event.investment_name}
                        </Link>
                        <span className="num" style={{ fontWeight: 560 }}>
                          {currency(event.amount)}
                        </span>
                      </div>
                      <div className="faint">
                        {event.kind === 'BUY' ? 'Purchased' : 'Sold'} · {formatDate(event.date)}
                        {CATEGORY_LABELS[event.category] ? ` · ${CATEGORY_LABELS[event.category]}` : ''}
                        {isAdmin && !owner ? ` · ${event.owner_name}` : ''}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
