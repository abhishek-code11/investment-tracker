import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { reports as reportsApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { Badge, Card, Skeleton, StatePanel } from '../../components/Ui';
import { currency, formatDate, formatMonth } from '../../utils/format';

const WINDOWS = [
  { months: 1, label: 'This month' },
  { months: 3, label: 'Next 3 months' },
  { months: 6, label: 'Next 6 months' },
  { months: 12, label: 'Next 12 months' },
  { months: null, label: 'All' },
];

const daysText = (days) => (days === 0 ? 'Matures today' : `In ${days} ${days === 1 ? 'day' : 'days'}`);

function DepositRow({ row, overdue = false }) {
  return (
    <Link to={`/investments/${row.id}`} className="row-card" style={{ display: 'block' }}>
      <div className="row-card-top">
        <div style={{ minWidth: 0 }}>
          <div className="row-card-name legend-name">{row.name}</div>
          <div className="row-card-meta">
            {row.institution} · {row.interest_rate}% · {row.payout_frequency} · {row.owner_name}
          </div>
        </div>
        <Badge tone={overdue ? 'warning' : row.days_to_maturity <= 30 ? 'accent' : 'neutral'}>
          {overdue ? `Matured ${formatDate(row.maturity_date)}` : formatDate(row.maturity_date)}
        </Badge>
      </div>
      <div className="row-card-bottom">
        <span className="muted num">
          {currency(row.principal)} principal
          {!overdue && ` · ${daysText(row.days_to_maturity)}`}
        </span>
        <span className="num" style={{ fontWeight: 600 }}>{currency(row.amount_due)}</span>
      </div>
    </Link>
  );
}

export function MaturityReport({ owner, family }) {
  const [months, setMonths] = useState(3);
  const load = useCallback(
    (options) => reportsApi.maturities({ owner, family, months }, options),
    [owner, family, months],
  );
  const { data, status, error, reload } = useResource(load);

  const picker = (
    <div className="chips" role="group" aria-label="Maturing within">
      {WINDOWS.map((item) => (
        <button
          key={item.label}
          type="button"
          className="chip"
          aria-pressed={months === item.months}
          onClick={() => setMonths(item.months)}
        >
          {item.label}
        </button>
      ))}
    </div>
  );

  if (status === 'loading' && !data) return <>{picker}<Skeleton count={3} height={110} /></>;
  if (status === 'error') {
    return <StatePanel state="error" title="We couldn't load this report" message={error?.message} retry={reload} />;
  }

  const label = WINDOWS.find((item) => item.months === months).label.toLowerCase();
  const when = months === 1 ? label : months ? `in the ${label}` : 'in future';

  return (
    <>
      {picker}

      {data.overdue.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Matured, not yet closed</h2>
            <span className="num">{currency(data.overdue_amount_due)}</span>
          </div>
          <p className="faint" style={{ marginBottom: 8 }}>
            Past their maturity date but still marked active. Reinvest the money, then mark each one as matured.
          </p>
          <div className="rows">
            {data.overdue.map((row) => <DepositRow key={row.id} row={row} overdue />)}
          </div>
        </Card>
      )}

      <section className="hero">
        <div className="hero-label">Due to pay out {months ? when : 'in total'}</div>
        <div className="hero-value num">{currency(data.amount_due)}</div>
        <p className="faint" style={{ marginTop: 8 }}>
          {data.count} {data.count === 1 ? 'deposit' : 'deposits'} · {currency(data.principal)} principal
        </p>
      </section>

      {!data.by_month.length ? (
        <StatePanel
          title={`No deposits mature ${when}`}
          message={months && months < 12 ? 'Try a longer window.' : 'Active fixed deposits show up here by maturity date.'}
        />
      ) : (
        data.by_month.map((month) => (
          <Card key={month.month}>
            <div className="card-head">
              <h2>{formatMonth(month.month)}</h2>
              <span className="num" style={{ fontWeight: 600 }}>
                {currency(month.amount_due)}
                <span className="faint" style={{ fontWeight: 400 }}> · {month.count}</span>
              </span>
            </div>
            <div className="rows">
              {month.deposits.map((row) => <DepositRow key={row.id} row={row} />)}
            </div>
          </Card>
        ))
      )}

      <p className="faint">
        Cumulative deposits pay principal plus interest at maturity. Payout deposits return the
        principal, since their interest was paid along the way. Amounts are estimates from the
        contracted rate.
      </p>
    </>
  );
}
