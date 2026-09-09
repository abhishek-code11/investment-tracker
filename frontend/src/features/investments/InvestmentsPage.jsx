import { useCallback, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { investments as investmentsApi } from '../../api/endpoints';
import { useDebounced, useResource } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { FamilyFilter, OwnerFilter } from '../users/OwnerFilter';
import { Button, Skeleton, StatePanel } from '../../components/Ui';
import { PlusIcon, SearchIcon } from '../../components/Icons';
import { InvestmentRow, InvestmentTableRow } from './InvestmentRow';
import { RefreshPricesButton } from './RefreshPricesButton';

const CATEGORY_FILTERS = [
  { value: '', label: 'All' },
  { value: 'STOCK', label: 'Stocks' },
  { value: 'MUTUAL_FUND', label: 'Mutual funds' },
  { value: 'FIXED_DEPOSIT', label: 'FDs' },
  { value: 'GOLD', label: 'Commodities' },
];

const STATUS_FILTERS = [
  { value: 'OPEN', label: 'Active' },
  { value: 'CLOSED', label: 'Closed' },
  { value: '', label: 'All' },
];

const SORTS = [
  { value: '-opened_on', label: 'Newest first' },
  { value: 'opened_on', label: 'Oldest first' },
  { value: 'name', label: 'Name A–Z' },
  { value: 'category', label: 'Category' },
];

export function InvestmentsPage() {
  const navigate = useNavigate();
  const { isAdmin } = useAuth();
  // Deep links from the family report and the users page arrive as ?owner=<id>.
  const [searchParams] = useSearchParams();

  const [category, setCategory] = useState('');
  const [statusFilter, setStatusFilter] = useState('OPEN');
  const [ordering, setOrdering] = useState('-opened_on');
  const [owner, setOwner] = useState(searchParams.get('owner'));
  const [family, setFamily] = useState(searchParams.get('family'));

  // Clearing the owner matters here: one left over from the previous family
  // would filter the list down to nothing with no obvious reason why.
  const changeFamily = (next) => {
    setFamily(next);
    setOwner(null);
  };
  const [search, setSearch] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [showDates, setShowDates] = useState(false);
  const [page, setPage] = useState(1);

  const debouncedSearch = useDebounced(search);

  const load = useCallback(
    (options) =>
      investmentsApi.list(
        {
          category,
          status: statusFilter,
          ordering,
          owner,
          family,
          search: debouncedSearch,
          date_from: dateFrom,
          date_to: dateTo,
          page,
        },
        options,
      ),
    [category, statusFilter, ordering, owner, debouncedSearch, dateFrom, dateTo, page],
  );

  const { data, status, error, reload } = useResource(load);
  const results = data?.results || [];
  const hasPriceableHoldings = results.some(
    (row) => row.status === 'ACTIVE' && row.metrics.price_source_available,
  );
  const resetPage = (setter) => (value) => {
    setPage(1);
    setter(value);
  };

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <div className="row-between">
        <span className="faint">
          {data ? `${data.count} ${data.count === 1 ? 'investment' : 'investments'}` : ' '}
        </span>
        <Button size="sm" onClick={() => navigate('/investments/new')}>
          <PlusIcon style={{ width: 16, height: 16 }} />
          Add
        </Button>
      </div>

      {/* Shown only when something on screen can actually be priced. */}
      {hasPriceableHoldings && (
        <RefreshPricesButton
          params={{ category, owner, search: debouncedSearch }}
          onRefreshed={reload}
        />
      )}
      {results.length > 0 && (
        <span className="faint">
          Prices you keep by hand live on <Link to="/market-rates">Market rates</Link> — one rate
          per market, applied across every holding on it.
        </span>
      )}


      <div className="stack-sm">
        <div className="prefix-wrap">
          <SearchIcon className="prefix" style={{ width: 17, height: 17 }} />
          <input
            className="control"
            type="search"
            placeholder="Search by name, symbol or bank"
            aria-label="Search investments"
            value={search}
            onChange={(event) => resetPage(setSearch)(event.target.value)}
          />
        </div>

        <div className="chips" role="group" aria-label="Filter by category">
          {CATEGORY_FILTERS.map((option) => (
            <button
              key={option.value}
              type="button"
              className="chip"
              aria-pressed={category === option.value}
              onClick={() => resetPage(setCategory)(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>

        <div className="chips" role="group" aria-label="Filter by status">
          {STATUS_FILTERS.map((option) => (
            <button
              key={option.label}
              type="button"
              className="chip"
              aria-pressed={statusFilter === option.value}
              onClick={() => resetPage(setStatusFilter)(option.value)}
            >
              {option.label}
            </button>
          ))}
          <button
            type="button"
            className="chip"
            aria-pressed={showDates}
            onClick={() => setShowDates((value) => !value)}
          >
            Dates
          </button>
        </div>

        {showDates && (
          <div className="grid-2">
            <label className="field">
              <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>Invested from</span>
              <input
                className="control"
                type="date"
                value={dateFrom}
                onChange={(event) => resetPage(setDateFrom)(event.target.value)}
              />
            </label>
            <label className="field">
              <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>Invested to</span>
              <input
                className="control"
                type="date"
                value={dateTo}
                onChange={(event) => resetPage(setDateTo)(event.target.value)}
              />
            </label>
          </div>
        )}

        <div className="row" style={{ gap: 10 }}>
          <label className="field" style={{ flex: 1 }}>
            <span className="visually-hidden">Sort by</span>
            <select
              className="control"
              value={ordering}
              onChange={(event) => resetPage(setOrdering)(event.target.value)}
            >
              {SORTS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </label>
          {isAdmin && (
            <>
              <FamilyFilter value={family} onChange={resetPage(changeFamily)} />
              <OwnerFilter value={owner} onChange={resetPage(setOwner)} family={family} />
            </>
          )}
        </div>
      </div>

      {status === 'loading' && !data && <Skeleton count={4} height={96} />}

      {status === 'error' && (
        <StatePanel
          state="error"
          title="We couldn't load your investments"
          message={error?.message}
          retry={reload}
        />
      )}

      {status === 'success' && results.length === 0 && (
        <StatePanel
          title={debouncedSearch || category || dateFrom ? 'No matches' : 'No investments yet'}
          message={
            debouncedSearch || category || dateFrom
              ? 'Try a different search or clear the filters.'
              : 'Add your first investment to start tracking returns.'
          }
          action={
            !debouncedSearch &&
            !category && (
              <Button onClick={() => navigate('/investments/new')}>
                <PlusIcon style={{ width: 17, height: 17 }} />
                Add investment
              </Button>
            )
          }
        />
      )}

      {results.length > 0 && (
        <>
          {/* Phones: cards. Wide screens: a table, where it earns its density. */}
          <div className="rows rows-mobile">
            {results.map((investment) => (
              <InvestmentRow
                key={investment.id}
                investment={investment}
                showOwner={isAdmin && !owner}
                onOpen={() => navigate(`/investments/${investment.id}`)}
              />
            ))}
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Investment</th>
                  {isAdmin && !owner && <th>Owner</th>}
                  <th className="align-right">Invested</th>
                  <th className="align-right">Current value</th>
                  <th className="align-right">Gain / loss</th>
                  <th className="align-right">Return</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {results.map((investment) => (
                  <InvestmentTableRow
                    key={investment.id}
                    investment={investment}
                    showOwner={isAdmin && !owner}
                    onOpen={() => navigate(`/investments/${investment.id}`)}
                  />
                ))}
              </tbody>
            </table>
          </div>

          {(data.next || data.previous) && (
            <div className="row-between">
              <Button
                variant="secondary"
                size="sm"
                disabled={!data.previous}
                onClick={() => setPage((value) => Math.max(1, value - 1))}
              >
                Previous
              </Button>
              <span className="faint">Page {page}</span>
              <Button
                variant="secondary"
                size="sm"
                disabled={!data.next}
                onClick={() => setPage((value) => value + 1)}
              >
                Next
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
