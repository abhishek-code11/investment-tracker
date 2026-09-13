import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { imports as importsApi } from '../../api/endpoints';
import { useAuth } from '../auth/AuthContext';
import { OwnerFilter } from '../users/OwnerFilter';
import { Alert, Badge, Button, Card, Stat, StatePanel } from '../../components/Ui';
import { currency, formatDate, quantity } from '../../utils/format';

/**
 * Bring a broker's own tradebook in.
 *
 * The upload is read twice on purpose: once to show what it would do, once to
 * do it. Nothing is stored in between, so closing the tab half way through
 * leaves nothing behind, and the preview cannot promise something the import
 * then does differently - it is the same request with `confirm` set.
 *
 * The file is never trusted to say whose it is: the server reads the columns.
 * When it is not sure, this page asks rather than letting it guess.
 */

const FIELD_LABELS = {
  symbol: 'Symbol',
  isin: 'ISIN',
  txn_date: 'Trade date',
  kind: 'Buy / sell',
  quantity: 'Quantity',
  price: 'Price',
  trade_id: 'Trade id',
  order_id: 'Order id',
  exchange: 'Exchange',
  segment: 'Segment',
  name: 'Company',
  time: 'Time',
};

const ACTION_LABELS = {
  CREATE: { text: 'New holding', tone: 'accent' },
  ADD: { text: 'Add to existing', tone: 'neutral' },
  SKIP: { text: 'Skipped', tone: 'warning' },
};

export function ImportPage() {
  const { isAdmin } = useAuth();
  const inputRef = useRef(null);
  const [file, setFile] = useState(null);
  const [broker, setBroker] = useState('');
  const [owner, setOwner] = useState(null);
  const [result, setResult] = useState(null);
  const [applied, setApplied] = useState(null);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState('');

  const send = async (chosen, options = {}) => {
    if (!chosen) return;
    setError(null);
    setPending(options.confirm ? 'commit' : 'preview');
    try {
      const response = await importsApi.upload(chosen, { broker, owner, ...options });
      setResult(response);
      if (options.confirm) setApplied(response.applied);
    } catch (caught) {
      setError(caught.message);
      if (!options.confirm) setResult(null);
    } finally {
      setPending('');
    }
  };

  const choose = (chosen) => {
    setFile(chosen);
    setApplied(null);
    setResult(null);
    setBroker('');
    send(chosen, { broker: '' });
  };

  const reset = () => {
    setFile(null);
    setResult(null);
    setApplied(null);
    setError(null);
    setBroker('');
    if (inputRef.current) inputRef.current.value = '';
  };

  const detection = result?.detection;
  const preview = result?.preview;
  const totals = preview?.totals;

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <p className="faint" style={{ maxWidth: '62ch' }}>
        Upload a tradebook from Zerodha (Kite) or Upstox and every share trade in it becomes part
        of your ledger — matched to holdings you already have, and dated as it actually happened.
        Nothing is written until you say so.
      </p>

      <Card>
        <div className="card-head">
          <h2>1. Choose the file</h2>
          {file && (
            <Button variant="ghost" size="sm" onClick={reset}>
              Start again
            </Button>
          )}
        </div>

        <div className="field">
          <label htmlFor="tradebook">Tradebook (.csv or .xlsx)</label>
          <input
            id="tradebook"
            ref={inputRef}
            className="control"
            type="file"
            accept=".csv,.xlsx,text/csv"
            onChange={(event) => choose(event.target.files?.[0] || null)}
          />
          <span className="field-hint">
            Zerodha: Console → Reports → Tradebook. Upstox: Reports → Trades. Charges are not in a
            tradebook, so imported trades carry none.
          </span>
        </div>

        {isAdmin && (
          <div style={{ marginTop: 12, maxWidth: 260 }}>
            <OwnerFilter
              value={owner}
              onChange={setOwner}
              label="Import into"
              allLabel="My own portfolio"
            />
          </div>
        )}

        {pending === 'preview' && <p className="faint">Reading the file…</p>}
        {error && <Alert tone="warning">{error}</Alert>}
      </Card>

      {detection && (
        <Card>
          <div className="card-head">
            <h2>2. What it is</h2>
            {!detection.needs_choice && (
              <span className="faint">{Math.round(detection.confidence * 100)}% match</span>
            )}
          </div>

          {detection.needs_choice ? (
            <div className="stack-sm">
              <Alert tone="info">
                {detection.reason || 'We could not tell which report that file is.'} Pick it
                yourself and we will read it that way.
              </Alert>
              <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'flex-end' }}>
                <label className="field" style={{ minWidth: 220 }}>
                  <span>Read it as</span>
                  <select
                    className="control"
                    value={broker}
                    onChange={(event) => setBroker(event.target.value)}
                  >
                    <option value="">Choose a broker…</option>
                    {(detection.choices || []).map((choice) => (
                      <option key={choice.broker} value={choice.broker}>
                        {choice.broker_label} {choice.report_label.toLowerCase()}
                      </option>
                    ))}
                  </select>
                </label>
                <Button disabled={!broker} loading={pending === 'preview'} onClick={() => send(file)}>
                  Read the file
                </Button>
              </div>
            </div>
          ) : (
            <div className="stack-sm">
              <p>
                <strong>{detection.broker_label}</strong> {detection.report_label.toLowerCase()}
                {detection.sheet ? ` · sheet “${detection.sheet}”` : ''}
              </p>
              <div className="chips" style={{ flexWrap: 'wrap' }}>
                {Object.entries(detection.columns || {}).map(([field, header]) => (
                  <span className="chip" key={field} aria-disabled="true">
                    {FIELD_LABELS[field] || field} ← {header}
                  </span>
                ))}
              </div>
            </div>
          )}
        </Card>
      )}

      {preview && (
        <>
          <Card>
            <div className="card-head">
              <h2>{applied ? '3. What was imported' : '3. What will happen'}</h2>
            </div>
            <div className="stat-grid stat-grid-4">
              <Stat label="Trades to import" value={totals.trades} />
              <Stat label="New holdings" value={totals.new_holdings} />
              <Stat label="Already on file" value={totals.duplicates} />
              <Stat label="Rows skipped" value={totals.skipped_rows + totals.blocked} />
            </div>
            {totals.trades > 0 && (
              <p className="faint" style={{ marginTop: 10 }}>
                {currency(totals.invested)} of purchases across {totals.instruments}{' '}
                {totals.instruments === 1 ? 'instrument' : 'instruments'}.
              </p>
            )}
          </Card>

          {preview.groups.length === 0 ? (
            <StatePanel
              title="Nothing to import"
              message="No share trades were found in that file."
            />
          ) : (
            <div className="stack-sm">
              {preview.groups.map((group) => (
                <GroupRow key={group.key} group={group} />
              ))}
            </div>
          )}

          {preview.row_problems.length > 0 && (
            <Card>
              <div className="card-head">
                <h2>Rows we left alone</h2>
              </div>
              <ul className="faint" style={{ margin: 0, paddingLeft: 18 }}>
                {preview.row_problems.slice(0, 12).map((problem) => (
                  <li key={`${problem.row}-${problem.reason}`}>
                    Row {problem.row}
                    {problem.symbol ? ` · ${problem.symbol}` : ''} — {problem.reason}
                  </li>
                ))}
                {preview.row_problems.length > 12 && (
                  <li>and {preview.row_problems.length - 12} more.</li>
                )}
              </ul>
            </Card>
          )}

          {applied ? (
            <Alert tone="success">
              Imported {applied.trades_added}{' '}
              {applied.trades_added === 1 ? 'trade' : 'trades'} — {applied.holdings_created} new{' '}
              {applied.holdings_created === 1 ? 'holding' : 'holdings'}, {applied.holdings_updated}{' '}
              updated. <Link to="/investments">See your investments</Link>, then refresh prices to
              value them.
            </Alert>
          ) : (
            <div className="sticky-actions">
              <Button
                className="btn-block"
                loading={pending === 'commit'}
                disabled={!totals.trades}
                onClick={() => send(file, { confirm: true })}
              >
                {totals.trades
                  ? `Import ${totals.trades} ${totals.trades === 1 ? 'trade' : 'trades'}`
                  : 'Nothing new to import'}
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

/** One instrument in the file: where its trades will land, or why they will not. */
function GroupRow({ group }) {
  const action = ACTION_LABELS[group.action] || ACTION_LABELS.ADD;
  return (
    <Card className="card-tight">
      <div className="row-between" style={{ gap: 12, flexWrap: 'wrap', alignItems: 'flex-start' }}>
        <div style={{ minWidth: 0 }}>
          <div className="row" style={{ gap: 8, alignItems: 'baseline', flexWrap: 'wrap' }}>
            <strong>{group.name}</strong>
            <span className="faint">{group.symbol}</span>
            <Badge tone={action.tone}>{action.text}</Badge>
          </div>
          <div className="faint" style={{ marginTop: 2 }}>
            {group.new_trades} {group.new_trades === 1 ? 'trade' : 'trades'}
            {group.buys > 0 && ` · ${quantity(group.units_in)} units in`}
            {group.sells > 0 && ` · ${quantity(group.units_out)} units out`}
            {group.duplicates > 0 && ` · ${group.duplicates} already on file`}
          </div>
          {group.first_date && (
            <div className="faint" style={{ marginTop: 2 }}>
              {formatDate(group.first_date)}
              {group.last_date !== group.first_date && ` – ${formatDate(group.last_date)}`}
              {group.investment_name ? ` · into ${group.investment_name}` : ''}
            </div>
          )}
          {group.problem && (
            <div className="tone-negative" style={{ marginTop: 6, fontSize: 12.5 }}>
              {group.problem}
            </div>
          )}
        </div>
        {group.buys > 0 && (
          <div style={{ textAlign: 'right' }}>
            <div className="num" style={{ fontWeight: 560 }}>
              {currency(group.invested)}
            </div>
            <div className="faint">purchases</div>
          </div>
        )}
      </div>
    </Card>
  );
}
