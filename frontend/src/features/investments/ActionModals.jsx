import { useState } from 'react';
import { investments as investmentsApi } from '../../api/endpoints';
import { useSubmit } from '../../hooks/useResource';
import { Modal } from '../../components/Modal';
import { Alert, Button } from '../../components/Ui';
import { DateInput, NumberInput, SelectInput, TextInput } from '../../components/Field';
import { currency, formatDate, quantity as formatQuantity, today, toNumber } from '../../utils/format';
import { hasErrors, validateTrade } from './validation';

/**
 * Record a further purchase, or a SIP instalment.
 *
 * `initial` pre-fills the form from an earlier transaction, so repeating a
 * regular purchase does not mean retyping it. The date always starts at today:
 * copying the amounts is the point, copying the date never is.
 */
export function BuyModal({ investment, open, onClose, onDone, initial = null }) {
  const [form, setForm] = useState({
    txn_date: today(),
    quantity: initial?.quantity ?? '',
    price_per_unit: initial?.price_per_unit ?? '',
    charges: initial?.charges ?? '',
    notes: initial?.notes ?? '',
  });
  const [errors, setErrors] = useState({});
  const action = useSubmit((payload) => investmentsApi.buy(investment.id, payload));

  const set = (name) => (event) => {
    setForm({ ...form, [name]: event.target.value });
    setErrors({ ...errors, [name]: undefined });
  };

  const onSubmit = async (event) => {
    event.preventDefault();
    // No lower bound: a purchase recorded late is still a real purchase, and
    // the server moves the position's opening date back to match.
    const found = validateTrade(form, {});
    setErrors(found);
    if (hasErrors(found)) return;
    try {
      onDone(await action.submit({ ...form, charges: form.charges || '0' }));
    } catch {
      /* surfaced below */
    }
  };

  const total = toNumber(form.quantity) * toNumber(form.price_per_unit) + toNumber(form.charges);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={initial ? 'Repeat this purchase' : 'Add to this investment'}
      description={
        initial
          ? 'Copied from the earlier purchase. Check the amounts and set the date.'
          : 'Records a new purchase; nothing existing is changed.'
      }
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}
        <DateInput label="Purchase date" required max={today()} value={form.txn_date}
          error={errors.txn_date || action.fieldErrors.txn_date} onChange={set('txn_date')} />
        <div className="grid-2">
          <NumberInput label="Quantity" required decimals={4} value={form.quantity}
            error={errors.quantity || action.fieldErrors.quantity} onChange={set('quantity')} />
          <NumberInput label="Price per unit" prefix="₹" required decimals={4} value={form.price_per_unit}
            error={errors.price_per_unit || action.fieldErrors.price_per_unit} onChange={set('price_per_unit')} />
        </div>
        <NumberInput label="Charges" prefix="₹" decimals={2} value={form.charges}
          error={errors.charges} onChange={set('charges')} />
        <TextInput label="Notes" value={form.notes} onChange={set('notes')} placeholder="Optional" />
        {total > 0 && <p className="faint">Total cost: <strong className="num">{currency(total)}</strong></p>}
        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Saving…' : 'Record purchase'}
        </Button>
      </form>
    </Modal>
  );
}

/**
 * Sell the whole holding, part of it, or one specific purchase.
 *
 * When the same stock was bought on different dates at different prices, which
 * units you sell changes the gain. `lot` names the purchase being sold; without
 * it the units come off the oldest purchases first.
 */
export function SellModal({ investment, open, onClose, onDone, initialLot = null, initial = null }) {
  const isFd = investment.category === 'FIXED_DEPOSIT';
  const lots = (investment.transactions || []).filter(
    (txn) => txn.kind === 'BUY' && toNumber(txn.units_remaining) > 0,
  );
  const held = investment.metrics.units_held;

  const [lotId, setLotId] = useState(initialLot ? String(initialLot) : '');
  const selectedLot = lots.find((lot) => String(lot.id) === lotId) || null;
  const sellable = selectedLot ? selectedLot.units_remaining : held;

  const [form, setForm] = useState({
    txn_date: today(),
    quantity:
      initial?.quantity ??
      (initialLot
        ? (lots.find((lot) => String(lot.id) === String(initialLot))?.units_remaining ?? held)
        : held),
    price_per_unit: initial?.price_per_unit ?? '',
    charges: initial?.charges ?? '',
    notes: initial?.notes ?? '',
  });
  const [errors, setErrors] = useState({});
  const action = useSubmit((payload) => investmentsApi.sell(investment.id, payload));

  const set = (name) => (event) => {
    setForm({ ...form, [name]: event.target.value });
    setErrors({ ...errors, [name]: undefined });
  };

  const chooseLot = (value) => {
    setLotId(value);
    const lot = lots.find((item) => String(item.id) === value);
    // Default to selling all of whatever was just chosen.
    setForm({ ...form, quantity: lot ? lot.units_remaining : held });
    setErrors({});
  };

  const earliestRelevantDate = selectedLot
    ? selectedLot.txn_date
    : lots.length
      ? lots[0].txn_date
      : investment.opened_on;

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = validateTrade(form, {
      maxQuantity: sellable,
      minDate: earliestRelevantDate,
    });
    setErrors(found);
    if (hasErrors(found)) return;
    try {
      onDone(
        await action.submit({
          ...form,
          charges: form.charges || '0',
          ...(lotId ? { lot: Number(lotId) } : {}),
        }),
      );
    } catch {
      /* surfaced below */
    }
  };

  const proceeds = toNumber(form.quantity) * toNumber(form.price_per_unit) - toNumber(form.charges);
  const costPerUnit = selectedLot
    ? toNumber(selectedLot.amount) / toNumber(selectedLot.quantity)
    : toNumber(investment.metrics.average_cost);
  const estimatedGain = proceeds - costPerUnit * toNumber(form.quantity);
  const isFull = toNumber(form.quantity) >= toNumber(sellable);
  const sellsEverything = !selectedLot && toNumber(form.quantity) >= toNumber(held);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={isFd ? 'Close this deposit' : initial ? 'Repeat this sale' : 'Sell'}
      description={
        initial
          ? 'Copied from the earlier sale. Check the amounts and set the date.'
          : 'The original purchases are kept on record; this is added as a separate transaction.'
      }
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}

        {/* Only worth choosing when there is more than one purchase to choose between. */}
        {!isFd && lots.length > 1 && (
          <SelectInput
            label="What are you selling?"
            value={lotId}
            onChange={(event) => chooseLot(event.target.value)}
            options={[
              { value: '', label: `Everything — ${formatQuantity(held)} units, oldest first` },
              ...lots.map((lot) => ({
                value: String(lot.id),
                label: `${formatQuantity(lot.units_remaining)} bought ${formatDate(lot.txn_date)} @ ${currency(lot.price_per_unit, { paise: true })}`,
              })),
            ]}
            hint={
              selectedLot
                ? 'The gain is worked out against this purchase only.'
                : 'Units are taken from your oldest purchases first.'
            }
          />
        )}

        <DateInput
          label={isFd ? 'Closure date' : 'Sale date'}
          required
          max={today()}
          value={form.txn_date}
          error={errors.txn_date || action.fieldErrors.txn_date}
          onChange={set('txn_date')}
        />

        {isFd ? (
          <NumberInput
            label="Amount received"
            prefix="₹"
            required
            decimals={2}
            value={form.price_per_unit}
            error={errors.price_per_unit || action.fieldErrors.price_per_unit}
            onChange={set('price_per_unit')}
            hint="What the bank actually credited, after any penalty or TDS."
          />
        ) : (
          <div className="grid-2">
            <NumberInput
              label="Quantity to sell"
              required
              decimals={4}
              max={sellable}
              value={form.quantity}
              error={errors.quantity || action.fieldErrors.quantity}
              onChange={set('quantity')}
              hint={`Up to ${formatQuantity(sellable)}`}
            />
            <NumberInput
              label="Sale price per unit"
              prefix="₹"
              required
              decimals={4}
              value={form.price_per_unit}
              error={errors.price_per_unit || action.fieldErrors.price_per_unit}
              onChange={set('price_per_unit')}
            />
          </div>
        )}

        <NumberInput label="Charges" prefix="₹" decimals={2} value={form.charges}
          error={errors.charges} onChange={set('charges')} />
        <TextInput label="Notes" value={form.notes} onChange={set('notes')} placeholder="Optional" />

        {proceeds > 0 && (
          <div className="card card-tight" style={{ background: 'var(--surface-sunken)' }}>
            <div className="row-between" style={{ fontSize: 13.5 }}>
              <span className="muted">Proceeds</span>
              <span className="num">{currency(proceeds)}</span>
            </div>
            <div className="row-between" style={{ fontSize: 13.5, marginTop: 4 }}>
              <span className="muted">Estimated gain</span>
              <span className={`num tone-${estimatedGain >= 0 ? 'positive' : 'negative'}`}>
                {estimatedGain > 0 ? '+' : ''}
                {currency(estimatedGain)}
              </span>
            </div>
            <p className="faint" style={{ marginTop: 6 }}>
              The exact figure is calculated and stored by the server when you confirm.
            </p>
          </div>
        )}

        {sellsEverything && !isFd && (
          <Alert tone="info">This sells the entire holding and closes the investment.</Alert>
        )}
        {!isFull && !isFd && (
          <Alert tone="info">
            Partial sale — {formatQuantity(toNumber(sellable) - toNumber(form.quantity))} units stay
            with you.
          </Alert>
        )}

        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Recording…' : isFd ? 'Close deposit' : 'Record sale'}
        </Button>
      </form>
    </Modal>
  );
}

/** Manually mark the current price. */
export function PriceModal({ investment, open, onClose, onDone }) {
  const [form, setForm] = useState({ as_of: today(), price_per_unit: investment.metrics.current_price || '' });
  const [errors, setErrors] = useState({});
  const action = useSubmit((payload) => investmentsApi.mark(investment.id, payload));

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = {};
    if (!form.price_per_unit || toNumber(form.price_per_unit) <= 0) {
      found.price_per_unit = 'Enter a price greater than zero.';
    }
    if (!form.as_of || form.as_of > today()) found.as_of = 'Pick a date up to today.';
    setErrors(found);
    if (hasErrors(found)) return;
    try {
      onDone(await action.submit(form));
    } catch {
      /* surfaced below */
    }
  };

  const value = toNumber(form.price_per_unit) * toNumber(investment.metrics.units_held);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Update current price"
      description="Version 1 uses prices you enter. Each mark is kept, so the value history stays honest."
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}
        <DateInput label="As of" required max={today()} value={form.as_of}
          error={errors.as_of || action.fieldErrors.as_of}
          onChange={(event) => setForm({ ...form, as_of: event.target.value })} />
        <NumberInput label="Price per unit" prefix="₹" required decimals={4} value={form.price_per_unit}
          error={errors.price_per_unit || action.fieldErrors.price_per_unit}
          onChange={(event) => setForm({ ...form, price_per_unit: event.target.value })} />
        {value > 0 && (
          <p className="faint">
            Holding value becomes <strong className="num">{currency(value)}</strong>
          </p>
        )}
        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Saving…' : 'Save price'}
        </Button>
      </form>
    </Modal>
  );
}

/** Close a position that ended without proceeds. */
export function CloseModal({ investment, open, onClose, onDone }) {
  const [form, setForm] = useState({ closed_on: today(), status: 'CLOSED', notes: '' });
  const [errors, setErrors] = useState({});
  const action = useSubmit((payload) => investmentsApi.close(investment.id, payload));

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = {};
    if (!form.closed_on || form.closed_on > today()) found.closed_on = 'Pick a date up to today.';
    else if (form.closed_on < investment.opened_on) found.closed_on = 'Cannot be before the investment date.';
    setErrors(found);
    if (hasErrors(found)) return;
    try {
      onDone(await action.submit(form));
    } catch {
      /* surfaced below */
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Close without a sale"
      description="Use this when a holding ended without money coming back — transferred, lapsed or written off."
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}
        <DateInput label="Closed on" required max={today()} value={form.closed_on}
          error={errors.closed_on || action.fieldErrors.closed_on}
          onChange={(event) => setForm({ ...form, closed_on: event.target.value })} />
        <SelectInput
          label="Outcome"
          value={form.status}
          onChange={(event) => setForm({ ...form, status: event.target.value })}
          options={[
            { value: 'CLOSED', label: 'Closed' },
            { value: 'MATURED', label: 'Matured' },
          ]}
        />
        <TextInput label="Reason" value={form.notes} placeholder="Optional"
          onChange={(event) => setForm({ ...form, notes: event.target.value })} />
        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Closing…' : 'Close investment'}
        </Button>
      </form>
    </Modal>
  );
}
