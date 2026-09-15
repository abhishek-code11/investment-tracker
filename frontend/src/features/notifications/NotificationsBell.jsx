import { useCallback, useState } from 'react';
import { Link } from 'react-router-dom';
import { notifications as api } from '../../api/endpoints';
import { useResource } from '../../hooks/useResource';
import { Button, StatePanel } from '../../components/Ui';
import { Modal } from '../../components/Modal';
import { BellIcon } from '../../components/Icons';
import { currency } from '../../utils/format';

/**
 * The bell, and what is behind it.
 *
 * The notices are worked out from the ledger on every fetch rather than stored,
 * so what is on this list cannot disagree with the holding it points at. Only
 * seen and dismissed are kept server-side, per reader.
 *
 * Opening the panel marks what is in it as read, which is what a bell is
 * expected to do; putting a notice away is a separate, deliberate act.
 */
export function NotificationsBell() {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback((options) => api.list(options), []);
  const { data, status, setData, reload } = useResource(load);

  const notices = data?.notices || [];
  const unread = data?.unread || 0;
  const present = [...new Set(notices.map((notice) => notice.kind))];
  const shown = notices.filter((notice) => !kind || notice.kind === kind);

  const send = async (payload) => {
    setBusy(true);
    try {
      setData(await api.mark(payload));
    } catch {
      /* the bell is not worth an error banner; the next fetch corrects it */
    } finally {
      setBusy(false);
    }
  };

  const show = () => {
    setOpen(true);
    // Either way the list is re-read: prices move and trades get edited during
    // a session, and a notice that disagrees with its holding is worse than
    // none. Marking seen returns the fresh payload, so it does both at once.
    if (unread > 0) send({ action: 'seen', all: true });
    else reload();
  };

  const label = unread > 0 ? `Notifications, ${unread} unread` : 'Notifications';

  return (
    <>
      <button type="button" className="btn btn-ghost btn-sm bell" onClick={show} aria-label={label}>
        <BellIcon style={{ width: 19, height: 19 }} />
        {unread > 0 && (
          <span className="bell-count" aria-hidden="true">
            {unread > 9 ? '9+' : unread}
          </span>
        )}
      </button>

      <Modal
        open={open}
        title="Notifications"
        description={
          notices.length
            ? 'Worked out from your holdings each time you look.'
            : undefined
        }
        onClose={() => setOpen(false)}
        footer={
          notices.length > 0 && (
            <Button
              variant="secondary"
              loading={busy}
              onClick={() => send({ action: 'dismiss', keys: shown.map((n) => n.key) })}
            >
              Clear {kind ? 'these' : 'all'}
            </Button>
          )
        }
      >
        {present.length > 1 && (
          <div className="chips" style={{ flexWrap: 'wrap', marginBottom: 12 }}>
            <button type="button" className="chip" aria-pressed={!kind} onClick={() => setKind('')}>
              All {notices.length}
            </button>
            {(data?.kinds || [])
              .filter((option) => present.includes(option.kind))
              .map((option) => (
                <button
                  key={option.kind}
                  type="button"
                  className="chip"
                  aria-pressed={kind === option.kind}
                  onClick={() => setKind(option.kind)}
                >
                  {option.label} {notices.filter((n) => n.kind === option.kind).length}
                </button>
              ))}
          </div>
        )}

        {status === 'loading' && !data && <p className="faint">Loading…</p>}

        {notices.length === 0 && status === 'success' ? (
          <StatePanel
            title="Nothing to flag"
            message="Run-ups, tax timing, maturing deposits and missing prices show up here."
          />
        ) : (
          <div className="rows">
            {shown.map((notice) => (
              <Notice
                key={notice.key}
                notice={notice}
                onOpen={() => setOpen(false)}
                onDismiss={() => send({ action: 'dismiss', keys: [notice.key] })}
              />
            ))}
          </div>
        )}
      </Modal>
    </>
  );
}

/** One notice: what it is, why, and the way to the holding it is about. */
function Notice({ notice, onOpen, onDismiss }) {
  return (
    <div className={`notice notice-${notice.tone}`}>
      <div className="row-between" style={{ gap: 10, alignItems: 'flex-start' }}>
        <div style={{ minWidth: 0 }}>
          <div className="notice-kind">{notice.kind_label}</div>
          <div className="row-card-name">
            {notice.investment_id ? (
              <Link to={`/investments/${notice.investment_id}`} onClick={onOpen}>
                {notice.title}
              </Link>
            ) : (
              notice.title
            )}
          </div>
          <div className="row-card-meta">{notice.detail}</div>
          {notice.figures?.length > 0 && (
            <div className="notice-figures">
              {notice.figures.map((figure) => (
                <span key={figure.label}>
                  <span className="notice-figure-label">{figure.label}</span>
                  <span className="num">{currency(figure.value)}</span>
                </span>
              ))}
            </div>
          )}
        </div>
        <Button variant="ghost" size="sm" onClick={onDismiss} aria-label={`Dismiss: ${notice.title}`}>
          Clear
        </Button>
      </div>
    </div>
  );
}
