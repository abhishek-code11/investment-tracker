/**
 * Rates of return for a *filtered subset*, and only for that.
 *
 * Everywhere else the server owns the numbers. It cannot own this one: a rate
 * is not an average and cannot be added up, so a subtotal over whatever the
 * user has filtered to has to be re-solved from the underlying cash flows —
 * and re-solving on the server would mean a round trip on every dropdown
 * change, which is the whole reason this report filters in the browser.
 *
 * So the server ships each row's flows and its own definitions, and these
 * functions apply the same formulas to a subset. With no filter applied the
 * result must equal the server's own portfolio figure; that equality is
 * asserted in returns.test.js and is what makes this exception defensible.
 *
 * These return *rates* (percentages), never money. Nothing here touches a
 * rupee figure that gets displayed.
 */

const MS_PER_DAY = 86400000;
const DAYS_PER_YEAR = 365;

/** Matches the server's bisection bounds so both land on the same root. */
const RATE_LOW = -0.999999;
const RATE_HIGH = 1000;
const BRACKET_TOLERANCE = 1e-9;
const ITERATIONS = 200;

const parseFlows = (flows) =>
  (flows || [])
    .map(([when, amount]) => [Date.parse(when), Number(amount)])
    .filter(([when, amount]) => Number.isFinite(when) && Number.isFinite(amount) && amount !== 0)
    .sort((a, b) => a[0] - b[0]);

function npv(rate, flows, start) {
  let total = 0;
  for (const [when, amount] of flows) {
    const years = (when - start) / (MS_PER_DAY * DAYS_PER_YEAR);
    total += amount / (1 + rate) ** years;
  }
  return total;
}

/** Days between two ISO dates. */
export const daysBetween = (from, to) =>
  Math.round((Date.parse(to) - Date.parse(from)) / MS_PER_DAY);

/**
 * Compound annual growth. Null rather than a misleading number when the period
 * is too short to annualise, matching the server's floor.
 */
export function cagr(cost, value, days, floorDays) {
  if (!(days >= floorDays) || !(cost > 0) || !(value > 0)) return null;
  return ((value / cost) ** (DAYS_PER_YEAR / days) - 1) * 100;
}

/**
 * The annual rate that balances dated cash flows.
 *
 * Bisection, like the server: it cannot diverge, and it cannot land on the
 * wrong root of a series that changes sign more than once.
 */
export function xirr(flows, floorDays) {
  const dated = parseFlows(flows);
  if (dated.length < 2) return null;

  const start = dated[0][0];
  const span = (dated[dated.length - 1][0] - start) / MS_PER_DAY;
  if (!(span >= floorDays)) return null;

  // Money has to have gone both ways, or no rate can balance the series.
  if (!dated.some(([, a]) => a < 0) || !dated.some(([, a]) => a > 0)) return null;

  let low = RATE_LOW;
  let high = RATE_HIGH;
  let atLow = npv(low, dated, start);
  if (!Number.isFinite(atLow) || atLow * npv(high, dated, start) > 0) return null;

  let middle = (low + high) / 2;
  for (let index = 0; index < ITERATIONS; index += 1) {
    middle = (low + high) / 2;
    const value = npv(middle, dated, start);
    if (high - low < BRACKET_TOLERANCE) break;
    if (value * atLow < 0) {
      high = middle;
    } else {
      low = middle;
      atLow = value;
    }
  }
  return middle * 100;
}

/**
 * All three measures for a set of report rows, by the server's own formulas.
 *
 * `simple` is a ratio of sums and needs nothing but the totals. `compound`
 * annualises those totals from the earliest date money went in — the same
 * definition the server uses for the whole portfolio. `xirr` re-solves the
 * merged flows.
 */
export function groupReturns(rows, { asOf, floorDays = 90 } = {}) {
  const sum = (key) => rows.reduce((total, row) => total + Number(row[key] || 0), 0);
  const cost = sum('invested');
  const gain = sum('total_gain');
  const value = sum('compound_value');

  const flows = rows.flatMap((row) => row.flows || []);
  const earliest = flows.reduce(
    (first, [when]) => (first === null || when < first ? when : first),
    null,
  );
  const days = earliest && asOf ? daysBetween(earliest, asOf) : 0;

  return {
    simple: cost ? (gain / cost) * 100 : null,
    compound: cagr(cost, value, days, floorDays),
    xirr: xirr(flows, floorDays),
    invested: cost,
    value: sum('current_value'),
    gain,
  };
}
