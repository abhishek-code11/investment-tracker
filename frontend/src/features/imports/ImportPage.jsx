import { useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { imports as importsApi } from '../../api/endpoints';
import { useAuth } from '../auth/AuthContext';
import { OwnerFilter } from '../users/OwnerFilter';
import { Alert, Badge, Button, Card, Stat, StatePanel } from '../../components/Ui';
import { currency, formatDate, quantity, toNumber } from '../../utils/format';

/**
 * Bring a broker's own tradebooks in.
 *
 * The upload is read twice on purpose: once to show what it would do, once to
 * do it. Nothing is stored in between, so closing the tab half way through
 * leaves nothing behind, and the preview cannot promise something the import
 * then does differently - it is the same request with `confirm` set.
 *
 * Several files go up together and reconcile as one batch, because a year is
 * exported a quarter at a time and a sale in one file is routinely paid for by
 * a purchase in another.
 *
 * A file is never trusted to say whose it is: the server reads the columns.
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
  SKIP: { text: 'Blocked', tone: 'warning' },
  ERROR: { text: 'Not read', tone: 'warning' },
};

const FILTERS = [
  { value: '', label: 'All' },
  { value: 'CREATE', label: 'New' },
  { value: 'ADD', label: 'Existing' },
  { value: 'SKIP', label: 'Blocked' },
  { value: 'ERROR', label: 'Not read' },
];

const SORTS = [
  { value: 'problem', label: 'Problems first' },
  { value: 'symbol', label: 'Symbol A–Z' },
  { value: 'invested', label: 'Largest first' },
  { value: 'trades', label: 'Most trades' },
];

const bySymbol = (a, b) => a.symbol.localeCompare(b.symbol);

const SORTERS = {
  symbol: bySymbol,
  invested: (a, b) => b.invested - a.invested || bySymbol(a, b),
  trades: (a, b) => b.trades - a.trades || bySymbol(a, b),
  problem: (a, b) => Number(Boolean(b.problem)) - Number(Boolean(a.problem)) || bySymbol(a, b),
};

export function ImportPage() {
  const { isAdmin } = useAuth();
  const inputRef = useRef(null);
  const [files, setFiles] = useState([]);
  const [broker, setBroker] = useState('');
  const [owner, setOwner] = useState(null);
  const [result, setResult] = useState(null);
  const [applied, setApplied] = useState(null);
  const [error, setError] = useState(null);
  const [pending, setPending] = useState('');
  // Opening purchases the user has supplied for instruments the file cannot
  // account for. Held here, not on the server, so an abandoned import leaves
  // nothing behind - the same reason the file itself is posted twice.
  const [openings, setOpenings] = useState([]);
  // Demergers are held the same way, and for the same reason.
  const [demergers, setDemergers] = useState([]);

  const send = async (chosen, options = {}) => {
    if (!chosen || !chosen.length) return;
    setError(null);
    setPending(options.confirm ? 'commit' : 'preview');
    try {
      const response = await importsApi.upload(chosen, {
        broker,
        owner,
        openings,
        demergers,
        ...options,
      });
      setResult(response);
      if (options.confirm) setApplied(response.applied);
    } catch (caught) {
      setError(caught.message);
      if (!options.confirm) setResult(null);
    } finally {
      setPending('');
    }
  };

  const choose = (list) => {
    const chosen = Array.from(list || []);
    setFiles(chosen);
    setApplied(null);
    setResult(null);
    setBroker('');
    setOpenings([]);
    setDemergers([]);
    send(chosen, { broker: '', openings: [], demergers: [] });
  };

  /** Record what the holder says these units cost, and read the preview again. */
  const addOpening = (opening) => {
    const next = [...openings, opening];
    setOpenings(next);
    send(files, { openings: next });
  };

  /** Say which holding these shares were demerged out of, and read it again. */
  const addDemerger = (demerger) => {
    const next = [...demergers, demerger];
    setDemergers(next);
    send(files, { demergers: next });
  };

  const chooseOwner = (next) => {
    setOwner(next);
    setApplied(null);
    // The preview on screen belongs to whoever it was read for; read it again
    // rather than leave one person's numbers above another person's import.
    if (files.length) send(files, { owner: next });
  };

  const reset = () => {
    setFiles([]);
    setResult(null);
    setApplied(null);
    setError(null);
    setBroker('');
    setOpenings([]);
    setDemergers([]);
    if (inputRef.current) inputRef.current.value = '';
  };

  const detections = result?.detections || [];
  const needsChoice = detections.some((item) => item.needs_choice);
  const many = detections.length > 1;
  const preview = result?.preview;
  const totals = preview?.totals;

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <p className="faint" style={{ maxWidth: '62ch' }}>
        Upload tradebooks from Zerodha (Kite) or Upstox and every share trade in them becomes part
        of your ledger — matched to holdings you already have, and dated as it actually happened.
        Pick as many files as you like; they are read as one batch. Nothing is written until you
        say so.
      </p>

      <Card>
        <div className="card-head">
          <h2>1. Choose the file</h2>
          {files.length > 0 && (
            <Button variant="ghost" size="sm" onClick={reset}>
              Start again
            </Button>
          )}
        </div>

        <div className="field">
          <label htmlFor="tradebook">Tradebooks (.csv or .xlsx)</label>
          <input
            id="tradebook"
            ref={inputRef}
            className="control"
            type="file"
            multiple
            accept=".csv,.xlsx,text/csv"
            onChange={(event) => choose(event.target.files)}
          />
          <span className="field-hint">
            Zerodha: Console → Reports → Tradebook. Upstox: Reports → Trades. Several files at once
            is fine — a sale in one finds the shares another bought. Charges are not in a tradebook,
            so imported trades carry none.
          </span>
        </div>

        {isAdmin && (
          <div style={{ marginTop: 12, maxWidth: 260 }}>
            <OwnerFilter
              value={owner}
              onChange={chooseOwner}
              label="Import into"
              allLabel="My own portfolio"
            />
          </div>
        )}

        {pending === 'preview' && (
          <p className="faint">Reading {files.length > 1 ? `${files.length} files` : 'the file'}…</p>
        )}
        {error && <Alert tone="warning">{error}</Alert>}
      </Card>

      {detections.length > 0 && (
        <Card>
          <div className="card-head">
            <h2>2. What {many ? 'they are' : 'it is'}</h2>
            <span className="faint">
              {detections.length} {many ? 'files' : 'file'}
            </span>
          </div>

          <div className="rows">
            {detections.map((item) => (
              <FileReading key={item.file} detection={item} />
            ))}
          </div>

          {needsChoice && (
            <div className="stack-sm" style={{ marginTop: 12 }}>
              <Alert tone="info">
                {many
                  ? 'One of those files does not match a report we know. Name it yourself and we will read the unrecognised ones that way.'
                  : `${detections[0].reason || 'We could not tell which report that file is.'} Pick it yourself and we will read it that way.`}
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
                    {(detections[0].choices || []).map((choice) => (
                      <option key={choice.broker} value={choice.broker}>
                        {choice.broker_label} {choice.report_label.toLowerCase()}
                      </option>
                    ))}
                  </select>
                </label>
                <Button
                  disabled={!broker}
                  loading={pending === 'preview'}
                  onClick={() => send(files)}
                >
                  Read {many ? 'the files' : 'the file'}
                </Button>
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
              <Stat label="Rows skipped" value={totals.skipped_rows} />
            </div>
            {totals.trades > 0 && (
              <p className="faint" style={{ marginTop: 10 }}>
                {currency(totals.invested)} of purchases across {totals.instruments}{' '}
                {totals.instruments === 1 ? 'instrument' : 'instruments'}.
              </p>
            )}
            {totals.blocked > 0 && (
              <p className="faint" style={{ marginTop: 6 }}>
                {totals.blocked} {totals.blocked === 1 ? 'instrument was' : 'instruments were'}{' '}
                left out — each says why below.
              </p>
            )}
            {totals.demergers > 0 && (
              <p className="faint" style={{ marginTop: 6 }}>
                {totals.demergers}{' '}
                {totals.demergers === 1 ? 'demerger divides a holding' : 'demergers divide holdings'}{' '}
                — the cost moves across rather than being counted twice.
              </p>
            )}
            {totals.splits > 0 && (
              <p className="faint" style={{ marginTop: 6 }}>
                {totals.splits} stock {totals.splits === 1 ? 'split was' : 'splits were'} recognised
                and recorded as {totals.splits === 1 ? 'a split' : 'splits'} — your broker writes
                one as a sale of the whole holding and a repurchase, which would report a disposal
                that never happened.
              </p>
            )}
          </Card>

          <PreviewTable
            preview={preview}
            applied={applied}
            onAddOpening={applied ? null : addOpening}
            onAddDemerger={applied ? null : addDemerger}
            busy={pending === 'preview'}
          />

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
                onClick={() => send(files, { confirm: true })}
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

/**
 * Every line the file contained, in one place: the instruments that will land,
 * and underneath the same filter, the rows the parser would not read at all.
 * A skipped row never becomes an instrument, so listing it anywhere else is
 * how it gets missed.
 *
 * Rendered twice - cards below 900px, a table above it - which is the pattern
 * the investments list already uses. A tradebook is checked on a phone more
 * often than not, and a seven-column table is unreadable there.
 */
function PreviewTable({ preview, applied, onAddOpening, onAddDemerger, busy }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('');
  const [source, setSource] = useState('');
  const [sort, setSort] = useState('problem');

  const entries = [
    ...preview.groups.map((group) => ({
      id: group.key,
      symbol: group.symbol,
      name: group.name,
      action: group.action,
      trades: group.new_trades,
      buys: group.buys,
      sells: group.sells,
      unitsIn: group.units_in,
      unitsOut: group.units_out,
      invested: toNumber(group.invested),
      sources: group.sources || [],
      duplicates: group.duplicates,
      first: group.first_date,
      last: group.last_date,
      into: group.investment_name,
      problem: group.problem,
      note: group.note,
      splits: group.splits || [],
      demerger: group.demerger,
      isin: group.isin,
    })),
    ...preview.row_problems.map((problem, position) => ({
      id: `row-${problem.row}-${position}`,
      symbol: problem.symbol || '—',
      name: `Row ${problem.row}`,
      action: 'ERROR',
      trades: 0,
      buys: 0,
      sells: 0,
      invested: 0,
      sources: problem.file ? [problem.file] : [],
      duplicates: 0,
      problem: problem.reason,
      splits: [],
      demerger: null,
      isin: '',
    })),
  ];

  // A demerger's parent has to be in this upload, because its cost is carved
  // out of its own lots. Only instruments that bought something can be one.
  const parents = preview.groups
    .filter((group) => group.buys > 0)
    .map((group) => ({ symbol: group.symbol, isin: group.isin, name: group.name }));

  // Which files fed this batch, so one of several can be looked at alone.
  const sources = [...new Set(entries.flatMap((entry) => entry.sources))].sort();

  const needle = query.trim().toLowerCase();
  const matches = (entry) =>
    !needle ||
    entry.symbol.toLowerCase().includes(needle) ||
    (entry.name || '').toLowerCase().includes(needle) ||
    entry.sources.some((name) => name.toLowerCase().includes(needle));

  const shown = entries
    .filter(
      (entry) =>
        (!filter || entry.action === filter) &&
        (!source || entry.sources.includes(source)) &&
        matches(entry),
    )
    .sort(SORTERS[sort] || SORTERS.symbol);

  const countOf = (action) =>
    entries.filter(
      (entry) => (!action || entry.action === action) && (!source || entry.sources.includes(source)),
    ).length;

  return (
    <Card>
      <div className="card-head">
        <h2>Line by line</h2>
        <span className="faint">
          {shown.length === entries.length
            ? `${entries.length} ${entries.length === 1 ? 'line' : 'lines'}`
            : `${shown.length} of ${entries.length}`}
        </span>
      </div>

      <div className="stack-sm" style={{ marginBottom: 12 }}>
        <input
          className="control"
          type="search"
          value={query}
          placeholder="Search symbol or company"
          aria-label="Search this file by symbol or company"
          onChange={(event) => setQuery(event.target.value)}
        />
        <div className="chips" style={{ flexWrap: 'wrap' }}>
          {FILTERS.map((option) => {
            const count = countOf(option.value);
            return (
              <button
                key={option.value || 'all'}
                type="button"
                className="chip"
                aria-pressed={filter === option.value}
                // Nothing of that kind in this file: leave the chip, but dead,
                // so the count still answers "were there any?".
                disabled={count === 0 && option.value !== ''}
                onClick={() => setFilter(option.value)}
              >
                {option.label} {count}
              </button>
            );
          })}
        </div>
        <div className="row" style={{ gap: 10 }}>
          <label className="field" style={{ flex: 1 }}>
            <span className="visually-hidden">Sort by</span>
            <select className="control" value={sort} onChange={(event) => setSort(event.target.value)}>
              {SORTS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          {sources.length > 1 && (
            <label className="field" style={{ flex: 1 }}>
              <span className="visually-hidden">Which file</span>
              <select
                className="control"
                value={source}
                onChange={(event) => setSource(event.target.value)}
              >
                <option value="">Every file</option>
                {sources.map((name) => (
                  <option key={name} value={name}>
                    {name}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </div>

      {shown.length === 0 ? (
        <StatePanel
          title={entries.length ? 'No matches' : 'Nothing to import'}
          message={
            entries.length
              ? 'Try a different search, or clear the filters.'
              : 'No share trades were found in that file.'
          }
        />
      ) : (
        <>
          <div className="rows rows-mobile">
            {shown.map((entry) => (
              <EntryCard
                  key={entry.id}
                  entry={entry}
                  showSource={sources.length > 1}
                  onAddOpening={onAddOpening}
                  onAddDemerger={onAddDemerger}
                  parents={parents}
                  busy={busy}
                />
            ))}
          </div>

          <div className="table-wrap table-static">
            <table>
              <thead>
                <tr>
                  <th>Instrument</th>
                  <th>What happens</th>
                  <th className="align-right">Trades</th>
                  <th className="align-right">Units in</th>
                  <th className="align-right">Units out</th>
                  <th className="align-right">Invested</th>
                  <th>Period</th>
                  {sources.length > 1 && <th>From</th>}
                </tr>
              </thead>
              <tbody>
                {shown.map((entry) => (
                  <EntryRow
                    key={entry.id}
                    entry={entry}
                    showSource={sources.length > 1}
                    onAddOpening={onAddOpening}
                    onAddDemerger={onAddDemerger}
                    parents={parents}
                    busy={busy}
                  />
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      {preview.not_shown > 0 && (
        <p className="faint" style={{ marginTop: 10 }}>
          and {preview.not_shown} more {preview.not_shown === 1 ? 'instrument' : 'instruments'}{' '}
          {applied ? 'imported' : 'to import'}, not listed here.
        </p>
      )}
    </Card>
  );
}

const periodOf = (entry) =>
  entry.first
    ? `${formatDate(entry.first)}${entry.last !== entry.first ? ` – ${formatDate(entry.last)}` : ''}`
    : '—';

/** One line of the file on a phone. */
function EntryCard({ entry, showSource, onAddOpening, onAddDemerger, parents, busy }) {
  const action = ACTION_LABELS[entry.action] || ACTION_LABELS.ADD;
  return (
    <div className="row-card is-static">
      <div className="row-card-top">
        <div style={{ minWidth: 0 }}>
          <div className="row-card-name">{entry.name}</div>
          <div className="row-card-meta">
            {entry.symbol}
            {entry.first ? ` · ${periodOf(entry)}` : ''}
            {showSource && entry.sources.length ? ` · ${entry.sources.join(', ')}` : ''}
          </div>
        </div>
        <Badge tone={action.tone}>{action.text}</Badge>
      </div>
      {entry.note && !entry.problem && (
        <div className="row-card-bottom faint">{entry.note}</div>
      )}
      {entry.splits.map((split) => (
        <div className="row-card-bottom faint" key={split.txn_date}>
          1:{Number(split.ratio)} split on {formatDate(split.txn_date)} — recorded as a split, not
          a sale.
        </div>
      ))}
      {entry.demerger && (
        <div className="row-card-bottom faint">
          {entry.demerger.cost_percent}% of this holding's cost moves to{' '}
          {entry.demerger.child} on {formatDate(entry.demerger.txn_date)}.
        </div>
      )}
      {entry.problem ? (
        <>
          <div className="row-card-bottom tone-negative">{entry.problem}</div>
          {onAddOpening && entry.action === 'SKIP' && (
            <ResolveBlocked
              entry={entry}
              parents={parents}
              onAddOpening={onAddOpening}
              onAddDemerger={onAddDemerger}
              busy={busy}
            />
          )}
        </>
      ) : (
        <div className="row-card-bottom">
          <span className="faint">
            {entry.trades} {entry.trades === 1 ? 'trade' : 'trades'}
            {entry.buys > 0 && ` · ${quantity(entry.unitsIn)} in`}
            {entry.sells > 0 && ` · ${quantity(entry.unitsOut)} out`}
            {entry.duplicates > 0 && ` · ${entry.duplicates} on file`}
            {entry.into ? ` · into ${entry.into}` : ''}
          </span>
          <span className="num" style={{ fontWeight: 560 }}>
            {currency(entry.invested)}
          </span>
        </div>
      )}
    </div>
  );
}

/** The same line where there is room for columns. */
/**
 * Where a blocked instrument's units came from.
 *
 * Two answers, and they are not the same event. An earlier purchase adds cost
 * that was paid and never recorded. A demerger adds no cost at all - it divides
 * cost already sitting in another holding, which is why that one asks which
 * holding rather than how much.
 */
function ResolveBlocked({ entry, parents, onAddOpening, onAddDemerger, busy }) {
  const [choice, setChoice] = useState('');
  const others = (parents || []).filter((item) => item.symbol !== entry.symbol);

  if (!choice) {
    return (
      <div className="resolve-choice">
        <span className="faint">Where did these units come from?</span>
        <Button variant="secondary" onClick={() => setChoice('bought')}>
          I bought them earlier
        </Button>
        {onAddDemerger && others.length > 0 && (
          <Button variant="secondary" onClick={() => setChoice('demerger')}>
            They came from a demerger
          </Button>
        )}
      </div>
    );
  }

  return (
    <>
      {choice === 'bought' ? (
        <OpeningForm entry={entry} onAdd={onAddOpening} busy={busy} />
      ) : (
        <DemergerForm entry={entry} parents={others} onAdd={onAddDemerger} busy={busy} />
      )}
      <button type="button" className="link-button faint" onClick={() => setChoice('')}>
        Back
      </button>
    </>
  );
}

/**
 * Which holding these shares were demerged out of, and how much of its cost
 * came with them.
 *
 * The percentage is the one in the company's scheme of arrangement. Nothing
 * here works it out: no feed carries it, and a worked-out proportion is a
 * worked-out capital gain.
 */
function DemergerForm({ entry, parents, onAdd, busy }) {
  const [parent, setParent] = useState('');
  const [txnDate, setTxnDate] = useState('');
  const [units, setUnits] = useState('');
  const [percent, setPercent] = useState('');

  const chosen = parents.find((item) => item.symbol === parent);
  const ready = chosen && txnDate && Number(units) > 0 && Number(percent) > 0 && Number(percent) < 100;

  return (
    <form
      className="opening-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (!ready) return;
        onAdd({
          child_symbol: entry.symbol,
          child_isin: entry.isin || '',
          parent_symbol: chosen.symbol,
          parent_isin: chosen.isin || '',
          txn_date: txnDate,
          units,
          cost_percent: percent,
        });
      }}
    >
      <div className="opening-fields">
        <label>
          <span className="faint">Demerged from</span>
          <select value={parent} onChange={(event) => setParent(event.target.value)}>
            <option value="">Choose a holding</option>
            {parents.map((item) => (
              <option key={item.symbol} value={item.symbol}>
                {item.name || item.symbol}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span className="faint">Demerged on</span>
          <input
            type="date"
            value={txnDate}
            max={new Date().toISOString().slice(0, 10)}
            onChange={(event) => setTxnDate(event.target.value)}
          />
        </label>
        <label>
          <span className="faint">Units received</span>
          <input
            type="number"
            min="0"
            step="any"
            value={units}
            onChange={(event) => setUnits(event.target.value)}
          />
        </label>
        <label>
          <span className="faint">Share of cost (%)</span>
          <input
            type="number"
            min="0"
            max="100"
            step="any"
            value={percent}
            onChange={(event) => setPercent(event.target.value)}
          />
        </label>
      </div>
      <Button type="submit" variant="secondary" disabled={!ready} loading={busy}>
        Record demerger
      </Button>
    </form>
  );
}

/**
 * What the holder says these units cost.
 *
 * Shown on an instrument the file sells but never buys. Demerged and merged
 * shares reach a demat account with no trade behind them, and the apportioned
 * cost comes from the company's own scheme of arrangement - so it is asked for
 * rather than derived. A derived cost is a derived capital gain.
 */
function OpeningForm({ entry, onAdd, busy }) {
  const [txnDate, setTxnDate] = useState('');
  const [units, setUnits] = useState('');
  const [price, setPrice] = useState('');

  const ready = txnDate && Number(units) > 0 && price !== '';

  return (
    <form
      className="opening-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (!ready) return;
        onAdd({
          symbol: entry.symbol,
          isin: entry.isin || '',
          txn_date: txnDate,
          quantity: units,
          price_per_unit: price,
        });
      }}
    >
      <div className="opening-fields">
        <label>
          <span className="faint">Bought on</span>
          <input
            type="date"
            value={txnDate}
            max={new Date().toISOString().slice(0, 10)}
            onChange={(event) => setTxnDate(event.target.value)}
          />
        </label>
        <label>
          <span className="faint">Units</span>
          <input
            type="number"
            min="0"
            step="any"
            value={units}
            onChange={(event) => setUnits(event.target.value)}
          />
        </label>
        <label>
          <span className="faint">Cost per unit</span>
          <input
            type="number"
            min="0"
            step="any"
            value={price}
            onChange={(event) => setPrice(event.target.value)}
          />
        </label>
      </div>
      <Button type="submit" variant="secondary" disabled={!ready} loading={busy}>
        Record opening purchase
      </Button>
    </form>
  );
}

function EntryRow({ entry, showSource, onAddOpening, onAddDemerger, parents, busy }) {
  const action = ACTION_LABELS[entry.action] || ACTION_LABELS.ADD;
  return (
    <tr>
      <td>
        <div style={{ fontWeight: 560 }}>{entry.name}</div>
        <div className="faint">
          {entry.symbol}
          {entry.into ? ` · into ${entry.into}` : ''}
        </div>
        {entry.problem && (
          <div className="tone-negative" style={{ marginTop: 4, maxWidth: '44ch' }}>
            {entry.problem}
          </div>
        )}
        {entry.note && !entry.problem && (
          <div className="faint" style={{ marginTop: 4, maxWidth: '44ch' }}>
            {entry.note}
          </div>
        )}
        {entry.splits.map((split) => (
          <div className="faint" style={{ marginTop: 4 }} key={split.txn_date}>
            1:{Number(split.ratio)} split on {formatDate(split.txn_date)} — recorded as a split,
            not a sale.
          </div>
        ))}
        {entry.demerger && (
          <div className="faint" style={{ marginTop: 4, maxWidth: '44ch' }}>
            {entry.demerger.cost_percent}% of this holding's cost moves to{' '}
            {entry.demerger.child} on {formatDate(entry.demerger.txn_date)}.
          </div>
        )}
        {onAddOpening && entry.action === 'SKIP' && (
          <ResolveBlocked
            entry={entry}
            parents={parents}
            onAddOpening={onAddOpening}
            onAddDemerger={onAddDemerger}
            busy={busy}
          />
        )}
      </td>
      <td>
        <Badge tone={action.tone}>{action.text}</Badge>
      </td>
      <td className="align-right">
        <span className="num">{entry.trades || '—'}</span>
        {entry.duplicates > 0 && <div className="faint">{entry.duplicates} on file</div>}
      </td>
      <td className="align-right num">{entry.buys > 0 ? quantity(entry.unitsIn) : '—'}</td>
      <td className="align-right num">{entry.sells > 0 ? quantity(entry.unitsOut) : '—'}</td>
      <td className="align-right num">{entry.invested ? currency(entry.invested) : '—'}</td>
      <td className="faint" style={{ whiteSpace: 'nowrap' }}>
        {periodOf(entry)}
      </td>
      {showSource && <td className="faint">{entry.sources.join(', ') || '—'}</td>}
    </tr>
  );
}

/** One uploaded file, and what the server made of it. */
function FileReading({ detection }) {
  const unsure = detection.needs_choice;
  return (
    <div className="row-card is-static">
      <div className="row-card-top">
        <div style={{ minWidth: 0 }}>
          <div className="row-card-name">{detection.file}</div>
          <div className="row-card-meta">
            {unsure
              ? detection.reason || 'We could not tell which report that file is.'
              : `${detection.broker_label} ${detection.report_label.toLowerCase()}${
                  detection.sheet ? ` · sheet “${detection.sheet}”` : ''
                }`}
          </div>
        </div>
        <Badge tone={unsure ? 'warning' : 'neutral'}>
          {unsure ? 'Not recognised' : `${Math.round(detection.confidence * 100)}% match`}
        </Badge>
      </div>
      {!unsure && (
        <div className="chips" style={{ flexWrap: 'wrap', marginTop: 8 }}>
          {Object.entries(detection.columns || {}).map(([field, header]) => (
            <span className="chip" key={field} aria-disabled="true">
              {FIELD_LABELS[field] || field} ← {header}
            </span>
          ))}
        </div>
      )}
    </div>
  );
}
