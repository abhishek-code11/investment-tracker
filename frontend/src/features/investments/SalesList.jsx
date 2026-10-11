import { Badge, Delta, Stat } from '../../components/Ui';
import { CATEGORY_COLORS } from '../../components/Charts';
import { CATEGORY_LABELS, currency, formatDate, percent, quantity, signedCurrency, toneOf } from '../../utils/format';

/** Whether the holding a sale came out of is still held - a partial sale leaves it active. */
const heldBadge = (sale) =>
  sale.holding_status === 'ACTIVE' ? <Badge tone="accent">Still held</Badge> : <Badge>Exited</Badge>;

/**
 * Every sale, one row per trade. The "Closed" view: what has actually been
 * sold, including partial sales from positions still held.
 */
export function SalesList({ data, showOwner, onOpen }) {
  const { results, totals, page_totals: pageTotals } = data;
  return (
    <>
      <div className="stack-sm">
        <span className="faint">
          {pageTotals.count < data.count ? `Showing ${pageTotals.count} of ${data.count}` : `All ${data.count}`}{' '}
          {data.count === 1 ? 'sale' : 'sales'}
        </span>
        <div className="stat-grid stat-grid-4" aria-label="Totals for the sales shown">
          <Stat label="Cost of units sold" value={currency(pageTotals.cost_basis)} />
          <Stat label="Proceeds" value={currency(pageTotals.proceeds)} />
          <Stat
            label={Number(pageTotals.realized_gain) < 0 ? 'Realised loss' : 'Realised gain'}
            value={signedCurrency(pageTotals.realized_gain)}
            tone={toneOf(pageTotals.realized_gain)}
          />
          <Stat label="Return" value={percent(pageTotals.return_pct)} tone={toneOf(pageTotals.realized_gain)} />
        </div>
        {pageTotals.count < data.count && (
          <span className="faint">
            All {data.count} matching the filters: {currency(totals.proceeds)} proceeds · realised{' '}
            <Delta amount={totals.realized_gain} pct={totals.return_pct} />
          </span>
        )}
      </div>

      <div className="rows rows-mobile">
        {results.map((sale) => (
          <button key={sale.id} className="row-card" type="button" onClick={() => onOpen(sale.investment_id)}>
            <div className="row-card-top">
              <div style={{ minWidth: 0 }}>
                <div className="row" style={{ gap: 7 }}>
                  <span className="legend-dot" style={{ background: CATEGORY_COLORS[sale.category] }} aria-hidden="true" />
                  <span className="row-card-name legend-name">{sale.name}</span>
                </div>
                <div className="row-card-meta">
                  Sold {formatDate(sale.txn_date)} · {quantity(sale.quantity)} @ {currency(sale.price_per_unit)}
                  {showOwner && ` · ${sale.owner_name}`}
                </div>
              </div>
              <div className="num" style={{ fontWeight: 600, flex: '0 0 auto' }}>
                {currency(sale.proceeds)}
              </div>
            </div>
            <div className="row-card-bottom">
              {heldBadge(sale)}
              <Delta amount={sale.realized_gain} pct={sale.return_pct} />
            </div>
          </button>
        ))}
      </div>

      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Investment</th>
              {showOwner && <th>Owner</th>}
              <th>Sold on</th>
              <th className="align-right">Units @ price</th>
              <th className="align-right">Cost</th>
              <th className="align-right">Proceeds</th>
              <th className="align-right">Realised gain / loss</th>
              <th>Holding</th>
            </tr>
          </thead>
          <tbody>
            {results.map((sale) => (
              <tr
                key={sale.id}
                tabIndex={0}
                onClick={() => onOpen(sale.investment_id)}
                onKeyDown={(event) => event.key === 'Enter' && onOpen(sale.investment_id)}
              >
                <td>
                  <div className="row" style={{ gap: 8 }}>
                    <span className="legend-dot" style={{ background: CATEGORY_COLORS[sale.category] }} aria-hidden="true" />
                    <div>
                      <div style={{ fontWeight: 560 }}>{sale.name}</div>
                      <div className="faint">{CATEGORY_LABELS[sale.category] || sale.category}</div>
                    </div>
                  </div>
                </td>
                {showOwner && <td>{sale.owner_name}</td>}
                <td className="num">{formatDate(sale.txn_date)}</td>
                <td className="align-right num">
                  {quantity(sale.quantity)} @ {currency(sale.price_per_unit)}
                </td>
                <td className="align-right num">{sale.cost_basis === null ? '-' : currency(sale.cost_basis)}</td>
                <td className="align-right num">{currency(sale.proceeds)}</td>
                <td className="align-right">
                  <Delta amount={sale.realized_gain} pct={sale.return_pct} />
                </td>
                <td>{heldBadge(sale)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
