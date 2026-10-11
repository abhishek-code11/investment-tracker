import { useCallback, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { investments as investmentsApi } from '../../api/endpoints';
import { useDebounced, useResource } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { FamilyFilter, OwnerFilter } from '../users/OwnerFilter';
import { Button, Delta, Skeleton, Stat, StatePanel } from '../../components/Ui';
import { currency, percent, signedCurrency, toneOf } from '../../utils/format';
import { PlusIcon, SearchIcon } from '../../components/Icons';
import { InvestmentRow, InvestmentTableRow } from './InvestmentRow';
import { RefreshPricesButton } from './RefreshPricesButton';
import { SalesList } from './SalesList';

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

// 'All' is the server's cap (InvestmentPagination.max_page_size).
const PAGE_SIZES = [
  { value: 25, label: '25' },
  { value: 50, label: '50' },
  { value: 100, label: '100' },
  { value: 1000, label: 'All' },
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
  const [pageSize, setPageSize] = useState(25);

  const debouncedSearch = useDebounced(search);

  // "Closed" lists sales, not holdings: a partial sale leaves its holding
  // active, so a list of exited holdings would never show it.
  const showSales = statusFilter === 'CLOSED';

  const load = useCallback(
    (options) =>
      (showSales ? investmentsApi.sales : investmentsApi.list)(
        {
          category,
          status: showSales ? '' : statusFilter,
          ordering,
          owner,
          family,
          search: debouncedSearch,
          date_from: dateFrom,
          date_to: dateTo,
          page,
          page_size: pageSize,
        },
        options,
      ),
    [showSales, category, statusFilter, ordering, owner, family, debouncedSearch, dateFrom, dateTo, page, pageSize],
  );

  const { data, status, error, reload } = useResource(load);
  // A response from the other view, still on screen while the new one loads.
  const isSales = Boolean(data?.totals && 'proceeds' in data.totals);
  const results = isSales === showSales ? data?.results || [] : [];
  const totals = data?.totals;
  const pageTotals = data?.page_totals;
  const valueLabel = statusFilter === 'OPEN' ? 'Current value' : 'Value / proceeds';
  const pages = data ? Math.max(1, Math.ceil(data.count / pageSize)) : 1;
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
          {data && isSales === showSales
            ? `${data.count} ${showSales ? (data.count === 1 ? 'sale' : 'sales') : data.count === 1 ? 'investment' : 'investments'}`
            : ' '}
        </span>
        <label className="row faint" style={{ gap: 6, marginLeft: 'auto', marginRight: 10 }}>
          Show
          <select
            className="control"
            style={{ width: 'auto', minHeight: 32, padding: '2px 28px 2px 10px' }}
            aria-label="Investments per page"
            value={pageSize}
            onChange={(event) => resetPage(setPageSize)(Number(event.target.value))}
          >
            {PAGE_SIZES.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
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
          Prices you keep by hand live on <Link to="/market-rates">Market rates</Link>: one rate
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
              <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>{showSales ? 'Sold from' : 'Invested from'}</span>
              <input
                className="control"
                type="date"
                value={dateFrom}
                onChange={(event) => resetPage(setDateFrom)(event.target.value)}
              />
            </label>
            <label className="field">
              <span style={{ fontSize: 13, color: 'var(--text-muted)' }}>{showSales ? 'Sold to' : 'Invested to'}</span>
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

      {status === 'success' && results.length === 0 && showSales && (
        <StatePanel
          title={debouncedSearch || category || dateFrom ? 'No matches' : 'Nothing sold yet'}
          message="Every sale shows here, including part-sales of holdings you still own."
        />
      )}

      {status === 'success' && results.length === 0 && !showSales && (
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

      {results.length > 0 && showSales && (
        <SalesList
          data={data}
          showOwner={isAdmin && !owner}
          onOpen={(id) => navigate(`/investments/${id}`)}
        />
      )}

      {results.length > 0 && !showSales && (
        <>
          {/* The rows on screen, so the figures follow the page size; and when
              the filters match more than fit, the whole selection beneath. */}
          {pageTotals && (
            <div className="stack-sm">
              <span className="faint">
                {pageTotals.count < data.count
                  ? `Showing ${pageTotals.count} of ${data.count}`
                  : `All ${data.count}`}{' '}
                {data.count === 1 ? 'investment' : 'investments'}
              </span>
              <div className="stat-grid stat-grid-4" aria-label="Totals for the investments shown">
                <Stat label="Invested" value={currency(pageTotals.invested_shown)} />
                <Stat label={valueLabel} value={currency(pageTotals.value_shown)} />
                <Stat
                  label={Number(pageTotals.gain_shown) < 0 ? 'Loss' : 'Gain'}
                  value={signedCurrency(pageTotals.gain_shown)}
                  tone={toneOf(pageTotals.gain_shown)}
                />
                <Stat
                  label="Return"
                  value={percent(pageTotals.return_pct_shown)}
                  tone={toneOf(pageTotals.gain_shown)}
                />
              </div>
              {pageTotals.count < data.count && (
                <span className="faint">
                  All {data.count} matching the filters: {currency(totals.invested_shown)} invested ·{' '}
                  {valueLabel.toLowerCase()} {currency(totals.value_shown)} ·{' '}
                  {Number(totals.gain_shown) < 0 ? 'loss' : 'gain'}{' '}
                  <span className={`num tone-${toneOf(totals.gain_shown)}`}>
                    {signedCurrency(totals.gain_shown)} ({percent(totals.return_pct_shown)})
                  </span>
                </span>
              )}
              {Number(totals.booked_on_held) !== 0 && (
                <span className="faint">
                  Not in the gain above: <Delta amount={totals.booked_on_held} /> already booked by
                  part-selling holdings still held. Each sale is listed under Closed.
                </span>
              )}
            </div>
          )}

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
        </>
      )}

      {results.length > 0 && (data.next || data.previous) && (
        <div className="row-between">
          <Button
            variant="secondary"
            size="sm"
            disabled={!data.previous}
            onClick={() => setPage((value) => Math.max(1, value - 1))}
          >
            Previous
          </Button>
          <span className="faint">
            Page {page} of {pages}
          </span>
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
    </div>
  );
}
