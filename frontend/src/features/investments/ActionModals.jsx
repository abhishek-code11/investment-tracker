import { useState } from 'react';
import { investments as investmentsApi } from '../../api/endpoints';
import { useSubmit } from '../../hooks/useResource';
import { Modal } from '../../components/Modal';
import { Alert, Button } from '../../components/Ui';
import { DateInput, NumberInput, SelectInput, TextInput } from '../../components/Field';
import { currency, formatDate, quantity as formatQuantity, today, toNumber } from '../../utils/format';
import {
  RATE_BASIS_OPTIONS,
  defaultRateBasis,
  perUnitRate,
  quotedByWeight,
  rateLabel,
  toQuoted,
  weightLabel,
} from './commodityRate';
import { hasErrors, validateTrade } from './validation';

/**
 * The rate basis for a commodity holding, for the modals that take a rate.
 *
 * The ledger stores a price per gram; a jeweller quotes per 10 g. Every place
 * that accepts a rate has to convert, or one holding ends up with purchase lots
 * a factor of ten apart - which is worse than either convention on its own.
 */
function useGoldRate(investment, { seed = null } = {}) {
  const byWeight = quotedByWeight(investment.category, investment.detail);
  const [basis, setBasis] = useState(() =>
    byWeight ? defaultRateBasis(investment.detail) : '1',
  );

  return {
    byWeight,
    basis,
    /** A rate the user typed, in the per-gram terms the ledger stores. */
    toPerUnit: (value) => (byWeight ? perUnitRate(value, basis) : String(value)),
    /** A stored per-gram rate, in the basis now selected. */
    seeded: byWeight && seed ? toQuoted(seed, basis) : seed || '',
    label: (base) => (byWeight ? rateLabel(base, basis) : base),
    quantityLabel: (base) =>
      investment.category === 'GOLD' ? weightLabel(investment.detail) : base,
    hint: (value) => {
      if (!byWeight || basis === '1') return undefined;
      const per = perUnitRate(value, basis);
      return per ? `Works out to ${currency(per, { paise: true })} per gram.` : undefined;
    },
    control: byWeight ? (
      <SelectInput
        label="Rate quoted"
        options={RATE_BASIS_OPTIONS}
        value={basis}
        onChange={(event) => setBasis(event.target.value)}
        hint="Enter the rate exactly as you were quoted it."
      />
    ) : null,
  };
}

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
  const gold = useGoldRate(investment);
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
      onDone(
        await action.submit({
          ...form,
          charges: form.charges || '0',
          price_per_unit: gold.toPerUnit(form.price_per_unit),
        }),
      );
    } catch {
      /* surfaced below */
    }
  };

  const total =
    toNumber(form.quantity) * toNumber(gold.toPerUnit(form.price_per_unit)) +
    toNumber(form.charges);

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
        {gold.control}
        <div className="grid-2">
          <NumberInput label={gold.quantityLabel('Quantity')} required decimals={4} value={form.quantity}
            error={errors.quantity || action.fieldErrors.quantity} onChange={set('quantity')} />
          <NumberInput label={gold.label('Price per unit')} prefix="₹" required decimals={4}
            value={form.price_per_unit} hint={gold.hint(form.price_per_unit)}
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
  const gold = useGoldRate(investment);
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
          price_per_unit: gold.toPerUnit(form.price_per_unit),
          ...(lotId ? { lot: Number(lotId) } : {}),
        }),
      );
    } catch {
      /* surfaced below */
    }
  };

  const salePrice = toNumber(gold.toPerUnit(form.price_per_unit));
  const proceeds = toNumber(form.quantity) * salePrice - toNumber(form.charges);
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
          <>
            {gold.control}
            <div className="grid-2">
              <NumberInput
                label={gold.quantityLabel('Quantity to sell')}
                required
                decimals={4}
                max={sellable}
                value={form.quantity}
                error={errors.quantity || action.fieldErrors.quantity}
                onChange={set('quantity')}
                hint={`Up to ${formatQuantity(sellable)}`}
              />
              <NumberInput
                label={gold.label('Sale price per unit')}
                prefix="₹"
                required
                decimals={4}
                value={form.price_per_unit}
                hint={gold.hint(form.price_per_unit)}
                error={errors.price_per_unit || action.fieldErrors.price_per_unit}
                onChange={set('price_per_unit')}
              />
            </div>
          </>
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

/**
 * What the mark actually reached, in the server's own words.
 *
 * The grouping is the server's to decide, so the message is built from what it
 * reports rather than from a guess made here.
 */
function markedMessage(updated) {
  const marked = updated?.marked;
  if (!marked || !marked.count || marked.count < 2) return 'Price updated.';
  return `${marked.group_label} set for ${marked.count} holdings: ${marked.holdings.join(', ')}.`;
}

/** Manually mark the current price - across every holding on the same market. */
export function PriceModal({ investment, open, onClose, onDone }) {
  const gold = useGoldRate(investment, { seed: investment.metrics.current_price });
  const [form, setForm] = useState({ as_of: today(), price_per_unit: gold.seeded });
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
      const updated = await action.submit({
        ...form,
        price_per_unit: gold.toPerUnit(form.price_per_unit),
      });
      onDone(updated, markedMessage(updated));
    } catch {
      /* surfaced below */
    }
  };

  const value =
    toNumber(gold.toPerUnit(form.price_per_unit)) * toNumber(investment.metrics.units_held);

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Update current price"
      description="Every mark is kept, so the value history stays honest."
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}
        {/* A rate belongs to a market, not to one holding. Say so before the
            save rather than letting it come as a surprise afterwards. */}
        <Alert tone="info">
          {gold.byWeight
            ? 'This is the rate for the metal, so it applies to every holding of it — each scaled by its own purity.'
            : 'This applies to every holding priced off the same market.'}
        </Alert>
        <DateInput label="As of" required max={today()} value={form.as_of}
          error={errors.as_of || action.fieldErrors.as_of}
          onChange={(event) => setForm({ ...form, as_of: event.target.value })} />
        {gold.control}
        <NumberInput label={gold.label('Price per unit')} prefix="₹" required decimals={4}
          value={form.price_per_unit} hint={gold.hint(form.price_per_unit)}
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
/**
 * A company split in two, and the cost that follows the shares out.
 *
 * A demerger creates no cost, it divides cost already paid: this holding keeps
 * the rest, and the shares received carry what leaves. The percentage is the
 * one in the company's own scheme of arrangement — nothing here derives it,
 * because a derived proportion is a derived capital gain.
 *
 * ponytail: makes a new holding only. Demerging into one that already exists is
 * what the import screen does, where the file names both ends; add a picker
 * here if anyone needs it outside an import.
 */
export function DemergerModal({ investment, open, onClose, onDone }) {
  const [form, setForm] = useState({
    txn_date: today(),
    name: '',
    symbol: '',
    units: '',
    cost_percent: '',
  });
  const [errors, setErrors] = useState({});
  const action = useSubmit((payload) => investmentsApi.demerge(investment.id, payload));

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = {};
    if (!form.txn_date || form.txn_date > today()) found.txn_date = 'Pick a date up to today.';
    else if (form.txn_date < investment.opened_on)
      found.txn_date = 'Cannot be before this holding started.';
    if (!form.name.trim() && !form.symbol.trim()) found.name = 'Name the company received.';
    if (!(toNumber(form.units) > 0)) found.units = 'How many units were received?';
    const percent = toNumber(form.cost_percent);
    if (!(percent > 0 && percent < 100)) found.cost_percent = 'A share above 0 and below 100.';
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
      title="Record a demerger"
      description="Part of this holding's cost moves to the company split off it. The units here do not change."
    >
      <form onSubmit={onSubmit} className="stack" noValidate>
        {action.error && <Alert>{action.error}</Alert>}
        <DateInput label="Demerged on" required max={today()} value={form.txn_date}
          error={errors.txn_date || action.fieldErrors.txn_date}
          onChange={(event) => setForm({ ...form, txn_date: event.target.value })} />
        <TextInput label="Company received" required value={form.name}
          error={errors.name || action.fieldErrors.name}
          onChange={(event) => setForm({ ...form, name: event.target.value })} />
        <TextInput label="Its ticker" value={form.symbol} placeholder="Optional"
          error={action.fieldErrors.symbol}
          onChange={(event) => setForm({ ...form, symbol: event.target.value })} />
        <NumberInput label="Units received" required value={form.units}
          error={errors.units || action.fieldErrors.units}
          onChange={(event) => setForm({ ...form, units: event.target.value })} />
        <NumberInput
          label="Share of cost moving across (%)"
          required
          value={form.cost_percent}
          hint="From the company's scheme of arrangement."
          error={errors.cost_percent || action.fieldErrors.cost_percent}
          onChange={(event) => setForm({ ...form, cost_percent: event.target.value })}
        />
        <Button type="submit" className="btn-block" loading={action.pending}>
          {action.pending ? 'Recording…' : 'Record demerger'}
        </Button>
      </form>
    </Modal>
  );
}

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
