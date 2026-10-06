import { useCallback, useState } from 'react';
import { investments as investmentsApi } from '../../api/endpoints';
import { useDebounced, useResource } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { OwnerFilter } from '../users/OwnerFilter';
import { Alert, Button, Card, StatePanel } from '../../components/Ui';
import { Modal } from '../../components/Modal';
import { TextInput } from '../../components/Field';
import { CATEGORY_LABELS, currency, formatDate } from '../../utils/format';

const ERASE_WORD = 'DELETE';

/**
 * Removing records on purpose.
 *
 * Deleting one holding from its own page refuses once money has been realised
 * out of it, because there it is almost always a slip. This is the other
 * intent said out loud, so it does take sold positions and their booked gains
 * - and therefore asks twice, names what it is about to remove, and wants the
 * word typed before it will clear a whole portfolio.
 *
 * Who it can reach is not decided here: the server scopes every sweep to what
 * the caller could already see, and `owner` can only narrow that.
 */
export function DeleteDataPage() {
  const { isAdmin } = useAuth();
  const [owner, setOwner] = useState(null);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [picked, setPicked] = useState([]);
  const [confirming, setConfirming] = useState(null); // 'picked' | 'all'
  const [word, setWord] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);
  const [done, setDone] = useState(null);

  const debouncedSearch = useDebounced(search);
  const load = useCallback(
    (options) =>
      // `status: ''` so closed positions are on the list too - they are records
      // like any other, and this is the page for removing records.
      investmentsApi.list(
        { owner, search: debouncedSearch, status: '', ordering: 'name', page },
        options,
      ),
    [owner, debouncedSearch, page],
  );
  const { data, status, reload } = useResource(load);
  const results = data?.results || [];

  const change = (setter) => (value) => {
    setDone(null);
    setError(null);
    setter(value);
  };

  const chooseOwner = (next) => {
    setOwner(next);
    setPicked([]);
    setPage(1);
    setDone(null);
  };

  // Held as {id, name} rather than ids: a selection survives paging, and the
  // confirmation has to be able to name what it is about to remove.
  const pickedIds = picked.map((row) => row.id);
  const toggle = (row) =>
    setPicked((current) =>
      current.some((item) => item.id === row.id)
        ? current.filter((item) => item.id !== row.id)
        : [...current, { id: row.id, name: row.name }],
    );

  const wholePage = results.length > 0 && results.every((row) => pickedIds.includes(row.id));
  const togglePage = () =>
    setPicked((current) => {
      const onPage = results.map((row) => row.id);
      return wholePage
        ? current.filter((item) => !onPage.includes(item.id))
        : [...current, ...results.filter((row) => !pickedIds.includes(row.id)).map((row) => ({ id: row.id, name: row.name }))];
    });

  const close = () => {
    setConfirming(null);
    setWord('');
  };

  const erase = async () => {
    setPending(true);
    setError(null);
    try {
      const body = confirming === 'all' ? { all: true, confirm: word } : { ids: pickedIds };
      const result = await investmentsApi.erase({ ...body, owner });
      setDone(result);
      setPicked([]);
      setPage(1);
      close();
      reload();
    } catch (caught) {
      setError(caught.message);
    } finally {
      setPending(false);
    }
  };

  // An admin who has named nobody is looking at every portfolio they can see,
  // and a sweep would clear all of them. Say which it is, both times.
  const scopeWords = owner ? 'this portfolio' : isAdmin ? 'every portfolio you can see' : 'your portfolio';

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <p className="faint" style={{ maxWidth: '62ch' }}>
        Take holdings off the books: a few of them, or every one in a portfolio.
      </p>

      <Card>
        <div className="card-head">
          <h2>Choose what to remove</h2>
        </div>

        <Alert tone="warning">
          Deleting a holding removes its trades and any gain already booked against them. There is no
          undo, so export or import what you want to keep first.
        </Alert>

        {isAdmin && (
          <div style={{ marginTop: 12, maxWidth: 260 }}>
            <OwnerFilter
              value={owner}
              onChange={chooseOwner}
              label="Whose data"
              allLabel="Everyone you can see"
            />
          </div>
        )}

        {done && (
          <Alert tone="success">
            Deleted {done.investments} {done.investments === 1 ? 'holding' : 'holdings'} and{' '}
            {done.transactions} {done.transactions === 1 ? 'trade' : 'trades'}.
          </Alert>
        )}
        {error && <Alert>{error}</Alert>}

        <div className="field" style={{ marginTop: 12 }}>
          <label htmlFor="delete-search">Find a holding</label>
          <input
            id="delete-search"
            className="control"
            type="search"
            value={search}
            placeholder="Search by name or symbol"
            onChange={(event) => {
              setPage(1);
              change(setSearch)(event.target.value);
            }}
          />
        </div>

        {status === 'loading' && !data && <p className="faint">Loading…</p>}

        {status === 'success' && results.length === 0 ? (
          <StatePanel
            title={debouncedSearch ? 'No matches' : 'Nothing to delete'}
            message={debouncedSearch ? 'Try a different search.' : 'There are no holdings here.'}
          />
        ) : (
          <div className="stack-sm" style={{ marginTop: 12 }}>
            {results.length > 0 && (
              <label className="row" style={{ gap: 10, alignItems: 'center' }}>
                <input type="checkbox" checked={wholePage} onChange={togglePage} />
                <span className="faint">
                  Select the {results.length} shown
                  {picked.length > 0 && ` · ${picked.length} selected in all`}
                </span>
              </label>
            )}

            <div className="rows">
              {results.map((row) => (
                <label className="row-card is-static" key={row.id} style={{ display: 'flex', gap: 12 }}>
                  <input
                    type="checkbox"
                    checked={pickedIds.includes(row.id)}
                    onChange={() => toggle(row)}
                    aria-label={`Select ${row.name}`}
                  />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="row-card-name">{row.name}</div>
                    <div className="row-card-meta">
                      {CATEGORY_LABELS[row.category] || row.category} · opened{' '}
                      {formatDate(row.opened_on)}
                      {row.status !== 'ACTIVE' ? ' · closed' : ''}
                    </div>
                  </div>
                  <div className="num">{currency(row.metrics?.current_value || 0)}</div>
                </label>
              ))}
            </div>

            {(data?.next || data?.previous) && (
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
          </div>
        )}

        <div className="row" style={{ gap: 10, flexWrap: 'wrap', marginTop: 16 }}>
          <Button
            variant="danger"
            disabled={picked.length === 0}
            onClick={() => setConfirming('picked')}
          >
            {picked.length ? `Delete ${picked.length} selected` : 'Delete selected'}
          </Button>
        </div>

        <div className="danger-zone">
          <p className="faint" style={{ marginBottom: 8 }}>
            Or clear the lot in one go, closed and sold positions included.
          </p>
          <Button variant="danger" onClick={() => setConfirming('all')}>
            Erase {scopeWords}
          </Button>
        </div>

        <Modal
          open={confirming !== null}
          title={
            confirming === 'all'
              ? `Erase ${scopeWords}?`
              : `Delete ${picked.length} ${picked.length === 1 ? 'holding' : 'holdings'}?`
          }
          description="Their trades and any booked gains go too. This cannot be undone."
          onClose={close}
          footer={
            <>
              <Button variant="secondary" onClick={close}>
                Cancel
              </Button>
              <Button
                variant="danger"
                loading={pending}
                disabled={confirming === 'all' && word.trim().toUpperCase() !== ERASE_WORD}
                onClick={erase}
              >
                {confirming === 'all' ? 'Erase everything' : 'Delete'}
              </Button>
            </>
          }
        >
          {confirming === 'all' ? (
            <TextInput
              label={`Type ${ERASE_WORD} to confirm`}
              value={word}
              autoComplete="off"
              onChange={(event) => setWord(event.target.value)}
              hint="Every holding here, closed ones included."
            />
          ) : (
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {picked.slice(0, 10).map((row) => (
                <li key={row.id}>{row.name}</li>
              ))}
              {picked.length > 10 && <li className="faint">and {picked.length - 10} more.</li>}
            </ul>
          )}
        </Modal>
      </Card>
    </div>
  );
}
