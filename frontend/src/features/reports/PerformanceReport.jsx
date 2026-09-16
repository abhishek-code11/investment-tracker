import { useCallback, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { reports as reportsApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { Alert, Badge, Card, Skeleton, StatePanel } from '../../components/Ui';
import { SelectInput } from '../../components/Field';
import { groupReturns } from '../../utils/returns';
import { CATEGORY_COLORS } from '../../components/Charts';
import {
  CATEGORY_LABELS,
  currency,
  formatDate,
  percent,
  quantity as formatQuantity,
  toNumber,
  toneOf,
} from '../../utils/format';

const CATEGORY_OPTIONS = [
  { value: '', label: 'All categories' },
  { value: 'STOCK', label: 'Stocks' },
  { value: 'MUTUAL_FUND', label: 'Mutual funds' },
  { value: 'FIXED_DEPOSIT', label: 'Fixed deposits' },
  { value: 'GOLD', label: 'Gold' },
];

const SORTS = [
  { value: 'return_desc', label: 'Best return first' },
  { value: 'return_asc', label: 'Worst return first' },
  { value: 'value_desc', label: 'Largest holding first' },
  { value: 'age_desc', label: 'Held longest first' },
  { value: 'age_asc', label: 'Held shortest first' },
];

/**
 * Hold-or-sell view: filter by how long something has been held and by
 * category, then read the return.
 *
 * Rows can be whole holdings or individual purchases. For anything bought more
 * than once — a SIP especially — the purchase view is the truthful one, because
 * each instalment has its own holding period and its own return.
 */
const BASIS_KEY = 'it-return-basis';
const BASES = ['simple', 'compound', 'xirr'];

function readBasis() {
  try {
    const stored = localStorage.getItem(BASIS_KEY);
    return BASES.includes(stored) ? stored : 'simple';
  } catch {
    return 'simple';
  }
}

/** The figure for the chosen measure, or null when it cannot honestly be given. */
const rateOf = (row, basis) => {
  const value = row.returns?.[basis];
  return value === undefined ? null : value;
};

export function PerformanceReport({ owner, family }) {
  const load = useCallback(
    (options) => reportsApi.performance({ owner, family }, options),
    [owner, family],
  );
  const { data, status, error, reload } = useResource(load);

  const [bucket, setBucket] = useState('');
  const [category, setCategory] = useState('');
  const [sort, setSort] = useState('return_desc');
  const [byLot, setByLot] = useState(false);
  const [basis, setBasis] = useState(readBasis);

  // Which measure you read returns by is a standing preference, not a per-visit
  // decision - somebody who thinks in XIRR thinks in XIRR next week too.
  const chooseBasis = (next) => {
    setBasis(next);
    try {
      localStorage.setItem(BASIS_KEY, next);
    } catch {
      /* private mode: the choice still holds for this session */
    }
  };

  const rows = useMemo(() => {
    if (!data) return [];
    const source = byLot ? data.lots : data.holdings;
    // A holding bought more than once spans several periods. Match it if *any*
    // of its purchases falls in the selected one, otherwise a recent top-up
    // would be hidden behind the date of the first purchase.
    const filtered = source.filter(
      (row) =>
        (!bucket || (row.holding_buckets || [row.holding_bucket]).includes(bucket)) &&
        (!category || row.category === category),
    );
    const comparators = {
      // Sorting follows whichever measure is on screen, so "best first" means
      // best by the number the user is actually reading.
      return_desc: (a, b) => toNumber(rateOf(b, basis)) - toNumber(rateOf(a, basis)),
      return_asc: (a, b) => toNumber(rateOf(a, basis)) - toNumber(rateOf(b, basis)),
      value_desc: (a, b) => toNumber(b.current_value) - toNumber(a.current_value),
      age_desc: (a, b) => b.holding_period.days - a.holding_period.days,
      age_asc: (a, b) => a.holding_period.days - b.holding_period.days,
    };
    return [...filtered].sort(comparators[sort]);
  }, [data, byLot, bucket, category, sort]);

  // Subtotals for whatever the user has filtered to. The server cannot supply
  // these without a round trip per dropdown change, so it ships each row's cash
  // flows and its own formulas are re-applied here - see utils/returns.js. With
  // no filter set the result equals the server's own portfolio figure, and that
  // equality is what keeps the exception honest.
  //
  // Above the early returns below, and it has to stay there: the first render
  // has no data and bails out, so a hook placed after that point runs on the
  // second render and not the first, which React refuses outright.
  const group = useMemo(
    () => groupReturns(rows, { asOf: data?.as_of, floorDays: data?.annualise_floor_days }),
    [rows, data?.as_of, data?.annualise_floor_days],
  );

  if (status === 'loading' && !data) return <Skeleton count={4} height={110} />;
  if (status === 'error') {
    return <StatePanel state="error" title="We couldn't load this report" message={error?.message} retry={reload} />;
  }

  // Rows that matched on one purchase but also hold others outside the period.
  const partialMatches = bucket
    ? rows.filter((row) => (row.holding_buckets || []).length > 1).length
    : 0;

  const basisMeta = (data.return_bases || []).find((item) => item.key === basis);
  const basisLabel = basisMeta?.label || 'Return';

  const { invested, value, gain } = group;
  const groupReturn = group[basis];

  const portfolio = data.portfolio?.returns;

  return (
    <>
      {portfolio && (
        <Card className="card-tight">
          <div className="row-between" style={{ gap: 12, flexWrap: 'wrap' }}>
            <div>
              <strong style={{ fontSize: 14 }}>Whole portfolio</strong>
              <div className="faint">
                Every holding, unfiltered — a rate cannot be averaged across a subset.
              </div>
            </div>
            <div className="row" style={{ gap: 18 }}>
              {(data.return_bases || []).map((item) => (
                <div key={item.key}>
                  <div className="stat-label">{item.label}</div>
                  <div
                    className={`num tone-${toneOf(portfolio[item.key])}`}
                    style={{ fontWeight: 620, fontSize: 15 }}
                  >
                    {portfolio[item.key] === null ? '—' : percent(portfolio[item.key])}
                  </div>
                </div>
              ))}
            </div>
          </div>
        </Card>
      )}

      <Card>
        <div className="stack-sm">
          <SelectInput
            label="Held for"
            value={bucket}
            onChange={(event) => setBucket(event.target.value)}
            options={[
              { value: '', label: 'Any length of time' },
              ...data.buckets.map((item) => ({ value: item.key, label: item.label })),
            ]}
          />
          <SelectInput
            label="Category"
            value={category}
            onChange={(event) => setCategory(event.target.value)}
            options={CATEGORY_OPTIONS}
          />
          <SelectInput
            label="Sort by"
            value={sort}
            onChange={(event) => setSort(event.target.value)}
            options={SORTS}
          />
          <SelectInput
            label="Return measured as"
            value={basis}
            onChange={(event) => chooseBasis(event.target.value)}
            options={(data.return_bases || []).map((item) => ({
              value: item.key,
              label: item.label,
            }))}
            hint={(data.return_bases || []).find((item) => item.key === basis)?.note}
          />

          <div className="chips" role="group" aria-label="Row detail">
            <button
              type="button"
              className="chip"
              aria-pressed={!byLot}
              onClick={() => setByLot(false)}
            >
              Whole holdings
            </button>
            <button
              type="button"
              className="chip"
              aria-pressed={byLot}
              onClick={() => setByLot(true)}
            >
              Each purchase
            </button>
          </div>
          {byLot && (
            <p className="faint">
              Each purchase is listed separately — for a SIP, every instalment has its own
              holding period and return.
            </p>
          )}
        </div>
      </Card>

      {/* What the current filter adds up to. */}
      <div className="stat-grid stat-grid-4">
        <div className="stat">
          <div className="stat-label">Matching</div>
          <div className="stat-value num">{rows.length}</div>
        </div>
        <div className="stat">
          <div className="stat-label">Invested</div>
          <div className="stat-value num">{currency(invested)}</div>
        </div>
        <div className="stat">
          <div className="stat-label">Value</div>
          <div className="stat-value num">{currency(value)}</div>
        </div>
        <div className="stat">
          <div className="stat-label">Return ({basisLabel.toLowerCase()})</div>
          <div className={`stat-value num tone-${toneOf(gain)}`}>
            {groupReturn === null ? '—' : percent(groupReturn)}
          </div>
        </div>
      </div>

      {partialMatches > 0 && !byLot && (
        <Alert tone="info">
          {partialMatches} {partialMatches === 1 ? 'holding was' : 'holdings were'} bought more
          than once and span several periods. The figures below cover the whole holding — switch
          to <strong>Each purchase</strong> to see only the parts held for this long.
        </Alert>
      )}

      {rows.length === 0 ? (
        <StatePanel
          title="Nothing matches"
          message="No holding falls in that period and category. Try widening the filter."
        />
      ) : (
        <>
          {/* Phones: cards. Wide screens: a table. */}
          <div className="rows rows-mobile">
            {rows.map((row) => (
              <PerformanceCard
                key={row.id ?? row.investment_id}
                row={row}
                byLot={byLot}
                basis={basis}
              />
            ))}
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{byLot ? 'Purchase' : 'Investment'}</th>
                  <th>Held</th>
                  <th className="align-right">Invested</th>
                  <th className="align-right">Value</th>
                  <th className="align-right">Gain</th>
                  <th className="align-right">{basisLabel}</th>
                  <th className="align-right">{basis === 'simple' ? 'XIRR' : 'Simple'}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const tone = toneOf(row.total_gain);
                  return (
                    <tr key={`t-${row.id ?? row.investment_id}`}>
                      <td>
                        <div className="row" style={{ gap: 8 }}>
                          <span
                            className="legend-dot"
                            style={{ background: CATEGORY_COLORS[row.category] }}
                            aria-hidden="true"
                          />
                          <div>
                            <Link
                              to={`/investments/${row.investment_id ?? row.id}`}
                              style={{ color: 'inherit', fontWeight: 550 }}
                            >
                              {row.name}
                            </Link>
                            <div className="faint">
                              {row.category_display} · from {formatDate(row.opened_on)}
                              {!byLot && row.purchases > 1 ? ` · ${row.purchases} purchases` : ''}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td>
                        {heldLabel(row, byLot)}
                        {!byLot && row.open_lots > 1 && (
                          <div className="faint">{row.open_lots} purchases</div>
                        )}
                      </td>
                      <td className="align-right num">{currency(row.invested)}</td>
                      <td className="align-right num">{currency(row.current_value)}</td>
                      <td className={`align-right num tone-${tone}`}>
                        {toNumber(row.total_gain) > 0 ? '+' : ''}
                        {currency(row.total_gain)}
                      </td>
                      <td className={`align-right num tone-${tone}`} style={{ fontWeight: 600 }}>
                        {rateOf(row, basis) === null ? '—' : percent(rateOf(row, basis))}
                      </td>
                      <td className="align-right num muted">
                        {basis === 'simple'
                          ? row.returns?.xirr === null
                            ? '—'
                            : percent(row.returns?.xirr)
                          : percent(row.returns?.simple)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <p className="faint">
            {basisMeta?.note}{' '}
            {basis !== 'simple' &&
              `Left blank under ${data.annualise_floor_days} days, where annualising a short run turns noise into a headline.`}
          </p>
        </>
      )}
    </>
  );
}

/**
 * How long this row has been held. A holding bought more than once is shown as
 * a span — calling it simply "4 months" when half of it is 2 months old is the
 * sort of half-truth that makes a filter look broken.
 */
function heldLabel(row, byLot) {
  if (byLot || !row.shortest_hold || row.open_lots <= 1) return row.holding_period.label;
  if (row.shortest_hold.label === row.holding_period.label) return row.holding_period.label;
  return `${row.shortest_hold.label} – ${row.holding_period.label}`;
}

function PerformanceCard({ row, byLot, basis }) {
  const tone = toneOf(row.total_gain);
  return (
    <Link
      to={`/investments/${row.investment_id ?? row.id}`}
      className="row-card"
      style={{ display: 'block' }}
    >
      <div className="row-card-top">
        <div style={{ minWidth: 0 }}>
          <div className="row" style={{ gap: 7 }}>
            <span
              className="legend-dot"
              style={{ background: CATEGORY_COLORS[row.category] }}
              aria-hidden="true"
            />
            <span className="row-card-name legend-name">{row.name}</span>
          </div>
          <div className="row-card-meta">
            {CATEGORY_LABELS[row.category]} · held {heldLabel(row, byLot)}
            {byLot ? ` · ${formatQuantity(row.units_held)} units` : ''}
            {!byLot && row.purchases > 1 ? ` · ${row.purchases} purchases` : ''}
          </div>
        </div>
        <div style={{ textAlign: 'right', flex: '0 0 auto' }}>
          <div className={`num tone-${tone}`} style={{ fontWeight: 640, fontSize: 17 }}>
            {rateOf(row, basis) === null ? '—' : percent(rateOf(row, basis))}
          </div>
          {basis === 'simple' ? (
            row.returns?.xirr !== null && (
              <div className="faint">{percent(row.returns?.xirr)} XIRR</div>
            )
          ) : (
            <div className="faint">{percent(row.returns?.simple)} simple</div>
          )}
        </div>
      </div>

      <div className="row-card-bottom">
        <span className="muted num">
          {currency(row.invested)} → {currency(row.current_value)}
        </span>
        <span className={`num tone-${tone}`}>
          {toNumber(row.total_gain) > 0 ? '+' : ''}
          {currency(row.total_gain)}
        </span>
      </div>

      {row.valuation_source === 'COST' && (
        <div className="row" style={{ marginTop: 8 }}>
          <Badge tone="warning">No price yet</Badge>
        </div>
      )}
    </Link>
  );
}
