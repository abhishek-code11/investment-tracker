/**
 * What each investment type asks for.
 *
 * Declarative on purpose: four near-identical JSX forms would drift apart, and
 * adding a fifth asset class here is a data change, not a new component.
 */

const EXCHANGES = [
  { value: 'NSE', label: 'NSE' },
  { value: 'BSE', label: 'BSE' },
  { value: 'OTHER', label: 'Other' },
];

export const CATEGORY_SCHEMA = {
  STOCK: {
    label: 'Stocks',
    blurb: 'Listed company shares',
    nameLabel: 'Company name',
    namePlaceholder: 'e.g. Infosys',
    quantity: { label: 'Number of shares', decimals: 4, placeholder: '10' },
    price: { label: 'Buy price per share', decimals: 2 },
    currentPrice: { label: 'Current price per share', hint: 'Optional — you can add this later.' },
    charges: { label: 'Brokerage and charges', hint: 'Included in your cost.' },
    detail: [
      // Rendered as a searchable picker over the mirrored NSE listing, so the
      // ticker and ISIN are captured without anyone having to know them.
      {
        name: 'symbol',
        label: 'Company',
        type: 'security',
        required: true,
        uppercase: true,
        hint: 'Search by company name — the symbol and ISIN are filled in for you.',
      },
      { name: 'exchange', label: 'Exchange', type: 'select', options: EXCHANGES, default: 'NSE' },
      { name: 'isin', label: 'ISIN', readOnly: true, placeholder: 'From the listing' },
      { name: 'sector', label: 'Sector', placeholder: 'Optional' },
    ],
  },

  MUTUAL_FUND: {
    label: 'Mutual funds',
    blurb: 'Lump sum or SIP',
    nameLabel: 'Scheme name',
    namePlaceholder: 'e.g. Parag Parikh Flexi Cap — Direct Growth',
    quantity: { label: 'Units', decimals: 4, placeholder: '412.55' },
    price: { label: 'NAV at purchase', decimals: 4 },
    currentPrice: { label: 'Current NAV', hint: 'Optional — you can add this later.', decimals: 4 },
    charges: { label: 'Charges', hint: 'Stamp duty and other costs, if any.' },
    detail: [
      // Searchable over the mirrored AMFI scheme list, so the scheme code that
      // the NAV feed keys on is captured without anyone looking it up.
      {
        name: 'scheme_code',
        label: 'Scheme',
        type: 'security',
        securityKind: 'MF_SCHEME',
        placeholder: 'Search by scheme name, e.g. Parag Parikh Flexi Cap',
        required: true,
        hint: 'Pick the exact plan — Direct and Regular have different NAVs.',
      },
      { name: 'isin', label: 'ISIN', readOnly: true, placeholder: 'From the scheme list' },
      { name: 'amc', label: 'AMC / fund house', placeholder: 'e.g. PPFAS' },
      { name: 'folio_number', label: 'Folio number', placeholder: 'Optional' },
      {
        name: 'scheme_type',
        label: 'Scheme type',
        type: 'select',
        default: 'EQUITY',
        options: [
          { value: 'EQUITY', label: 'Equity' },
          { value: 'DEBT', label: 'Debt' },
          { value: 'HYBRID', label: 'Hybrid' },
          { value: 'INDEX', label: 'Index' },
          { value: 'ELSS', label: 'ELSS' },
          { value: 'OTHER', label: 'Other' },
        ],
      },
      {
        name: 'mode',
        label: 'Investment mode',
        type: 'select',
        default: 'LUMPSUM',
        options: [
          { value: 'LUMPSUM', label: 'Lump sum' },
          { value: 'SIP', label: 'SIP' },
        ],
        hint: 'A SIP is a schedule; each instalment is recorded as its own purchase.',
      },
      // Only a SIP has a schedule, so these stay hidden for a lump sum.
      {
        name: 'sip_frequency',
        label: 'SIP frequency',
        type: 'select',
        default: 'MONTHLY',
        showWhen: { mode: ['SIP'] },
        options: [
          { value: 'MONTHLY', label: 'Monthly' },
          { value: 'WEEKLY', label: 'Weekly' },
          { value: 'FORTNIGHTLY', label: 'Fortnightly' },
          { value: 'QUARTERLY', label: 'Quarterly' },
        ],
      },
      {
        name: 'sip_amount',
        label: 'Amount per instalment',
        type: 'number',
        decimals: 2,
        showWhen: { mode: ['SIP'] },
        hint: 'Used to work out the instalments due since the start date.',
      },
      {
        name: 'sip_end_date',
        label: 'SIP end date',
        type: 'date',
        showWhen: { mode: ['SIP'] },
        hint: 'Leave blank while the SIP is still running.',
      },
    ],
  },

  FIXED_DEPOSIT: {
    label: 'Fixed deposits',
    blurb: 'Bank or company FD',
    nameLabel: 'Deposit name',
    namePlaceholder: 'e.g. HDFC 5 year FD',
    // An FD has no units; the principal is the whole position.
    principal: { label: 'Principal amount', decimals: 2 },
    detail: [
      { name: 'institution', label: 'Bank or institution', required: true, placeholder: 'e.g. HDFC Bank' },
      {
        name: 'interest_rate',
        label: 'Interest rate (% per year)',
        type: 'number',
        required: true,
        decimals: 3,
        max: 100,
        placeholder: '7.10',
      },
      // Anchors the opening transaction and the position date, so it is fixed once created.
      { name: 'start_date', label: 'Start date', type: 'date', required: true, immutable: true },
      { name: 'maturity_date', label: 'Maturity date', type: 'date', required: true },
      {
        name: 'payout_frequency',
        label: 'Interest payout',
        type: 'select',
        default: 'CUMULATIVE',
        options: [
          { value: 'CUMULATIVE', label: 'Cumulative (reinvested)' },
          { value: 'MONTHLY', label: 'Monthly payout' },
          { value: 'QUARTERLY', label: 'Quarterly payout' },
          { value: 'HALF_YEARLY', label: 'Half-yearly payout' },
          { value: 'YEARLY', label: 'Yearly payout' },
        ],
      },
      {
        name: 'compounding_per_year',
        label: 'Compounding per year',
        type: 'number',
        decimals: 0,
        default: '4',
        hint: 'Indian banks compound quarterly by convention.',
      },
    ],
  },

  // Stored under the GOLD category value, which now covers any metal - see the
  // note on `Category.GOLD` in the backend model.
  GOLD: {
    label: 'Commodities',
    blurb: 'Gold or silver — physical, digital, ETF or bond',
    nameLabel: 'Description',
    namePlaceholder: 'e.g. 22K chain — Ahmedabad',
    // Weight in grams, at a rate quoted per 10 grams: see goldRate.js. The
    // labels here are the fallback for a holding measured in units.
    quantity: { label: 'Quantity', decimals: 4, placeholder: '10' },
    price: { label: 'Purchase rate', decimals: 2 },
    currentPrice: { label: 'Current rate', hint: 'Optional — you can add this later.' },
    charges: { label: 'Making charges / GST', hint: 'Included in your cost.' },
    detail: [
      {
        name: 'metal',
        label: 'Metal',
        type: 'select',
        default: 'GOLD',
        options: [
          { value: 'GOLD', label: 'Gold' },
          { value: 'SILVER', label: 'Silver' },
        ],
        // Decides which spot market the rate comes from, and which purities
        // are on offer below.
        hint: 'Holdings of the same metal share one rate per gram.',
      },
      {
        name: 'form',
        label: 'Form',
        type: 'select',
        default: 'PHYSICAL',
        // A sovereign bond is a gold instrument; there is no silver equivalent.
        optionsFor: (detail) =>
          [
            { value: 'PHYSICAL', label: 'Physical' },
            { value: 'DIGITAL', label: 'Digital' },
            { value: 'ETF', label: 'ETF' },
            ...(detail?.metal === 'SILVER'
              ? []
              : [{ value: 'SGB', label: 'Sovereign gold bond' }]),
          ],
      },
      {
        name: 'unit',
        label: 'Measured in',
        type: 'select',
        default: 'GRAM',
        options: [
          { value: 'GRAM', label: 'Grams' },
          { value: 'UNIT', label: 'Units' },
        ],
        // An ETF or bond is held in units; everything else is weighed.
        hint: 'Physical and digital gold are held by weight.',
      },
      // An ETF or sovereign bond is a listed instrument, so it can be priced
      // exactly. Physical and digital gold cannot, and use a reference price.
      {
        name: 'symbol',
        label: 'Fund or bond',
        type: 'security',
        securityKind: 'ETF,EQUITY',
        uppercase: true,
        placeholder: 'Search, e.g. Gold BeES or Silver BeES',
        showWhen: { form: ['ETF', 'SGB'] },
        hint: 'Picking it here means the refresh gets the exact market price.',
      },
      {
        name: 'isin',
        label: 'ISIN',
        readOnly: true,
        placeholder: 'From the listing',
        showWhen: { form: ['ETF', 'SGB'] },
      },
      {
        name: 'purity',
        label: 'Purity',
        type: 'select',
        default: '',
        showWhen: { form: ['PHYSICAL', 'DIGITAL'] },
        // Carats for gold, fineness for silver - the two are quoted differently
        // on the bill, and the rate is scaled by whichever is recorded.
        optionsFor: (detail) =>
          detail?.metal === 'SILVER'
            ? [
                { value: '', label: 'Not sure — assume pure' },
                { value: '999', label: '999 — fine silver' },
                { value: '925', label: '925 — sterling' },
                { value: '900', label: '900 — coin silver' },
              ]
            : [
                { value: '', label: 'Not sure — assume pure' },
                { value: '24K', label: '24K / 999 — pure' },
                { value: '22K', label: '22K / 916 — most jewellery' },
                { value: '18K', label: '18K / 750' },
              ],
        // The rate is for the pure metal, so this is what stops 22K jewellery
        // being valued at the 24K price.
        hint: 'Used to value the holding: 22K gold is worth 22/24 of the pure rate.',
      },
    ],
  },
};

export const CATEGORY_ORDER = ['STOCK', 'MUTUAL_FUND', 'FIXED_DEPOSIT', 'GOLD'];

export function defaultDetail(category) {
  return CATEGORY_SCHEMA[category].detail.reduce((acc, field) => {
    acc[field.name] = field.default ?? '';
    return acc;
  }, {});
}

/**
 * The choices for a select, which for some fields depend on the others: silver
 * has no sovereign bond, and is graded in fineness rather than carats.
 */
export const optionsOf = (field, detail) =>
  field.optionsFor ? field.optionsFor(detail) : field.options;
