import { useCallback, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { investments as investmentsApi } from '../../api/endpoints';
import { useResource, useSubmit } from '../../hooks/useResource';
import { Alert, Badge, Button, Card, Delta, StatePanel } from '../../components/Ui';
import { BackIcon, RefreshIcon } from '../../components/Icons';
import { BuyModal, CloseModal, DemergerModal, PriceModal, SellModal } from './ActionModals';
import { DeleteTransactionModal, EditTransactionModal } from './TransactionModals';
import { SipCard } from './SipCard';
import { CATEGORY_SCHEMA, optionsOf } from './categorySchema';
import {
  VALUATION_NOTES,
  currency,
  formatDate,
  percent,
  quantity as formatQuantity,
  toneOf,
} from '../../utils/format';

/** The three measures, shortest useful gloss for a side-by-side. */
const RETURN_BASES = [
  { key: 'simple', label: 'Simple', hint: 'Gain over money in' },
  { key: 'compound', label: 'Compound', hint: 'A year at a time' },
  { key: 'xirr', label: 'XIRR', hint: 'By the dates money moved' },
];

const DETAIL_LABELS = {
  symbol: 'Symbol',
  isin: 'ISIN',
  exchange: 'Exchange',
  sector: 'Sector',
  amc: 'AMC',
  folio_number: 'Folio number',
  scheme_code: 'Scheme code',
  scheme_type: 'Scheme type',
  mode: 'Mode',
  sip_frequency: 'SIP frequency',
  sip_amount: 'Instalment',
  sip_end_date: 'SIP ends',
  institution: 'Bank',
  interest_rate: 'Interest rate',
  start_date: 'Start date',
  maturity_date: 'Maturity date',
  payout_frequency: 'Interest payout',
  compounding_per_year: 'Compounding per year',
  metal: 'Metal',
  form: 'Form',
  unit: 'Measured in',
  purity: 'Purity',
};

const optionLabel = (category, field, value, detail) => {
  const definition = CATEGORY_SCHEMA[category]?.detail.find((item) => item.name === field);
  if (!definition) return value;
  return optionsOf(definition, detail)?.find((option) => option.value === value)?.label ?? value;
};

function Row({ label, children }) {
  return (
    <div className="kv">
      <dt>{label}</dt>
      <dd className="num">{children}</dd>
    </div>
  );
}

export function InvestmentDetailPage() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [dialog, setDialog] = useState(null);
  const [flash, setFlash] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshError, setRefreshError] = useState(null);

  const load = useCallback((options) => investmentsApi.get(id, options), [id]);
  const { data: investment, status, error, reload, setData } = useResource(load);

  const remove = useSubmit(() => investmentsApi.remove(id));

  if (status === 'loading' && !investment) return <StatePanel state="loading" title="Loading investment…" />;
  if (status === 'error') {
    return (
      <div style={{ paddingTop: 16 }}>
        <StatePanel
          state="error"
          title={error?.status === 404 ? 'Investment not found' : "We couldn't load this investment"}
          message={
            error?.status === 404
              ? 'It may have been removed, or it belongs to someone else.'
              : error?.message
          }
          retry={error?.status === 404 ? undefined : reload}
        />
        <div style={{ marginTop: 12 }}>
          <Button variant="secondary" onClick={() => navigate('/investments')}>
            Back to investments
          </Button>
        </div>
      </div>
    );
  }

  const m = investment.metrics;
  const isActive = investment.status === 'ACTIVE';
  const isFd = investment.category === 'FIXED_DEPOSIT';
  const note = VALUATION_NOTES[m.valuation_source];
  // Whatever the server says it can price - one rule, not a guess per category.
  const canFetchPrice = isActive && Boolean(m.price_source_available);
  // A fixed deposit is a single contracted sum; topping the same record up
  // would earn interest from the original start date, which is not what
  // happened. Duplicating it as a new deposit is the honest equivalent.
  const canRepeat = !isFd;
  const isLivePrice = m.valuation_source === 'API';
  const sells = investment.transactions.filter((txn) => txn.kind === 'SELL');

  const applyUpdate = (updated, message) => {
    setData(updated);
    setDialog(null);
    setFlash(message);
  };

  /**
   * Start a brand new investment carrying this one's descriptive details and
   * its most recent purchase amounts. Nothing is created until it is saved.
   */
  const duplicate = () => {
    const purchases = investment.transactions.filter((txn) => txn.kind === 'BUY');
    const latest = purchases[purchases.length - 1];
    navigate('/investments/new', {
      state: {
        prefill: {
          category: investment.category,
          name: investment.name,
          notes: investment.notes || '',
          detail: investment.detail || {},
          quantity: latest?.quantity ?? '',
          price: latest?.price_per_unit ?? '',
          charges: latest?.charges ?? '',
          principal: isFd ? (latest?.amount ?? '') : '',
        },
      },
    });
  };

  const refreshPrice = async () => {
    setFlash(null);
    setRefreshError(null);
    setRefreshing(true);
    try {
      const updated = await investmentsApi.refreshPrice(id);
      setData(updated);
      setFlash(`Live price updated to ${currency(updated.metrics.current_price, { paise: true })}.`);
    } catch (caught) {
      setRefreshError(caught.message);
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <button className="back-link" type="button" onClick={() => navigate('/investments')}>
        <BackIcon style={{ width: 16, height: 16 }} />
        Investments
      </button>

      {flash && <Alert tone="success">{flash}</Alert>}
      {refreshError && <Alert>{refreshError}</Alert>}
      {remove.error && <Alert>{remove.error}</Alert>}

      <section className="hero">
        <div className="row-between" style={{ alignItems: 'flex-start' }}>
          <div style={{ minWidth: 0 }}>
            <h2 style={{ fontSize: 19, fontWeight: 640, letterSpacing: '-0.02em' }}>{investment.name}</h2>
            <div className="faint" style={{ marginTop: 2 }}>
              {investment.category_display} · Held {m.holding_period.label}
              {investment.owner_name ? ` · ${investment.owner_name}` : ''}
            </div>
          </div>
          <Badge tone={isActive ? 'accent' : 'neutral'}>{investment.status_display}</Badge>
        </div>

        <div className="hero-label" style={{ marginTop: 14 }}>
          {isActive ? 'Current value' : 'Total returned'}
        </div>
        <div className="hero-value num">
          {currency(isActive ? m.current_value : m.total_proceeds)}
        </div>
        <div className="hero-delta">
          <Delta amount={m.total_gain} pct={m.return_pct} />
        </div>
      </section>

      {note && <Alert tone="warning">{note}</Alert>}
      {isLivePrice && (
        <div className="row" style={{ gap: 7 }}>
          <Badge tone="positive">Live price</Badge>
          <span className="faint">
            {currency(m.current_price, { paise: true })} · marked {formatDate(m.valuation_date)}
          </span>
        </div>
      )}

      <div className="stat-grid stat-grid-4">
        <div className="stat">
          <div className="stat-label">Invested</div>
          <div className="stat-value num">{currency(m.total_invested)}</div>
        </div>
        <div className="stat">
          <div className="stat-label">{isFd ? 'Deposits' : 'Units held'}</div>
          <div className="stat-value num">{isFd ? '1' : formatQuantity(m.units_held)}</div>
        </div>
        <div className="stat">
          <div className="stat-label">{isFd ? 'Principal' : 'Average cost'}</div>
          <div className="stat-value num">{currency(m.average_cost)}</div>
        </div>
        <div className="stat">
          <div className="stat-label">Return</div>
          <div className={`stat-value num tone-${m.total_gain >= 0 ? 'positive' : 'negative'}`}>
            {percent(m.return_pct)}
          </div>
        </div>
      </div>

      {isActive && (
        <div className="sticky-actions">
          {canFetchPrice && (
            <Button variant="secondary" className="btn-block" onClick={refreshPrice} loading={refreshing}>
              <RefreshIcon style={{ width: 15, height: 15 }} spinning={refreshing} />
              {refreshing ? 'Fetching…' : 'Refresh price'}
            </Button>
          )}
          {!isFd && (
            <Button variant="secondary" className="btn-block" onClick={() => setDialog({ type: 'price' })}>
              {canFetchPrice ? 'Set manually' : 'Update price'}
            </Button>
          )}
          {!isFd && (
            <Button variant="secondary" className="btn-block" onClick={() => setDialog({ type: 'buy' })}>
              Add units
            </Button>
          )}
          <Button className="btn-block" onClick={() => setDialog({ type: 'sell' })}>
            {isFd ? 'Close deposit' : 'Sell'}
          </Button>
        </div>
      )}

      <Card>
        <div className="card-head">
          <h2>Returns</h2>
        </div>
        <dl>
          <Row label="Invested (all purchases)">{currency(m.total_invested)}</Row>
          {isActive && <Row label="Cost of current holding">{currency(m.invested)}</Row>}
          {isActive && <Row label="Current value">{currency(m.current_value)}</Row>}
          <Row label="Unrealised gain">
            <span className={`tone-${Number(m.unrealized_gain) >= 0 ? 'positive' : 'negative'}`}>
              {currency(m.unrealized_gain)}
            </span>
          </Row>
          <Row label="Realised gain">
            <span className={`tone-${Number(m.realized_gain) >= 0 ? 'positive' : 'negative'}`}>
              {currency(m.realized_gain)}
            </span>
          </Row>
          {Number(m.income_received) > 0 && (
            <Row label="Interest received (estimated)">{currency(m.income_received)}</Row>
          )}
          <Row label="Total charges">{currency(m.total_charges)}</Row>
          <Row label="Holding period">{m.holding_period.label}</Row>
          {m.valuation_date && <Row label="Price marked on">{formatDate(m.valuation_date)}</Row>}
        </dl>

        {/* The same performance three ways. They are shown together rather than
            behind a control because the gap between them is the useful part:
            a wide one means the money went in at very different times. */}
        {m.returns && (
          <div className="stat-grid" style={{ marginTop: 14 }}>
            {RETURN_BASES.map((item) => (
              <div className="stat" key={item.key}>
                <div className="stat-label">{item.label}</div>
                <div className={`stat-value num tone-${toneOf(m.returns[item.key])}`}>
                  {m.returns[item.key] === null ? '-' : percent(m.returns[item.key])}
                </div>
                <div className="faint">{item.hint}</div>
              </div>
            ))}
          </div>
        )}
      </Card>

      {investment.sip && (
        <SipCard
          investment={investment}
          onPosted={(updated) => applyUpdate(updated, 'SIP instalments recorded.')}
        />
      )}

      {m.fixed_deposit && (
        <Card>
          <div className="card-head">
            <h2>Deposit projection</h2>
            <Badge tone="warning">Estimated</Badge>
          </div>
          <dl>
            <Row label="Principal">{currency(m.fixed_deposit.principal)}</Row>
            <Row label="Interest accrued so far">{currency(m.fixed_deposit.interest_accrued)}</Row>
            <Row label="Expected interest at maturity">{currency(m.fixed_deposit.expected_interest)}</Row>
            <Row label="Maturity amount">{currency(m.fixed_deposit.maturity_amount)}</Row>
            <Row label="Tenure">{m.fixed_deposit.tenure.label}</Row>
            <Row label={m.fixed_deposit.is_matured ? 'Matured' : 'Days to maturity'}>
              {m.fixed_deposit.is_matured ? 'Yes' : m.fixed_deposit.days_to_maturity}
            </Row>
          </dl>
          <p className="faint" style={{ marginTop: 10 }}>
            Calculated from the contracted rate, not a market price. Record the actual credit when the
            deposit closes.
          </p>
        </Card>
      )}

      {investment.detail && (
        <Card>
          <div className="card-head">
            <h2>{investment.category_display} details</h2>
          </div>
          <dl>
            {Object.entries(investment.detail)
              .filter(([, value]) => value !== '' && value !== null)
              .map(([key, value]) => (
                <Row key={key} label={DETAIL_LABELS[key] || key}>
                  {key.endsWith('_date')
                    ? formatDate(value)
                    : key === 'interest_rate'
                      ? `${value}%`
                      : optionLabel(investment.category, key, value, investment.detail)}
                </Row>
              ))}
            {investment.listed_name &&
              investment.listed_name.toLowerCase() !== investment.name.toLowerCase() && (
                <Row label="Now listed as">{investment.listed_name}</Row>
              )}
            <Row label="Investment date">{formatDate(investment.opened_on)}</Row>
            {investment.closed_on && <Row label="Closed on">{formatDate(investment.closed_on)}</Row>}
          </dl>
        </Card>
      )}

      {sells.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Sale details</h2>
          </div>
          <dl>
            {sells.map((txn) => (
              <div key={txn.id}>
                <Row label={`Sold on ${formatDate(txn.txn_date)}`}>
                  {formatQuantity(txn.quantity)} @ {currency(txn.price_per_unit, { paise: true })}
                </Row>
                <Row label="Proceeds">{currency(txn.amount)}</Row>
                <Row label="Cost basis">{currency(txn.cost_basis)}</Row>
                <Row label="Realised gain">
                  <span className={`tone-${Number(txn.realized_gain) >= 0 ? 'positive' : 'negative'}`}>
                    {currency(txn.realized_gain)}
                  </span>
                </Row>
              </div>
            ))}
          </dl>
        </Card>
      )}

      <Card>
        <div className="card-head">
          <h2>Transaction history</h2>
          <span className="faint">{investment.transactions.length} recorded</span>
        </div>
        <p className="faint" style={{ marginBottom: 6 }}>
          Entered something wrongly? Correct or remove any row and the returns are recalculated.
        </p>
        <div>
          {[...investment.transactions].reverse().map((txn) => {
            const unsold = Number(txn.units_remaining ?? 0);
            // A split moves no money. Showing it as a quantity at a price would
            // read as a trade, which is exactly what it is not.
            const isSplit = txn.kind === 'SPLIT';
            const isDemerge = txn.kind === 'DEMERGE';
            const isAdjustment = isSplit || isDemerge;
            return (
              <div className="timeline-item" key={txn.id}>
                <span
                  className="timeline-marker"
                  style={{
                    background: isAdjustment
                      ? 'var(--surface-sunken)'
                      : txn.kind === 'BUY'
                        ? 'var(--accent-soft)'
                        : 'var(--positive-soft)',
                    color: isAdjustment
                      ? 'var(--text-muted)'
                      : txn.kind === 'BUY'
                        ? 'var(--accent-text)'
                        : 'var(--positive)',
                  }}
                  aria-hidden="true"
                >
                  {isSplit ? '1:N' : isDemerge ? '%' : txn.kind === 'BUY' ? 'IN' : 'OUT'}
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="row-between">
                    <span style={{ fontWeight: 555 }}>
                      {isSplit
                        ? `Split 1:${Number(txn.ratio)}`
                        : isDemerge
                          ? 'Demerger'
                          : txn.kind_display}
                    </span>
                    {!isAdjustment && (
                      <span className="num" style={{ fontWeight: 560 }}>{currency(txn.amount)}</span>
                    )}
                  </div>
                  <div className="faint">
                    {formatDate(txn.txn_date)}
                    {isSplit
                      ? ` · every unit held became ${Number(txn.ratio)}, at a ${Number(txn.ratio)}th of the cost`
                      : isDemerge
                        ? ` · ${txn.notes || 'part of the cost moved to the company split off'}`
                        : ` · ${formatQuantity(txn.quantity)} @ ${currency(txn.price_per_unit, { paise: true })}`}
                    {!isAdjustment && Number(txn.charges) > 0 && ` · charges ${currency(txn.charges)}`}
                  </div>
                  {txn.kind === 'BUY' && (
                    <div className="faint">
                      {unsold > 0
                        ? `${formatQuantity(txn.units_remaining)} of ${formatQuantity(txn.quantity)} still held`
                        : 'Fully sold'}
                    </div>
                  )}
                  {txn.kind === 'SELL' && txn.realized_gain !== null && (
                    <div className="faint">
                      Realised{' '}
                      <span className={`tone-${Number(txn.realized_gain) >= 0 ? 'positive' : 'negative'}`}>
                        {currency(txn.realized_gain)}
                      </span>
                      {txn.source_lot ? ' · from one specific purchase' : ''}
                    </div>
                  )}
                  {txn.notes && <div className="faint">{txn.notes}</div>}

                  <div className="row" style={{ gap: 6, marginTop: 7, flexWrap: 'wrap' }}>
                    {isActive && txn.kind === 'BUY' && unsold > 0 && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setDialog({ type: 'sell', lot: txn.id })}
                      >
                        Sell these {formatQuantity(txn.units_remaining)}
                      </Button>
                    )}
                    {/* Repeating a regular purchase or sale should not mean
                        retyping it. A deposit is a one-off, so an FD instead
                        offers "another like this" as a new investment. */}
                    {isActive && canRepeat && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          setDialog({
                            type: txn.kind === 'BUY' ? 'buy' : 'sell',
                            initial: {
                              quantity: txn.quantity,
                              price_per_unit: txn.price_per_unit,
                              charges: txn.charges,
                              notes: txn.notes || '',
                            },
                          })
                        }
                      >
                        Copy
                      </Button>
                    )}
                    <Button size="sm" variant="ghost" onClick={() => setDialog({ type: 'edit-txn', txn })}>
                      Edit
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setDialog({ type: 'delete-txn', txn })}>
                      Delete
                    </Button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </Card>

      {investment.valuations.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>Price history</h2>
          </div>
          <dl>
            {investment.valuations.slice(0, 8).map((valuation) => (
              <Row key={valuation.id} label={formatDate(valuation.as_of)}>
                {currency(valuation.price_per_unit, { paise: true })}
                <span className="faint"> · {valuation.source === 'API' ? 'market data' : 'entered'}</span>
              </Row>
            ))}
          </dl>
        </Card>
      )}

      {investment.notes && (
        <Card>
          <div className="card-head">
            <h2>Notes</h2>
          </div>
          <p style={{ whiteSpace: 'pre-wrap' }}>{investment.notes}</p>
        </Card>
      )}

      <div className="row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <Button variant="secondary" size="sm" onClick={() => navigate(`/investments/${id}/edit`)}>
          Edit details
        </Button>
        <Button variant="secondary" size="sm" onClick={duplicate}>
          {isFd ? 'Another deposit like this' : 'Add another like this'}
        </Button>
        {isActive && investment.category === 'STOCK' && (
          <Button variant="secondary" size="sm" onClick={() => setDialog({ type: 'demerge' })}>
            Record demerger
          </Button>
        )}
        {isActive && (
          <Button variant="secondary" size="sm" onClick={() => setDialog({ type: 'close' })}>
            Close without sale
          </Button>
        )}
        {sells.length === 0 && (
          <Button
            variant="danger"
            size="sm"
            loading={remove.pending}
            onClick={async () => {
              if (!window.confirm('Delete this investment and its history? This cannot be undone.')) return;
              try {
                await remove.submit();
                navigate('/investments', { replace: true });
              } catch {
                /* surfaced above */
              }
            }}
          >
            Delete
          </Button>
        )}
      </div>

      {dialog?.type === 'buy' && (
        <BuyModal
          investment={investment}
          initial={dialog.initial}
          open
          onClose={() => setDialog(null)}
          onDone={(updated) => applyUpdate(updated, 'Purchase recorded.')}
        />
      )}
      {dialog?.type === 'sell' && (
        <SellModal
          investment={investment}
          initialLot={dialog.lot}
          initial={dialog.initial}
          open
          onClose={() => setDialog(null)}
          onDone={(updated) => applyUpdate(updated, 'Sale recorded. The purchase history is unchanged.')}
        />
      )}
      {dialog?.type === 'price' && (
        <PriceModal investment={investment} open onClose={() => setDialog(null)}
          onDone={(updated, message) => applyUpdate(updated, message)} />
      )}
      {dialog?.type === 'demerge' && (
        <DemergerModal investment={investment} open onClose={() => setDialog(null)}
          onDone={(updated) => applyUpdate(updated, 'Demerger recorded. The cost has moved across.')} />
      )}
      {dialog?.type === 'close' && (
        <CloseModal investment={investment} open onClose={() => setDialog(null)}
          onDone={(updated) => applyUpdate(updated, 'Investment closed.')} />
      )}
      {dialog?.type === 'edit-txn' && (
        <EditTransactionModal
          investment={investment}
          txn={dialog.txn}
          open
          onClose={() => setDialog(null)}
          onDone={(updated) => applyUpdate(updated, 'Transaction corrected and returns recalculated.')}
        />
      )}
      {dialog?.type === 'delete-txn' && (
        <DeleteTransactionModal
          investment={investment}
          txn={dialog.txn}
          open
          onClose={() => setDialog(null)}
          onDone={(updated) => applyUpdate(updated, 'Transaction deleted and returns recalculated.')}
        />
      )}
    </div>
  );
}
