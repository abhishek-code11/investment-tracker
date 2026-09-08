import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { reports as reportsApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { Alert, Badge, Card, Skeleton, StatePanel } from '../../components/Ui';
import { CATEGORY_COLORS } from '../../components/Charts';
import {
  CATEGORY_LABELS,
  currency,
  currencyCompact,
  formatDate,
  percent,
  quantity as formatQuantity,
  toNumber,
  toneOf,
} from '../../utils/format';

/**
 * Churn view: the three things a holdings list cannot tell you at a glance —
 * which lots are about to turn long-term, which are already cheap to exit, and
 * where the portfolio has drifted into one name.
 */
export function ChurnReport({ owner, family }) {
  const load = useCallback(
    (options) => reportsApi.churn({ owner, family }, options),
    [owner, family],
  );
  const { data, status, error, reload } = useResource(load);
  const [showAssumptions, setShowAssumptions] = useState(false);

  if (status === 'loading' && !data) return <Skeleton count={4} height={130} />;
  if (status === 'error') {
    return <StatePanel state="error" title="We couldn't load this report" message={error?.message} retry={reload} />;
  }

  const {
    financial_year: fy,
    realised,
    hold_a_little_longer: holdLonger,
    free_to_sell: freeToSell,
    loss_harvest: losses,
    trim_candidates: trim,
    concentration,
    stale_prices: stale,
    assumptions,
  } = data;

  if (!concentration.holdings.length && !realised.events.length) {
    return (
      <StatePanel
        title="Nothing to review yet"
        message="Once you hold something and record a price, this fills in with what is worth trimming or holding."
      />
    );
  }

  return (
    <>
      {/* --- realised this year, and what the exemption has left ---------- */}
      <Card>
        <div className="card-head">
          <h2>Booked this financial year</h2>
          <span className="faint">FY {fy.label}</span>
        </div>

        <div className="grid-2" style={{ gap: 12 }}>
          <div>
            <div className="stat-label">Short-term gains</div>
            <div className={`stat-value num tone-${toneOf(realised.short_term)}`}>
              {currency(realised.short_term)}
            </div>
            <div className="faint">Taxed at the higher rate</div>
          </div>
          <div>
            <div className="stat-label">Long-term gains</div>
            <div className={`stat-value num tone-${toneOf(realised.long_term)}`}>
              {currency(realised.long_term)}
            </div>
            <div className="faint">Taxed at the lower rate</div>
          </div>
        </div>

        <div style={{ marginTop: 14 }}>
          <div className="row-between" style={{ fontSize: 13, marginBottom: 5 }}>
            <span className="muted">Long-term equity exemption used</span>
            <span className="num">
              {currency(realised.ltcg_exemption_used)} of {currency(realised.ltcg_exemption_limit)}
            </span>
          </div>
          <div className="bar-track">
            <div
              className="bar-fill"
              style={{
                width: `${Math.min(
                  100,
                  (toNumber(realised.ltcg_exemption_used) /
                    toNumber(realised.ltcg_exemption_limit)) *
                    100,
                )}%`,
                background:
                  toNumber(realised.ltcg_exemption_remaining) > 0
                    ? 'var(--positive)'
                    : 'var(--warning)',
              }}
            />
          </div>
          <p className="faint" style={{ marginTop: 6 }}>
            {toNumber(realised.ltcg_exemption_remaining) > 0
              ? `${currency(realised.ltcg_exemption_remaining)} of long-term equity gain can still be realised this year before tax applies.`
              : 'The annual exemption is used up for this financial year.'}
          </p>
        </div>
      </Card>

      {/* --- the actionable bit: wait, or sell ---------------------------- */}
      {holdLonger.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Worth holding a little longer</h2>
            <Badge tone="warning">{holdLonger.length}</Badge>
          </div>
          <p className="faint" style={{ marginBottom: 10 }}>
            These purchases are close to qualifying as long-term. Selling now is taxed at the
            higher short-term rate.
          </p>
          <div className="stack-sm">
            {holdLonger.map((row) => (
              <LotRow
                key={row.lot_id}
                row={row}
                highlight={`${row.days_to_long_term} ${row.days_to_long_term === 1 ? 'day' : 'days'} to go`}
                highlightTone="warning"
                footer={
                  row.tax_if_sold_now !== null && row.tax_if_long_term !== null ? (
                    <>
                      Tax if sold now <strong className="num">{currency(row.tax_if_sold_now)}</strong>
                      {' · '}after it turns long-term{' '}
                      <strong className="num">{currency(row.tax_if_long_term)}</strong>
                      {' · '}
                      <span className="tone-positive num">
                        saving {currency(toNumber(row.tax_if_sold_now) - toNumber(row.tax_if_long_term))}
                      </span>
                    </>
                  ) : null
                }
              />
            ))}
          </div>
        </Card>
      )}

      {trim.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Clearest trims</h2>
            <Badge tone="accent">{trim.length}</Badge>
          </div>
          <p className="faint" style={{ marginBottom: 10 }}>
            Long-term already, sitting in a holding that has grown past{' '}
            {assumptions.concentration_limit_pct}% of the portfolio — the gain is taxed at the
            lower rate and the weight needs reducing anyway.
          </p>
          <div className="stack-sm">
            {trim.map((row) => (
              <LotRow key={row.lot_id} row={row} highlight="Long-term" highlightTone="positive" />
            ))}
          </div>
        </Card>
      )}

      {freeToSell.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Long-term, cheaper to exit</h2>
            <Badge tone="positive">{freeToSell.length}</Badge>
          </div>
          <div className="stack-sm">
            {freeToSell.slice(0, 8).map((row) => (
              <LotRow
                key={row.lot_id}
                row={row}
                highlight="Long-term"
                highlightTone="positive"
                footer={
                  row.tax_if_sold_now !== null ? (
                    <>
                      Indicative tax on this gain{' '}
                      <strong className="num">{currency(row.tax_if_sold_now)}</strong>
                    </>
                  ) : (
                    row.tax_basis
                  )
                }
              />
            ))}
          </div>
        </Card>
      )}

      {losses.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Sitting at a loss</h2>
            <Badge tone="negative">{losses.length}</Badge>
          </div>
          <p className="faint" style={{ marginBottom: 10 }}>
            Realising a loss can offset gains you have already booked this year. Only worth doing
            if you wanted out of the position anyway.
          </p>
          <div className="stack-sm">
            {losses.slice(0, 8).map((row) => (
              <LotRow key={row.lot_id} row={row} />
            ))}
          </div>
        </Card>
      )}

      {/* --- drift ------------------------------------------------------- */}
      <Card>
        <div className="card-head">
          <h2>Where the money sits</h2>
          {concentration.flagged.length > 0 && (
            <Badge tone="warning">{concentration.flagged.length} oversized</Badge>
          )}
        </div>
        <div className="stack-sm">
          {concentration.holdings.slice(0, 10).map((row) => (
            <div key={row.investment_id}>
              <div className="row-between" style={{ fontSize: 13, marginBottom: 4 }}>
                <Link to={`/investments/${row.investment_id}`} className="legend-name" style={{ color: 'inherit' }}>
                  {row.name}
                </Link>
                <span className="num" style={{ fontWeight: 560 }}>
                  {row.weight_pct}% · {currencyCompact(row.value)}
                </span>
              </div>
              <div className="bar-track">
                <div
                  className="bar-fill"
                  style={{
                    width: `${Math.min(100, toNumber(row.weight_pct))}%`,
                    background:
                      toNumber(row.weight_pct) > toNumber(assumptions.concentration_limit_pct)
                        ? 'var(--warning)'
                        : CATEGORY_COLORS[row.category],
                  }}
                />
              </div>
            </div>
          ))}
        </div>
        {concentration.flagged.length > 0 && (
          <Alert tone="warning">
            {concentration.flagged.map((row) => row.name).join(', ')}{' '}
            {concentration.flagged.length === 1 ? 'is' : 'are'} above{' '}
            {assumptions.concentration_limit_pct}% of the portfolio on their own.
          </Alert>
        )}
      </Card>

      {stale.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Prices worth refreshing first</h2>
          </div>
          <p className="faint" style={{ marginBottom: 8 }}>
            Any sell decision on these is guesswork until the price is up to date.
          </p>
          <div className="stack-sm">
            {stale.map((row) => (
              <div key={row.investment_id} className="row-between" style={{ fontSize: 13.5 }}>
                <Link to={`/investments/${row.investment_id}`} className="legend-name" style={{ color: 'inherit' }}>
                  {row.name}
                </Link>
                <span className="faint">
                  {row.valuation_source === 'COST'
                    ? 'no price recorded'
                    : `${row.days_old} days old`}
                </span>
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* --- be explicit about what was assumed -------------------------- */}
      <Card>
        <button
          type="button"
          className="row-between"
          style={{ background: 'none', border: 0, width: '100%', cursor: 'pointer', padding: 0 }}
          onClick={() => setShowAssumptions((value) => !value)}
          aria-expanded={showAssumptions}
        >
          <h2 style={{ fontSize: 15, fontWeight: 620 }}>How these numbers are worked out</h2>
          <span className="faint">{showAssumptions ? 'Hide' : 'Show'}</span>
        </button>

        {showAssumptions && (
          <div style={{ marginTop: 12 }}>
            <dl>
              {Object.entries(assumptions.long_term_after).map(([label, value]) => (
                <div className="kv" key={label}>
                  <dt>{label}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
              {Object.entries(assumptions.rates).map(([label, value]) => (
                <div className="kv" key={label}>
                  <dt>{label}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
              <div className="kv">
                <dt>Annual long-term exemption</dt>
                <dd>{assumptions.ltcg_exemption}</dd>
              </div>
              <div className="kv">
                <dt>Financial year starts</dt>
                <dd>{assumptions.financial_year_starts}</dd>
              </div>
            </dl>
            <Alert tone="info">{assumptions.disclaimer}</Alert>
          </div>
        )}
      </Card>
    </>
  );
}

/** One purchase lot, with what it cost, what it is worth, and how long it has been held. */
function LotRow({ row, highlight, highlightTone = 'neutral', footer }) {
  return (
    <div className="card card-tight" style={{ background: 'var(--surface-sunken)', border: 0 }}>
      <div className="row-between" style={{ alignItems: 'flex-start' }}>
        <div style={{ minWidth: 0 }}>
          <Link
            to={`/investments/${row.investment_id}`}
            className="legend-name"
            style={{ fontWeight: 560, color: 'inherit' }}
          >
            {row.name}
          </Link>
          <div className="faint">
            {formatQuantity(row.units)} bought {formatDate(row.purchased_on)} ·{' '}
            {row.holding_period.label} · {CATEGORY_LABELS[row.category]}
          </div>
        </div>
        {highlight && <Badge tone={highlightTone}>{highlight}</Badge>}
      </div>

      <div className="row-between" style={{ marginTop: 8, fontSize: 13 }}>
        <span className="muted num">
          {currency(row.cost)} → {currency(row.value)}
        </span>
        <span className={`num tone-${toneOf(row.unrealised_gain)}`} style={{ fontWeight: 560 }}>
          {toNumber(row.unrealised_gain) > 0 ? '+' : ''}
          {currency(row.unrealised_gain)} ({percent(row.return_pct)})
        </span>
      </div>

      {!row.priced && (
        <div className="faint" style={{ marginTop: 4 }}>
          No price recorded — shown at cost.
        </div>
      )}
      {footer && <div className="faint" style={{ marginTop: 6 }}>{footer}</div>}
    </div>
  );
}
