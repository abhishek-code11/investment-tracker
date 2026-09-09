import { CATEGORY_SCHEMA } from './categorySchema';
import { perUnitRate, quotedByWeight } from './commodityRate';
import { today } from '../../utils/format';

/**
 * Client-side validation, for fast feedback only.
 *
 * The backend re-validates everything and is the authority; nothing here is
 * relied on for correctness or for security.
 */

const isBlank = (value) => value === undefined || value === null || String(value).trim() === '';
const asNumber = (value) => Number(String(value).replace(/,/g, ''));
const FUTURE_DATED_FIELDS = new Set(['maturity_date', 'sip_end_date']);

export function validateInvestment(form, { category, editing = false }) {
  const schema = CATEGORY_SCHEMA[category];
  const errors = {};

  if (isBlank(form.name)) errors.name = 'Give this investment a name.';
  else if (form.name.length > 160) errors.name = 'Keep the name under 160 characters.';

  schema.detail.forEach((field) => {
    const value = form.detail?.[field.name];
    if (field.required && isBlank(value)) {
      errors[`detail.${field.name}`] = `${field.label} is required.`;
      return;
    }
    if (field.type === 'number' && !isBlank(value)) {
      const numeric = asNumber(value);
      if (!Number.isFinite(numeric) || numeric < 0) {
        errors[`detail.${field.name}`] = `${field.label} must be a positive number.`;
      } else if (field.max !== undefined && numeric > field.max) {
        errors[`detail.${field.name}`] = `${field.label} cannot be more than ${field.max}.`;
      }
    }
    // A maturity date and a SIP end date are legitimately in the future.
    if (
      field.type === 'date' &&
      !isBlank(value) &&
      !FUTURE_DATED_FIELDS.has(field.name) &&
      value > today()
    ) {
      errors[`detail.${field.name}`] = `${field.label} cannot be in the future.`;
    }
  });

  if (category === 'MUTUAL_FUND' && form.detail?.mode === 'SIP') {
    const amount = form.detail.sip_amount;
    if (isBlank(amount)) {
      errors['detail.sip_amount'] = 'Enter the amount debited each instalment.';
    } else if (!(asNumber(amount) > 0)) {
      errors['detail.sip_amount'] = 'The instalment must be more than zero.';
    }
    const ends = form.detail.sip_end_date;
    if (!isBlank(ends) && !isBlank(form.opened_on) && ends < form.opened_on) {
      errors['detail.sip_end_date'] = 'The end date cannot be before the SIP started.';
    }
  }

  if (category === 'FIXED_DEPOSIT') {
    const { start_date: start, maturity_date: maturity } = form.detail || {};
    if (!isBlank(start) && !isBlank(maturity) && maturity <= start) {
      errors['detail.maturity_date'] = 'Maturity must be after the start date.';
    }
  }

  // Amounts are only entered when the position is created; edits never move money.
  if (editing) return errors;

  // A scheduled SIP derives its units from the NAV of each instalment date, so
  // there is no quantity or price for the user to get wrong.
  if (category === 'MUTUAL_FUND' && form.detail?.mode === 'SIP') {
    if (isBlank(form.opened_on)) errors.opened_on = 'Enter the date the SIP started.';
    else if (form.opened_on > today()) errors.opened_on = 'The start date cannot be in the future.';
    return errors;
  }

  if (schema.principal) {
    if (isBlank(form.principal)) errors.principal = 'Enter the amount you deposited.';
    else if (!(asNumber(form.principal) > 0)) errors.principal = 'The principal must be more than zero.';
  } else {
    if (isBlank(form.quantity)) errors.quantity = `${schema.quantity.label} is required.`;
    else if (!(asNumber(form.quantity) > 0)) errors.quantity = 'Enter a quantity greater than zero.';

    if (isBlank(form.price)) errors.price = `${schema.price.label} is required.`;
    else if (!(asNumber(form.price) > 0)) errors.price = 'The price must be more than zero.';

    if (!isBlank(form.charges) && asNumber(form.charges) < 0) {
      errors.charges = 'Charges cannot be negative.';
    }
    if (!isBlank(form.currentPrice) && asNumber(form.currentPrice) < 0) {
      errors.currentPrice = 'The current price cannot be negative.';
    }

    if (isBlank(form.opened_on)) errors.opened_on = 'Enter the investment date.';
    else if (form.opened_on > today()) errors.opened_on = 'The investment date cannot be in the future.';
  }

  return errors;
}

export function buildCreatePayload(form, category) {
  const schema = CATEGORY_SCHEMA[category];
  const detail = { ...form.detail };
  // Gold is quoted per 10 grams but recorded per gram - convert on the way out,
  // so the ledger never sees a rate ten times what was paid.
  const rate = (value) =>
    quotedByWeight(category, detail) ? perUnitRate(value, form.rateBasis) : String(value);
  schema.detail.forEach((field) => {
    if (field.uppercase && detail[field.name]) detail[field.name] = detail[field.name].toUpperCase();
    if (isBlank(detail[field.name]) && !field.required) delete detail[field.name];
  });

  if (schema.principal) {
    // The ledger is uniform: an FD is one "unit" bought at the principal amount.
    return {
      category,
      name: form.name.trim(),
      notes: form.notes || '',
      detail,
      purchase: {
        txn_date: form.detail.start_date,
        quantity: '1',
        price_per_unit: String(form.principal),
        charges: '0',
      },
    };
  }

  if (category === 'MUTUAL_FUND' && detail.mode === 'SIP' && !isBlank(detail.sip_amount)) {
    // No purchase block: the server prices every instalment from the schedule.
    return {
      category,
      name: form.name.trim(),
      opened_on: form.opened_on,
      notes: form.notes || '',
      detail,
    };
  }

  return {
    category,
    name: form.name.trim(),
    opened_on: form.opened_on,
    notes: form.notes || '',
    detail,
    purchase: {
      txn_date: form.opened_on,
      quantity: String(form.quantity),
      price_per_unit: rate(form.price),
      charges: String(form.charges || '0'),
    },
    ...(isBlank(form.currentPrice) ? {} : { current_price: rate(form.currentPrice) }),
  };
}

export function validateTrade(form, { maxQuantity, minDate, requireQuantity = true }) {
  const errors = {};

  if (isBlank(form.txn_date)) errors.txn_date = 'Enter the date.';
  else if (form.txn_date > today()) errors.txn_date = 'The date cannot be in the future.';
  else if (minDate && form.txn_date < minDate) errors.txn_date = `Cannot be before ${minDate}.`;

  if (requireQuantity) {
    if (isBlank(form.quantity)) errors.quantity = 'Enter a quantity.';
    else if (!(asNumber(form.quantity) > 0)) errors.quantity = 'Enter a quantity greater than zero.';
    else if (maxQuantity !== undefined && asNumber(form.quantity) > asNumber(maxQuantity)) {
      errors.quantity = `You only hold ${maxQuantity}.`;
    }
  }

  if (isBlank(form.price_per_unit)) errors.price_per_unit = 'Enter a price.';
  else if (!(asNumber(form.price_per_unit) > 0)) errors.price_per_unit = 'The price must be more than zero.';

  if (!isBlank(form.charges) && asNumber(form.charges) < 0) errors.charges = 'Charges cannot be negative.';

  return errors;
}

export const hasErrors = (errors) => Object.keys(errors).length > 0;
