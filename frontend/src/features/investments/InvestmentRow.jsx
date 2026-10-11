import { Badge, Delta } from '../../components/Ui';
import { CATEGORY_COLORS } from '../../components/Charts';
import { currency, formatDate, percent, signedCurrency, toneOf } from '../../utils/format';

const statusTone = { ACTIVE: 'accent', SOLD: 'neutral', MATURED: 'neutral', CLOSED: 'neutral' };

/**
 * A closed holding has nothing left, so "cost held" and "value now" are both 0. Show
 * what went in and what came back instead, as the detail page does.
 *
 * The gain is the gain *of the two figures shown*, so the row adds up: for a
 * held position, on what is still held. Profit already booked by part-selling
 * it is `booked`, shown beside it rather than folded in - folded in, a row
 * reading "invested 24k, value 76k" claimed a 2.7L gain.
 */
function figures(investment) {
  const m = investment.metrics;
  if (investment.status !== 'ACTIVE') {
    return { invested: m.total_invested, value: m.total_proceeds, gain: m.total_gain, pct: m.return_pct, closed: true };
  }
  return {
    invested: m.invested,
    value: m.current_value,
    gain: m.unrealized_gain ?? m.total_gain,
    pct: m.unrealized_return_pct ?? m.return_pct,
    booked: m.booked_gain && Number(m.booked_gain) !== 0 ? m.booked_gain : null,
    closed: false,
  };
}

/** Card row - the primary presentation on phones. */
export function InvestmentRow({ investment, showOwner, onOpen }) {
  const { metrics: m } = investment;
  const f = figures(investment);
  return (
    <button className="row-card" onClick={onOpen} type="button">
      <div className="row-card-top">
        <div style={{ minWidth: 0 }}>
          <div className="row" style={{ gap: 7 }}>
            <span
              className="legend-dot"
              style={{ background: CATEGORY_COLORS[investment.category] }}
              aria-hidden="true"
            />
            <span className="row-card-name legend-name">{investment.name}</span>
          </div>
          <div className="row-card-meta">
            {investment.category_display} · {formatDate(investment.opened_on)}
            {showOwner && ` · ${investment.owner_name}`}
          </div>
        </div>
        <div style={{ textAlign: 'right', flex: '0 0 auto' }}>
          <div className="num" style={{ fontWeight: 600 }}>
            {currency(f.value)}
          </div>
          {f.closed && <div className="faint">realised</div>}
          <div className="faint">{m.holding_period.label}</div>
        </div>
      </div>

      <div className="row-card-bottom">
        <span className="muted num">Invested {currency(f.invested)}</span>
        <span style={{ textAlign: 'right' }}>
          <Delta amount={f.gain} pct={f.pct} />
          {f.booked && <div className="faint">{signedCurrency(f.booked)} booked</div>}
        </span>
      </div>

      {(investment.status !== 'ACTIVE' ||
        m.valuation_source === 'COST' ||
        m.valuation_source === 'REFERENCE' ||
        m.valuation_source === 'API') && (
        <div className="row" style={{ marginTop: 8, gap: 6 }}>
          {investment.status !== 'ACTIVE' && (
            <Badge tone={statusTone[investment.status]}>{investment.status_display}</Badge>
          )}
          {m.valuation_source === 'COST' && <Badge tone="warning">No price yet</Badge>}
          {m.valuation_source === 'API' && <Badge tone="positive">Live price</Badge>}
          {m.valuation_source === 'REFERENCE' && <Badge tone="warning">Reference price</Badge>}
        </div>
      )}
    </button>
  );
}

/** Table row - desktop only, where the extra columns fit comfortably. */
export function InvestmentTableRow({ investment, showOwner, onOpen }) {
  const { metrics: m } = investment;
  const f = figures(investment);
  const tone = toneOf(f.gain);

  return (
    <tr onClick={onOpen} tabIndex={0} onKeyDown={(event) => event.key === 'Enter' && onOpen()}>
      <td>
        <div className="row" style={{ gap: 8 }}>
          <span
            className="legend-dot"
            style={{ background: CATEGORY_COLORS[investment.category] }}
            aria-hidden="true"
          />
          <div>
            <div style={{ fontWeight: 560 }}>{investment.name}</div>
            <div className="faint">
              {investment.category_display} · {formatDate(investment.opened_on)} ·{' '}
              {m.holding_period.label}
            </div>
          </div>
        </div>
      </td>
      {showOwner && <td>{investment.owner_name}</td>}
      <td className="align-right num">{currency(f.invested)}</td>
      <td className="align-right num">
        {currency(f.value)}
        {f.closed && <div className="faint">realised</div>}
        {m.valuation_source === 'COST' && (
          <div className="faint">at cost</div>
        )}
        {m.valuation_source === 'ESTIMATED' && <div className="faint">estimated</div>}
      </td>
      <td className={`align-right num tone-${tone}`}>
        {tone === 'positive' ? '+' : ''}
        {currency(f.gain)}
        {f.booked && <div className="faint">{signedCurrency(f.booked)} booked</div>}
      </td>
      <td className={`align-right num tone-${tone}`}>{percent(f.pct)}</td>
      <td>
        <Badge tone={statusTone[investment.status]}>{investment.status_display}</Badge>
      </td>
    </tr>
  );
}
