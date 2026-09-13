import { useCallback, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { marketPrices as marketPricesApi } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { Alert, Button, Card, Skeleton, StatePanel } from '../../components/Ui';
import { DateInput, NumberInput, SelectInput } from '../../components/Field';
import { SearchIcon } from '../../components/Icons';
import { currency, formatDate, percent, today, toneOf } from '../../utils/format';
import {
  RATE_BASIS_OPTIONS,
  basisWord,
  defaultRateBasis,
  perUnitRate,
  toQuoted,
} from './commodityRate';

/**
 * Today's rates, one per market.
 *
 * A gram of gold is worth a gram of gold, so a portfolio with four gold
 * holdings has *one* gold rate. This is the page for typing what the board
 * says: one date for the lot, one field per market, one save. The server fans
 * each rate out across every holding priced off it, scaling by purity.
 *
 * Listed instruments are here too but folded away, because they are normally
 * fetched live — typing a share price by hand is the exception, not the habit.
 */
export function MarketRatesPage() {
  const load = useCallback((options) => marketPricesApi.list(options), []);
  const { data, status, error, reload } = useResource(load);

  const [asOf, setAsOf] = useState(today());
  const [drafts, setDrafts] = useState({});
  const [showMarkets, setShowMarkets] = useState(false);
  const [query, setQuery] = useState('');
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState(null);

  const groups = data?.groups || [];

  // The rate already in force, in the basis this market is usually quoted in.
  // Drafts sit on top as an override, so a row the user has not touched keeps
  // following the server rather than freezing at first render.
  const baseline = useMemo(() => {
    const out = {};
    groups.forEach((group) => {
      const basis =
        group.kind === 'METAL'
          ? defaultRateBasis({ form: 'PHYSICAL', metal: group.metal })
          : '1';
      out[group.key] = { basis, value: toQuoted(group.reference, basis) };
    });
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  const rowOf = (key) => drafts[key] || baseline[key] || { basis: '1', value: '' };
  const setRow = (key, patch) => {
    setResult(null);
    setDrafts((current) => ({ ...current, [key]: { ...rowOf(key), ...patch } }));
  };

  /** A row counts as changed when its per-gram figure differs from what is stored. */
  const isChanged = (group) => {
    const per = perUnitRate(rowOf(group.key).value, rowOf(group.key).basis);
    if (!per) return false;
    return !group.reference || Number(per) !== Number(group.reference);
  };
  const changed = groups.filter(isChanged);

  const save = async () => {
    setResult(null);
    setSaving(true);
    const applied = [];
    const failed = [];
    // One request per market. Sequential, so a failure names the market it
    // belongs to instead of arriving as one anonymous rejection.
    for (const group of changed) {
      const row = rowOf(group.key);
      try {
        const response = await marketPricesApi.set(
          group.key,
          perUnitRate(row.value, row.basis),
          asOf,
        );
        applied.push(response);
      } catch (caught) {
        failed.push({ name: group.name, message: caught.message });
      }
    }
    setSaving(false);
    setResult({ applied, failed });
    setDrafts({});
    reload();
  };

  // Every market is already in hand, so filtering here beats a round trip. Matches the
  // market's own name and the holdings priced off it, so "chain" finds Gold.
  const needle = query.trim().toLowerCase();
  const shown = needle
    ? groups.filter((group) =>
        [group.name, group.label, group.key, ...(group.names || [])]
          .join(' ')
          .toLowerCase()
          .includes(needle),
      )
    : groups;
  const metals = shown.filter((group) => group.kind === 'METAL');
  const markets = shown.filter((group) => group.kind !== 'METAL');
  // A search is itself a request to see what matched, folded away or not.
  const marketsOpen = showMarkets || Boolean(needle);

  if (status === 'loading' && !data) {
    return (
      <div className="stack" style={{ paddingTop: 16 }}>
        <Skeleton count={3} height={110} />
      </div>
    );
  }
  if (status === 'error') {
    return (
      <div style={{ paddingTop: 16 }}>
        <StatePanel
          state="error"
          title="We couldn't load your market rates"
          message={error?.message}
          retry={reload}
        />
      </div>
    );
  }

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <p className="faint" style={{ maxWidth: '58ch' }}>
        Enter a rate once and it applies to every holding priced off that market — each scaled
        by its own purity. Listed shares, funds and ETFs are usually better fetched live from{' '}
        <Link to="/investments">Investments</Link>.
      </p>

      {result?.applied?.length > 0 && (
        <Alert tone="success">
          {result.applied.map((row) => row.detail).join(' ')}
        </Alert>
      )}
      {result?.failed?.length > 0 && (
        <Alert tone="warning">
          {result.failed.map((row) => `${row.name} — ${row.message}`).join('; ')}
        </Alert>
      )}
      {result && !result.applied.length && !result.failed.length && (
        <Alert tone="info">Nothing had changed, so nothing was saved.</Alert>
      )}

      {groups.length === 0 ? (
        <StatePanel
          title="No rates to set yet"
          message="Add a holding with a metal, a symbol or a scheme and its market will appear here."
        />
      ) : (
        <>
          <Card className="card-tight">
            <DateInput
              label="Rates as of"
              max={today()}
              value={asOf}
              onChange={(event) => setAsOf(event.target.value)}
              hint="One date for every rate below. Re-marking a date replaces it."
            />
          </Card>

          <div className="prefix-wrap">
            <SearchIcon className="prefix" style={{ width: 17, height: 17 }} />
            <input
              className="control"
              type="search"
              placeholder="Search by share, fund, metal or holding name"
              aria-label="Search rates"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </div>

          {metals.length > 0 && (
            <div className="stack-sm">
              <h2 style={{ fontSize: 15, fontWeight: 640 }}>Metals</h2>
              {metals.map((group) => (
                <RateRow
                  key={group.key}
                  group={group}
                  row={rowOf(group.key)}
                  changed={isChanged(group)}
                  onChange={(patch) => setRow(group.key, patch)}
                />
              ))}
            </div>
          )}

          {markets.length > 0 && (
            <div className="stack-sm">
              <div className="row-between">
                <h2 style={{ fontSize: 15, fontWeight: 640 }}>Shares, funds and ETFs</h2>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setShowMarkets((value) => !value)}
                >
                  {marketsOpen ? 'Hide' : `Show ${markets.length}`}
                </Button>
              </div>
              {marketsOpen &&
                markets.map((group) => (
                  <RateRow
                    key={group.key}
                    group={group}
                    row={rowOf(group.key)}
                    changed={isChanged(group)}
                    onChange={(patch) => setRow(group.key, patch)}
                  />
                ))}
            </div>
          )}

          {needle && !metals.length && !markets.length && (
            <StatePanel
              title="No matches"
              message={`Nothing here is called "${query.trim()}". Try a different search.`}
            />
          )}

          <div className="sticky-actions">
            <Button
              className="btn-block"
              onClick={save}
              loading={saving}
              disabled={!changed.length}
            >
              {saving
                ? 'Applying…'
                : changed.length
                  ? `Save ${changed.length} ${changed.length === 1 ? 'rate' : 'rates'}`
                  : 'No changes to save'}
            </Button>
          </div>
        </>
      )}
    </div>
  );
}

/** One market: what it is worth now, and what you are about to say it is worth. */
function RateRow({ group, row, changed, onChange }) {
  const isMetal = group.kind === 'METAL';
  const perGram = perUnitRate(row.value, row.basis);
  // Against the rate on file, so a mistyped digit shows up as an absurd jump.
  const move =
    changed && group.reference && perGram
      ? ((Number(perGram) - Number(group.reference)) / Number(group.reference)) * 100
      : null;

  return (
    <Card className="card-tight">
      <div className="row-between" style={{ gap: 12, alignItems: 'flex-start', flexWrap: 'wrap' }}>
        <div style={{ minWidth: 0, flex: '1 1 200px' }}>
          <div className="row" style={{ gap: 8, alignItems: 'baseline' }}>
            <strong style={{ fontSize: 14.5 }}>{group.name}</strong>
            {changed && <span className="badge badge-accent">Changed</span>}
          </div>
          <div className="faint" style={{ marginTop: 2 }}>
            {group.holdings} {group.holdings === 1 ? 'holding' : 'holdings'}
            {group.reference ? (
              <>
                {' · now '}
                <span className="num">{currency(group.reference, { paise: true })}</span> per{' '}
                {isMetal ? 'gram' : 'unit'}
                {group.as_of ? ` · marked ${formatDate(group.as_of)}` : ''}
              </>
            ) : (
              ' · no rate on file'
            )}
          </div>
          <div className="faint" style={{ marginTop: 2 }}>
            {group.names.slice(0, 3).join(', ')}
            {group.names.length > 3 && ` +${group.names.length - 3} more`}
          </div>
        </div>

        <div
          className="row"
          style={{ gap: 10, alignItems: 'flex-start', flex: '0 1 340px' }}
        >
          <div style={{ flex: '1 1 150px' }}>
            <NumberInput
              label="New rate"
              prefix="₹"
              decimals={isMetal ? 2 : 4}
              value={row.value}
              onChange={(event) => onChange({ value: event.target.value })}
              hint={
                isMetal && row.basis !== '1' && perGram
                  ? `${currency(perGram, { paise: true })} per gram`
                  : undefined
              }
            />
          </div>
          {isMetal && (
            <div style={{ flex: '1 1 140px' }}>
              <SelectInput
                label="Quoted"
                options={RATE_BASIS_OPTIONS}
                value={row.basis}
                // Keep the per-gram figure, restate it in the new lot size, so
                // switching the unit is not also a silent change of price.
                onChange={(event) =>
                  onChange({
                    basis: event.target.value,
                    value: toQuoted(perGram || group.reference, event.target.value),
                  })
                }
              />
            </div>
          )}
        </div>
      </div>

      {move !== null && (
        <div className="faint" style={{ marginTop: 6 }}>
          <span className={`num tone-${toneOf(move)}`}>{percent(move)}</span> against the rate on
          file — {basisWord(row.basis)}
        </div>
      )}
    </Card>
  );
}
