import { useState } from 'react';
import { ipos as iposApi } from '../../api/endpoints';
import { useSubmit } from '../../hooks/useResource';
import { Badge, Button, Card, StatePanel } from '../../components/Ui';
import { currency, formatDate, percent } from '../../utils/format';

/**
 * IPOs open for application on a day with a GMP above the server's bar.
 * Fetched only on demand, so the dashboard never waits on a third-party site.
 * "Show all" lists every row read and why it was left out, so the result can
 * be checked against the site line by line.
 */
export function IpoGmpCard() {
  const [result, setResult] = useState(null);
  // empty = today, as the server reckons it
  const [day, setDay] = useState('');
  const { submit, pending, error } = useSubmit(iposApi.gmp);

  const check = () => submit(day ? { date: day } : {}).then(setResult, () => setResult(null));
  const bar = result ? `${Number(result.min_gmp_pct)}%` : '20%';

  return (
    <Card>
      <div className="card-head">
        <h2>Open IPOs · GMP above {bar}</h2>
      </div>
      <div className="row" style={{ gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 12 }}>
        <input
          className="control"
          type="date"
          aria-label="Open on (leave empty for today)"
          value={day}
          onChange={(event) => setDay(event.target.value)}
          style={{ width: 'auto' }}
        />
        <Button size="sm" variant="secondary" loading={pending} onClick={check}>
          {pending ? 'Checking…' : result ? 'Refresh' : 'Check IPOs'}
        </Button>
      </div>

      {error && <StatePanel state="error" title="Couldn't read the GMP table" message={error} retry={check} />}

      {!error && result && result.ipos.length === 0 && (
        <StatePanel
          title="Nothing to apply for"
          message={`Read ${result.total} IPOs. None open on ${formatDate(result.as_of)} has GMP above ${bar}.`}
        />
      )}

      {!error && result && result.ipos.length > 0 && (
        <div className="rows">
          {result.ipos.map((row) => (
            <a key={row.url} href={row.url} target="_blank" rel="noopener noreferrer" className="row-card" style={{ display: 'block' }}>
              <div className="row-card-top">
                <div style={{ minWidth: 0 }}>
                  <div className="row-card-name legend-name">{row.name}</div>
                  <div className="row-card-meta">
                    {row.price ? `${currency(row.price)} × ${row.lot ?? '-'}` : 'Price not set'} · Closes{' '}
                    {formatDate(row.close_on)}
                  </div>
                </div>
                <Badge tone={row.segment === 'SME' ? 'warning' : 'accent'}>{row.segment}</Badge>
              </div>
              <div className="row-card-bottom">
                <span className="muted">GMP</span>
                <span className="num" style={{ fontWeight: 600 }}>{percent(row.gmp_pct)}</span>
              </div>
            </a>
          ))}
        </div>
      )}

      {!error && result && (
        <details style={{ marginTop: 12 }}>
          <summary className="muted">Show all {result.total} IPOs read from InvestorGain</summary>
          <div style={{ marginTop: 8, overflowX: 'auto' }}>
            <table style={{ width: '100%' }}>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>GMP</th>
                  <th>Open – Close</th>
                  <th>Result</th>
                </tr>
              </thead>
              <tbody>
                {result.rows.map((row) => (
                  <tr key={row.url + row.name}>
                    <td>
                      {row.name} <span className="faint">{row.segment}</span>
                    </td>
                    <td className="num">{row.gmp_pct === null ? '-' : `${row.gmp_pct}%`}</td>
                    <td className="num">
                      {row.open_on ? `${formatDate(row.open_on)} – ${formatDate(row.close_on)}` : '-'}
                    </td>
                    <td>{row.reason ? <span className="muted">{row.reason}</span> : <Badge tone="positive">Shown</Badge>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}

      {result && (
        <p className="faint" style={{ marginTop: 8 }}>
          Checked for {formatDate(result.as_of)} ·{' '}
          <a href={result.source} target="_blank" rel="noopener noreferrer">
            InvestorGain
          </a>
          . GMP is an unofficial indicator.
        </p>
      )}
    </Card>
  );
}
