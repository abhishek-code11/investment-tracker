import { useState } from 'react';
import { investments as investmentsApi } from '../../api/endpoints';
import { useSubmit } from '../../hooks/useResource';
import { Alert, Button } from '../../components/Ui';
import { RefreshIcon } from '../../components/Icons';
import { currency } from '../../utils/format';

/**
 * Pulls live prices for whatever the list is currently showing.
 *
 * Partial success is the normal case — one delisted symbol should not hide the
 * nine prices that did come back — so the result is reported per investment
 * rather than as a single pass/fail.
 */
export function RefreshPricesButton({ params, onRefreshed }) {
  const [report, setReport] = useState(null);
  const action = useSubmit(() => investmentsApi.refreshPrices(params));

  const run = async () => {
    setReport(null);
    try {
      const result = await action.submit();
      setReport(result);
      if (result.updated.length) onRefreshed?.();
    } catch {
      /* message rendered below */
    }
  };

  const updated = report?.updated?.length ?? 0;
  const failed = report?.failed ?? [];

  return (
    <div className="stack-sm">
      <Button variant="secondary" size="sm" onClick={run} loading={action.pending}>
        <RefreshIcon style={{ width: 15, height: 15 }} spinning={action.pending} />
        {action.pending ? 'Fetching prices…' : 'Refresh prices'}
      </Button>

      {action.error && <Alert>{action.error}</Alert>}

      {report && (
        <>
          {report.sip_instalments_added > 0 && (
            <Alert tone="success">
              Recorded {report.sip_instalments_added} SIP{' '}
              {report.sip_instalments_added === 1 ? 'instalment' : 'instalments'} that had fallen
              due.
            </Alert>
          )}
          {report.tickers_updated > 0 && (
            <Alert tone="info">
              Moved {report.tickers_updated}{' '}
              {report.tickers_updated === 1 ? 'holding' : 'holdings'} to their company's new ticker.
            </Alert>
          )}
          {report.stock_list_refreshing && (
            <Alert tone="info">
              Updating the NSE and BSE stock list in the background. New listings and renames show
              up within a minute.
            </Alert>
          )}
          {(report.sip_problems || []).length > 0 && (
            <Alert tone="warning">
              {report.sip_problems.map((row) => `${row.name}: ${row.reason}`).join('; ')}
            </Alert>
          )}
          {updated > 0 && (
            <Alert tone="success">
              Updated {updated} {updated === 1 ? 'price' : 'prices'} from {report.source}.{' '}
              {report.updated
                .slice(0, 3)
                .map((row) => `${row.ticker} ${currency(row.price, { paise: true })}`)
                .join(' · ')}
              {report.updated.length > 3 && ` · +${report.updated.length - 3} more`}
            </Alert>
          )}
          {updated === 0 && !failed.length && !report.sip_instalments_added && (
            <Alert tone="info">{report.detail || 'Nothing to refresh.'}</Alert>
          )}
          {failed.length > 0 && (
            <Alert tone="warning">
              Could not price {failed.length}{' '}
              {failed.length === 1 ? 'holding' : 'holdings'}: {failed.map((row) => `${row.name}: ${row.reason}`).join('; ')}
            </Alert>
          )}
        </>
      )}
    </div>
  );
}
