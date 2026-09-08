import { useState } from 'react';
import { investments as investmentsApi } from '../../api/endpoints';
import { useSubmit } from '../../hooks/useResource';
import { Alert, Badge, Button, Card } from '../../components/Ui';
import { currency, formatDate, quantity as formatQuantity, toNumber } from '../../utils/format';

/**
 * The SIP schedule, and a way to record the instalments it says are due.
 *
 * Instalments are never posted on their own. A mandate can bounce, be paused or
 * be stopped, and an app that invented transactions would quietly corrupt the
 * returns it exists to report. So they are proposed, priced at the NAV of each
 * instalment's own date, and recorded when you say so.
 */
export function SipCard({ investment, onPosted }) {
  const { sip } = investment;
  const [preview, setPreview] = useState(null);
  const [error, setError] = useState(null);

  const fetchDue = useSubmit(() => investmentsApi.sipDue(investment.id));
  const post = useSubmit(() => investmentsApi.sipPost(investment.id));

  if (!sip) return null;

  const isActive = investment.status === 'ACTIVE';

  const review = async () => {
    setError(null);
    try {
      setPreview(await fetchDue.submit());
    } catch (caught) {
      setError(caught.message);
    }
  };

  const confirm = async () => {
    setError(null);
    try {
      const updated = await post.submit();
      setPreview(null);
      onPosted(updated);
    } catch (caught) {
      setError(caught.message);
    }
  };

  return (
    <Card>
      <div className="card-head">
        <h2>SIP</h2>
        <Badge tone={sip.pending_count > 0 ? 'warning' : 'accent'}>{sip.frequency_display}</Badge>
      </div>

      <dl>
        <div className="kv">
          <dt>Instalment</dt>
          <dd className="num">{sip.amount ? currency(sip.amount) : 'Not set'}</dd>
        </div>
        <div className="kv">
          <dt>Started</dt>
          <dd className="num">{formatDate(sip.started_on)}</dd>
        </div>
        <div className="kv">
          <dt>{sip.ends_on ? 'Ends' : 'Running'}</dt>
          <dd className="num">{sip.ends_on ? formatDate(sip.ends_on) : 'Ongoing'}</dd>
        </div>
        <div className="kv">
          <dt>Instalments recorded</dt>
          <dd className="num">{sip.instalments_posted}</dd>
        </div>
        {sip.next_due_on && (
          <div className="kv">
            <dt>Next due</dt>
            <dd className="num">{formatDate(sip.next_due_on)}</dd>
          </div>
        )}
      </dl>

      {!sip.has_schedule && (
        <Alert tone="info">
          Add the instalment amount (Edit details) and this can keep the SIP up to date for you.
        </Alert>
      )}

      {error && <Alert>{error}</Alert>}

      {sip.has_schedule && sip.pending_count > 0 && isActive && (
        <div style={{ marginTop: 12 }}>
          <Alert tone="warning">
            {sip.pending_count} {sip.pending_count === 1 ? 'instalment is' : 'instalments are'} due
            and not recorded — about {currency(sip.pending_amount)} in total.
          </Alert>

          {!preview ? (
            <Button
              variant="secondary"
              className="btn-block"
              style={{ marginTop: 10 }}
              loading={fetchDue.pending}
              onClick={review}
            >
              {fetchDue.pending ? 'Checking NAVs…' : 'Review instalments'}
            </Button>
          ) : (
            <div style={{ marginTop: 10 }}>
              <div className="card card-tight" style={{ background: 'var(--surface-sunken)', border: 0 }}>
                {preview.instalments.slice(0, 12).map((row) => (
                  <div className="row-between" key={row.txn_date} style={{ fontSize: 13, padding: '3px 0' }}>
                    <span className="muted">{formatDate(row.txn_date)}</span>
                    <span className="num">
                      {row.nav ? (
                        <>
                          {currency(row.amount)} @ {currency(row.nav, { paise: true })} ={' '}
                          {formatQuantity(row.units)} units
                        </>
                      ) : (
                        <span className="tone-negative">no NAV published</span>
                      )}
                    </span>
                  </div>
                ))}
                {preview.instalments.length > 12 && (
                  <div className="faint" style={{ marginTop: 6 }}>
                    +{preview.instalments.length - 12} more
                  </div>
                )}
              </div>

              <p className="faint" style={{ marginTop: 8 }}>
                Each is priced at the NAV published on its own date, so the units are what you
                actually bought. Skip this if a mandate bounced — you can record the rest by hand.
              </p>

              <div className="row" style={{ gap: 8, marginTop: 10 }}>
                <Button variant="secondary" className="btn-block" onClick={() => setPreview(null)}>
                  Cancel
                </Button>
                <Button className="btn-block" loading={post.pending} onClick={confirm}>
                  {post.pending
                    ? 'Recording…'
                    : `Record ${preview.instalments.filter((row) => toNumber(row.units) > 0).length}`}
                </Button>
              </div>
            </div>
          )}
        </div>
      )}

      {sip.has_schedule && sip.pending_count === 0 && (
        <p className="faint" style={{ marginTop: 8 }}>
          Up to date — every instalment due so far is recorded.
        </p>
      )}
    </Card>
  );
}
