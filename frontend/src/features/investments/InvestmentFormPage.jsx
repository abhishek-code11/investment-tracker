import { useCallback, useMemo, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { investments as investmentsApi } from '../../api/endpoints';
import { useResource, useSubmit } from '../../hooks/useResource';
import { useAuth } from '../auth/AuthContext';
import { Alert, Button, Card, StatePanel } from '../../components/Ui';
import { DateInput, NumberInput, SelectInput, TextArea, TextInput } from '../../components/Field';
import { BackIcon } from '../../components/Icons';
import { OwnerFilter } from '../users/OwnerFilter';
import { SecurityPicker } from '../../components/SecurityPicker';
import { CATEGORY_ORDER, CATEGORY_SCHEMA, defaultDetail, optionsOf } from './categorySchema';
import {
  RATE_BASIS_OPTIONS,
  defaultRateBasis,
  perUnitRate,
  quotedByWeight,
  rateLabel,
  weightLabel,
} from './commodityRate';
import { buildCreatePayload, hasErrors, validateInvestment } from './validation';
import { currency, today } from '../../utils/format';

const emptyForm = (category) => {
  const detail = defaultDetail(category);
  return {
    name: '',
    notes: '',
    opened_on: today(),
    quantity: '',
    price: '',
    charges: '',
    currentPrice: '',
    principal: '',
    // How the rate the user types is quoted. Only metal asks; see commodityRate.js.
    rateBasis: defaultRateBasis(detail),
    detail,
  };
};

export function InvestmentFormPage({ mode = 'create' }) {
  const navigate = useNavigate();
  const { id } = useParams();
  const { isAdmin } = useAuth();
  const editing = mode === 'edit';

  const load = useCallback((options) => investmentsApi.get(id, options), [id]);
  const { data: existing, status: loadStatus, error: loadError, reload } = useResource(load, {
    skip: !editing,
  });

  // "Add another like this" arrives with the details already filled in, so the
  // type picker is skipped and only the amounts and dates need attention.
  const { state: routeState } = useLocation();
  const prefill = editing ? null : routeState?.prefill || null;

  const [category, setCategory] = useState(prefill?.category ?? null);
  const [owner, setOwner] = useState(null);
  const [form, setForm] = useState(
    prefill
      ? {
          ...emptyForm(prefill.category),
          name: prefill.name || '',
          notes: prefill.notes || '',
          quantity: prefill.quantity ?? '',
          price: prefill.price ?? '',
          charges: prefill.charges ?? '',
          principal: prefill.principal ?? '',
          // The copied rate comes off the ledger, which stores it per unit
          // already - converting it again would divide it by ten.
          rateBasis: '1',
          detail: {
            ...defaultDetail(prefill.category),
            ...prefill.detail,
            // Dates belong to the original; this one starts today.
            ...(prefill.category === 'FIXED_DEPOSIT' ? { start_date: today(), maturity_date: '' } : {}),
          },
        }
      : null,
  );
  const [errors, setErrors] = useState({});

  // Seed the edit form once the investment arrives.
  const seeded = useMemo(() => {
    if (!editing || !existing) return null;
    return {
      ...emptyForm(existing.category),
      name: existing.name,
      notes: existing.notes || '',
      opened_on: existing.opened_on,
      detail: { ...defaultDetail(existing.category), ...existing.detail },
    };
  }, [editing, existing]);

  const activeCategory = editing ? existing?.category : category;
  const state = form || seeded;

  const save = useSubmit(async () => {
    if (editing) {
      return investmentsApi.update(id, {
        name: state.name.trim(),
        notes: state.notes || '',
        detail: state.detail,
      });
    }
    const payload = buildCreatePayload(state, activeCategory);
    if (isAdmin && owner) payload.owner_id = Number(owner);
    return investmentsApi.create(payload);
  });

  if (editing && loadStatus === 'loading') {
    return <StatePanel state="loading" title="Loading investment…" />;
  }
  if (editing && loadStatus === 'error') {
    return (
      <StatePanel state="error" title="We couldn't load this investment" message={loadError?.message} retry={reload} />
    );
  }

  // Step 1 (create only): pick the type, so the form only ever shows relevant fields.
  if (!editing && !activeCategory) {
    return (
      <div className="stack" style={{ paddingTop: 16 }}>
        <button className="back-link" onClick={() => navigate(-1)} type="button">
          <BackIcon style={{ width: 16, height: 16 }} />
          Back
        </button>
        <div>
          <h2 style={{ fontSize: 19, fontWeight: 640, letterSpacing: '-0.02em' }}>
            What are you adding?
          </h2>
          <p className="faint" style={{ marginTop: 4 }}>
            Each type asks for different details.
          </p>
        </div>
        <div className="type-picker">
          {CATEGORY_ORDER.map((value) => (
            <button
              key={value}
              type="button"
              className="type-option"
              aria-pressed={false}
              onClick={() => {
                setCategory(value);
                setForm(emptyForm(value));
              }}
            >
              <strong>{CATEGORY_SCHEMA[value].label}</strong>
              <span>{CATEGORY_SCHEMA[value].blurb}</span>
            </button>
          ))}
        </div>
      </div>
    );
  }

  const schema = CATEGORY_SCHEMA[activeCategory];
  const current = state;

  // A scheduled SIP prices its own instalments from the NAV of each date, so
  // it asks for the amount and the start date instead of units and NAV.
  const isScheduledSip =
    activeCategory === 'MUTUAL_FUND' && current?.detail?.mode === 'SIP';

  // Metal in grams is quoted per 10 g, so the rate fields say which they mean
  // and show what it works out to per gram - the figure the ledger stores.
  const byWeight = quotedByWeight(activeCategory, current?.detail);
  const quantityLabel =
    activeCategory === 'GOLD' ? weightLabel(current?.detail) : schema.quantity.label;
  const priceLabel = byWeight
    ? rateLabel(schema.price.label, current.rateBasis)
    : schema.price.label;
  const currentPriceLabel = byWeight
    ? rateLabel(schema.currentPrice.label, current.rateBasis)
    : schema.currentPrice.label;
  const perGramHint = (value) => {
    if (!byWeight || current.rateBasis === '1') return undefined;
    const per = perUnitRate(value, current.rateBasis);
    return per ? `Works out to ${currency(per, { paise: true })} per gram.` : undefined;
  };
  const cost = byWeight
    ? Number(current.quantity) * Number(perUnitRate(current.price, current.rateBasis) || 0)
    : 0;

  const setField = (name, value) => {
    setForm({ ...current, [name]: value });
    if (errors[name]) setErrors({ ...errors, [name]: undefined });
  };

  const setDetail = (name, value) => {
    const next = { ...current, detail: { ...current.detail, [name]: value } };
    // A jeweller quotes per 10 g and a digital gold app quotes per gram, so
    // switching between them should re-pick the usual basis rather than leave
    // the previous one silently applied to a differently-quoted rate.
    // Carats mean nothing for silver and fineness means nothing for gold, so a
    // purity carried across would be read as the wrong thing by the valuation.
    if (name === 'metal') next.detail.purity = '';
    // Gold goes by 10 grams, silver by the kilogram, digital by the gram - so
    // either of these changes which lot size the rate field means.
    if (name === 'form' || name === 'metal') next.rateBasis = defaultRateBasis(next.detail);
    setForm(next);
    const key = `detail.${name}`;
    if (errors[key]) setErrors({ ...errors, [key]: undefined });
  };

  /**
   * Picking from a lookup fills in everything the price refresh needs, and
   * names the investment for you unless you have already typed a name.
   *
   * `field` is where the identifier belongs: the ticker for a listed
   * instrument, the AMFI scheme code for a fund.
   */
  const applySecurity = (field, security) => {
    const patch = { [field]: security.symbol, isin: security.isin || '' };
    if (security.exchange) patch.exchange = security.exchange;
    if (security.issuer && 'amc' in current.detail && !current.detail.amc) {
      patch.amc = security.issuer;
    }
    setForm({
      ...current,
      name: security.free || current.name ? current.name : security.name,
      detail: { ...current.detail, ...patch },
    });
    setErrors({ ...errors, [`detail.${field}`]: undefined, name: undefined });
  };

  const onSubmit = async (event) => {
    event.preventDefault();
    const found = validateInvestment(current, { category: activeCategory, editing });
    setErrors(found);
    if (hasErrors(found)) {
      // After paint: setErrors has not been flushed to the DOM yet, so looking
      // for the invalid control in this tick finds the *previous* render's.
      requestAnimationFrame(() => document.querySelector('[aria-invalid="true"]')?.focus());
      return;
    }
    try {
      const saved = await save.submit();
      navigate(`/investments/${saved.id}`, { replace: true });
    } catch {
      /* message rendered by useSubmit */
    }
  };

  const fieldError = (name) => errors[name] || save.fieldErrors[name];

  return (
    <div className="stack" style={{ paddingTop: 16 }}>
      <button
        className="back-link"
        type="button"
        onClick={() => (editing ? navigate(`/investments/${id}`) : setCategory(null))}
      >
        <BackIcon style={{ width: 16, height: 16 }} />
        {editing ? 'Back to investment' : 'Change type'}
      </button>

      <form onSubmit={onSubmit} className="stack" noValidate>
        {save.error && <Alert>{save.error}</Alert>}
        {prefill && (
          <Alert tone="info">
            Copied from {prefill.name || 'an existing investment'}. Nothing is created until you
            save, so check the dates and amounts.
          </Alert>
        )}
        {editing && (
          <Alert tone="info">
            Editing changes the description only. To change amounts, record a purchase or a sale so the
            history stays intact.
          </Alert>
        )}

        <Card>
          <div className="card-head">
            <h2>{schema.label}</h2>
            {!editing && <span className="faint">{schema.blurb}</span>}
          </div>

          <div className="stack">
            <TextInput
              label={schema.nameLabel}
              placeholder={schema.namePlaceholder}
              required
              value={current.name}
              error={fieldError('name')}
              onChange={(event) => setField('name', event.target.value)}
            />

            {!editing && isAdmin && (
              <OwnerFilter
                value={owner}
                onChange={setOwner}
                allLabel="Mine"
                label="Whose investment is this?"
              />
            )}

            {schema.detail.map((field) => {
              // Fields that only make sense for some choices stay hidden until
              // that choice is made - a physical gold holding has no ticker.
              if (field.showWhen) {
                const [key, allowed] = Object.entries(field.showWhen)[0];
                if (!allowed.includes(current.detail[key])) return null;
              }
              const props = {
                key: field.name,
                label: field.label,
                required: field.required,
                hint: field.hint,
                placeholder: field.placeholder,
                value: current.detail[field.name] ?? '',
                error: fieldError(`detail.${field.name}`),
                onChange: (event) => setDetail(field.name, event.target.value),
              };
              if (editing && field.immutable) {
                props.disabled = true;
                props.hint = 'Fixed once the investment is created.';
              }
              if (field.type === 'security') {
                return (
                  <SecurityPicker
                    key={field.name}
                    label={field.label}
                    required={field.required}
                    hint={field.hint}
                    placeholder={field.placeholder}
                    kind={field.securityKind || 'EQUITY'}
                    value={current.detail[field.name] ?? ''}
                    error={props.error}
                    onSelect={(security) => applySecurity(field.name, security)}
                  />
                );
              }
              if (field.readOnly) {
                return <TextInput {...props} readOnly disabled={!props.value} />;
              }
              if (field.type === 'select') {
                // Some choices depend on the others - silver has no sovereign
                // bond, and is graded in fineness rather than carats.
                return <SelectInput {...props} options={optionsOf(field, current.detail)} />;
              }
              // Maturity and SIP end dates are legitimately in the future.
              if (field.type === 'date') {
                const future = ['maturity_date', 'sip_end_date'].includes(field.name);
                return <DateInput {...props} max={future ? undefined : today()} />;
              }
              if (field.type === 'number') return <NumberInput {...props} decimals={field.decimals ?? 2} />;
              return <TextInput {...props} />;
            })}
          </div>
        </Card>

        {!editing && isScheduledSip && (
          <Card>
            <div className="card-head">
              <h2>Schedule</h2>
            </div>
            <div className="stack">
              <DateInput
                label="SIP start date"
                required
                max={today()}
                value={current.opened_on}
                error={fieldError('opened_on')}
                onChange={(event) => setField('opened_on', event.target.value)}
                hint="Every instalment from this date to today is worked out and recorded for you."
              />
              <Alert tone="info">
                Each instalment is priced at the NAV published on its own date, so you do not need
                to enter units or NAV yourself.
              </Alert>
            </div>
          </Card>
        )}

        {!editing && !isScheduledSip && (
          <Card>
            <div className="card-head">
              <h2>{schema.principal ? 'Deposit' : 'Purchase'}</h2>
            </div>

            <div className="stack">
              {schema.principal ? (
                <NumberInput
                  label={schema.principal.label}
                  prefix="₹"
                  required
                  decimals={2}
                  value={current.principal}
                  error={fieldError('principal')}
                  onChange={(event) => setField('principal', event.target.value)}
                  hint="The maturity value is calculated from the rate and tenure you entered above."
                />
              ) : (
                <>
                  <DateInput
                    label="Investment date"
                    required
                    max={today()}
                    value={current.opened_on}
                    error={fieldError('opened_on') || fieldError('purchase.txn_date')}
                    onChange={(event) => setField('opened_on', event.target.value)}
                  />
                  {byWeight && (
                    <SelectInput
                      label="Rate quoted"
                      options={RATE_BASIS_OPTIONS}
                      value={current.rateBasis}
                      onChange={(event) => setField('rateBasis', event.target.value)}
                      hint="Jewellers quote per 10 grams; digital gold is usually per gram. Enter the rate exactly as you were quoted it."
                    />
                  )}
                  <div className="grid-2">
                    <NumberInput
                      label={quantityLabel}
                      placeholder={schema.quantity.placeholder}
                      required
                      decimals={schema.quantity.decimals}
                      value={current.quantity}
                      error={fieldError('quantity') || fieldError('purchase.quantity')}
                      onChange={(event) => setField('quantity', event.target.value)}
                    />
                    <NumberInput
                      label={priceLabel}
                      prefix="₹"
                      required
                      decimals={schema.price.decimals}
                      value={current.price}
                      hint={perGramHint(current.price)}
                      error={fieldError('price') || fieldError('purchase.price_per_unit')}
                      onChange={(event) => setField('price', event.target.value)}
                    />
                  </div>
                  {byWeight && cost > 0 && (
                    <p className="faint">
                      Total for {current.quantity} g:{' '}
                      <strong className="num">{currency(cost)}</strong>
                    </p>
                  )}
                  <NumberInput
                    label={schema.charges.label}
                    prefix="₹"
                    hint={schema.charges.hint}
                    decimals={2}
                    value={current.charges}
                    error={fieldError('charges')}
                    onChange={(event) => setField('charges', event.target.value)}
                  />
                  <NumberInput
                    label={currentPriceLabel}
                    prefix="₹"
                    hint={perGramHint(current.currentPrice) || schema.currentPrice.hint}
                    decimals={schema.currentPrice.decimals ?? 2}
                    value={current.currentPrice}
                    error={fieldError('currentPrice') || fieldError('current_price')}
                    onChange={(event) => setField('currentPrice', event.target.value)}
                  />
                </>
              )}
            </div>
          </Card>
        )}

        <Card>
          <TextArea
            label="Notes"
            placeholder="Anything you want to remember about this investment"
            value={current.notes}
            error={fieldError('notes')}
            onChange={(event) => setField('notes', event.target.value)}
          />
        </Card>

        <div className="sticky-actions">
          <Button type="submit" className="btn-block" loading={save.pending}>
            {save.pending ? 'Saving…' : editing ? 'Save changes' : 'Add investment'}
          </Button>
        </div>
      </form>
    </div>
  );
}
