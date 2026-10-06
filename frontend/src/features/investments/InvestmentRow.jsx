import { Badge, Delta } from '../../components/Ui';
import { CATEGORY_COLORS } from '../../components/Charts';
import { currency, formatDate, percent, toneOf } from '../../utils/format';

const statusTone = { ACTIVE: 'accent', SOLD: 'neutral', MATURED: 'neutral', CLOSED: 'neutral' };

/**
 * A closed holding has nothing left, so "cost held" and "value now" are both 0. Show
 * what went in and what came back instead, as the detail page does.
 */
function figures(investment) {
  const m = investment.metrics;
  return investment.status === 'ACTIVE'
    ? { invested: m.invested, value: m.current_value, closed: false }
    : { invested: m.total_invested, value: m.total_proceeds, closed: true };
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
        <Delta amount={m.total_gain} pct={m.return_pct} />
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
  const tone = toneOf(m.total_gain);
  const f = figures(investment);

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
        {currency(m.total_gain)}
      </td>
      <td className={`align-right num tone-${tone}`}>{percent(m.return_pct)}</td>
      <td>
        <Badge tone={statusTone[investment.status]}>{investment.status_display}</Badge>
      </td>
    </tr>
  );
}
