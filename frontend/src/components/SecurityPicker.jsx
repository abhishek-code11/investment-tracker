import { useEffect, useId, useRef, useState } from 'react';
import { securities as securitiesApi } from '../api/endpoints';
import { useDebounced } from '../hooks/useResource';
import { SearchIcon } from './Icons';

/**
 * Find a listed company by name, symbol or ISIN.
 *
 * Type "infosys", not "INFY" — the exchange's own listing is mirrored in our
 * database, so this is one indexed query rather than an outbound call per
 * keystroke. Picking a result records the symbol the price provider needs and
 * the ISIN, which is the identifier that survives a ticker rename.
 *
 * Free text is still accepted: a very recent listing may not be in the file yet.
 */
export function SecurityPicker({
  label = 'Company',
  value,
  onSelect,
  error,
  required,
  hint,
  kind = 'EQUITY',
  placeholder = 'Search by company name, symbol or ISIN',
}) {
  const id = useId();
  const [query, setQuery] = useState(value || '');
  const [results, setResults] = useState([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [searching, setSearching] = useState(false);
  const [touched, setTouched] = useState(false);
  const boxRef = useRef(null);

  const debounced = useDebounced(query, 250);

  useEffect(() => {
    // Only search once the user has actually typed something themselves.
    if (!touched || debounced.trim().length < 2) {
      setResults([]);
      return undefined;
    }
    let cancelled = false;
    setSearching(true);
    securitiesApi
      .search(debounced.trim(), kind)
      .then((rows) => {
        if (cancelled) return;
        setResults(rows);
        setActive(rows.length ? 0 : -1);
        setOpen(true);
      })
      .catch(() => {
        if (!cancelled) setResults([]);
      })
      .finally(() => {
        if (!cancelled) setSearching(false);
      });
    return () => {
      cancelled = true;
    };
  }, [debounced, touched, kind]);

  useEffect(() => {
    const onOutside = (event) => {
      if (boxRef.current && !boxRef.current.contains(event.target)) setOpen(false);
    };
    document.addEventListener('mousedown', onOutside);
    return () => document.removeEventListener('mousedown', onOutside);
  }, []);

  const choose = (security) => {
    setQuery(security.symbol);
    setOpen(false);
    setTouched(false); // a selection is not a new search
    onSelect(security);
  };

  const onKeyDown = (event) => {
    if (!open || !results.length) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActive((index) => (index + 1) % results.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActive((index) => (index - 1 + results.length) % results.length);
    } else if (event.key === 'Enter' && active >= 0) {
      event.preventDefault();
      choose(results[active]);
    } else if (event.key === 'Escape') {
      setOpen(false);
    }
  };

  const noMatches = open && touched && !searching && debounced.trim().length >= 2 && !results.length;

  return (
    <div className="field" ref={boxRef}>
      <label htmlFor={id}>
        {label}
        {required && <span className="req" aria-hidden="true">*</span>}
        {required && <span className="visually-hidden"> (required)</span>}
      </label>

      <div className="prefix-wrap">
        <SearchIcon className="prefix" style={{ width: 16, height: 16 }} />
        <input
          id={id}
          className="control"
          style={{ paddingLeft: 34 }}
          type="text"
          role="combobox"
          aria-expanded={open}
          aria-controls={`${id}-list`}
          aria-autocomplete="list"
          autoComplete="off"
          placeholder={placeholder}
          value={query}
          aria-invalid={error ? 'true' : undefined}
          aria-describedby={error ? `${id}-error` : undefined}
          onChange={(event) => {
            setQuery(event.target.value);
            setTouched(true);
            onSelect({ symbol: event.target.value.toUpperCase(), name: '', isin: '', free: true });
          }}
          onFocus={() => results.length && setOpen(true)}
          onKeyDown={onKeyDown}
        />
      </div>

      {open && results.length > 0 && (
        <ul className="picker-list" id={`${id}-list`} role="listbox">
          {results.map((security, index) => (
            <li key={security.id} role="option" aria-selected={index === active}>
              <button
                type="button"
                className={`picker-option${index === active ? ' is-active' : ''}`}
                onMouseEnter={() => setActive(index)}
                onClick={() => choose(security)}
              >
                <span className="picker-name">{security.name}</span>
                <span className="picker-meta">
                  {security.kind === 'MF_SCHEME'
                    ? `Scheme ${security.symbol}`
                    : `${security.symbol}${security.exchange ? ` · ${security.exchange}` : ''}`}
                  {security.isin ? ` · ${security.isin}` : ''}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {searching && <span className="field-hint">Searching…</span>}
      {noMatches && (
        <span className="field-hint">
          No match found — you can still type it in yourself.
        </span>
      )}
      {hint && !searching && !noMatches && <span className="field-hint">{hint}</span>}
      {error && (
        <span className="field-error" id={`${id}-error`} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}
