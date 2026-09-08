import { useState } from 'react';
import { investments as investmentsApi } from '../../api/endpoints';
import { useSubmit } from '../../hooks/useResource';
import { Modal } from '../../components/Modal';
import { Alert, Button } from '../../components/Ui';
import { DateInput, NumberInput, TextInput } from '../../components/Field';
import { currency, formatDate, quantity as formatQuantity, today, toNumber } from '../../utils/format';
import { hasErrors } from './validation';

/**
 * Correct a transaction that was entered wrongly.
 *
 * Only the facts are editable here — the amount, cost basis and realised gain
 * are recalculated by the server from those facts, which is also what keeps
 * later sales consistent after a correction.
 */
export function EditTransactionModal({ investment, txn, open, onClose, onDone }) {
  const isBuy = txn.kind === 'BUY';
  const [form, setForm] = useState({
    txn_date: txn.txn_date,
    quantity: txn.quantity,
    price_per_unit: txn.price_per_unit,
    charges: txn.charges,
    notes: txn.notes || '',
  });
  const [errors, setErrors] = useState({});
  const action = useSubmit((payload) =>
    investmentsApi.updateTransaction(investment.id, txn.id, payload),
  );

  const set = (name) => (event) => {
    setForm({ ...form, [name]: event.target.value });
    setErrors({ ...errors, [name]: undefined });
  };

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = {};
    if (!form.txn_date) found.txn_date = 'Enter the date.';
    else if (form.txn_date > today()) found.txn_date = 'The date cannot be in the future.';
    if (!(toNumber(form.quantity) > 0)) found.quantity = 'Enter a quantity greater than zero.';
    if (!(toNumber(form.price_per_unit) > 0)) found.price_per_unit = 'Enter a price greater than zero.';
    if (toNumber(form.charges) < 0) found.charges = 'Charges cannot be negative.';
    setErrors(found);
    if (hasErrors(found)) return;

    try {
      onDone(await action.submit(form));
    } catch {
      /* surfaced below */
    }
  };

  const gross = toNumber(form.quantity) * toNumber(form.price_per_unit);
  const total = isBuy ? gross + toNumber(form.charges) : gross - toNumber(form.charges);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={isBuy ? 'Edit purchase' : 'Edit sale'}
      description={`Recorded ${formatDate(txn.txn_date)}. Correcting this recalculates any sale that depended on it.`}
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}

        <DateInput
          label={isBuy ? 'Purchase date' : 'Sale date'}
          required
          max={today()}
          value={form.txn_date}
          error={errors.txn_date || action.fieldErrors.txn_date}
          onChange={set('txn_date')}
        />
        <div className="grid-2">
          <NumberInput
            label="Quantity"
            required
            decimals={4}
            value={form.quantity}
            error={errors.quantity || action.fieldErrors.quantity}
            onChange={set('quantity')}
          />
          <NumberInput
            label="Price per unit"
            prefix="₹"
            required
            decimals={4}
            value={form.price_per_unit}
            error={errors.price_per_unit || action.fieldErrors.price_per_unit}
            onChange={set('price_per_unit')}
          />
        </div>
        <NumberInput
          label="Charges"
          prefix="₹"
          decimals={2}
          value={form.charges}
          error={errors.charges || action.fieldErrors.charges}
          onChange={set('charges')}
        />
        <TextInput label="Notes" value={form.notes} placeholder="Optional" onChange={set('notes')} />

        {total > 0 && (
          <p className="faint">
            {isBuy ? 'Total cost' : 'Net proceeds'}: <strong className="num">{currency(total)}</strong>
          </p>
        )}

        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Saving…' : 'Save correction'}
        </Button>
      </form>
    </Modal>
  );
}

/** Remove a transaction that should not have been recorded at all. */
export function DeleteTransactionModal({ investment, txn, open, onClose, onDone }) {
  const action = useSubmit(() => investmentsApi.deleteTransaction(investment.id, txn.id));
  const isBuy = txn.kind === 'BUY';

  const onConfirm = async () => {
    try {
      onDone(await action.submit());
    } catch {
      /* surfaced below */
    }
  };

  return (
    <Modal open={open} onClose={onClose} title={isBuy ? 'Delete this purchase?' : 'Delete this sale?'}>
      <div className="stack">
        {action.error && <Alert>{action.error}</Alert>}

        <div className="card card-tight" style={{ background: 'var(--surface-sunken)' }}>
          <div className="row-between">
            <span className="muted">{txn.kind_display}</span>
            <span className="num">{formatDate(txn.txn_date)}</span>
          </div>
          <div className="row-between" style={{ marginTop: 4 }}>
            <span className="muted">
              {formatQuantity(txn.quantity)} @ {currency(txn.price_per_unit, { paise: true })}
            </span>
            <span className="num" style={{ fontWeight: 560 }}>{currency(txn.amount)}</span>
          </div>
        </div>

        <Alert tone="warning">
          This removes the record for good. {isBuy
            ? 'Any sale drawing on it must be removed first.'
            : 'The units go back into your holding.'}
        </Alert>

        <div className="row" style={{ gap: 8 }}>
          <Button variant="secondary" className="btn-block" onClick={onClose}>
            Keep it
          </Button>
          <Button variant="danger" className="btn-block" loading={action.pending} onClick={onConfirm}>
            {action.pending ? 'Deleting…' : 'Delete'}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
