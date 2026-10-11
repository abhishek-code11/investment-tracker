"""Financial calculations. The single source of truth for every number the UI shows.

Cost basis method: **per-lot FIFO**. Every BUY is a lot (`build_lots`); a SELL
either names the lot it comes out of (`Transaction.source_lot`) or consumes the
oldest lots first, and only lots that existed on the sale date can be consumed.

Every returned figure carries enough context for the UI to tell the user where
it came from: `valuation_source` says whether a current value is a real price
mark, a formula, or just the purchase cost standing in for one.
"""

import math
from datetime import date
from decimal import Context, Decimal, ROUND_HALF_UP

from .models import Category, PayoutFrequency, Status

#: Rounding to paise must never be the thing that fails. The default context
#: carries 28 significant digits, and `quantize` raises once a value needs more
#: - so one nonsense row (a deposit maturing in the year 2400, say) took out
#: every list it appeared on with a 500 instead of just looking absurd.
#: 60 digits is past any figure a real portfolio can reach.
MONEY_CONTEXT = Context(prec=60, rounding=ROUND_HALF_UP)

ZERO = Decimal("0")
ONE = Decimal("1")

#: Within one day: buy, then the adjustments, then sell. A same-day purchase
#: stays available to a same-day sale however the broker ordered the rows, and
#: an adjustment lands after the day's purchases and before the day's sales.
_REPLAY_ORDER = {"BUY": 0, "SPLIT": 1, "DEMERGE": 2, "SELL": 3}

#: Kinds that adjust a position without money moving. Kept as strings so this
#: module stays free of model imports, which is what lets it be unit-tested on
#: plain objects.
_ADJUSTMENTS = frozenset({"SPLIT", "DEMERGE"})
CENT = Decimal("0.01")
MICRO = Decimal("0.000001")
HUNDRED = Decimal("100")
DAYS_PER_YEAR = Decimal("365")


def money(value):
    """Round to paise. Every amount leaving this module goes through here."""
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP, context=MONEY_CONTEXT)


def qty(value):
    """Round to the unit precision the database stores, so the API type is stable."""
    return Decimal(value or 0).quantize(MICRO, rounding=ROUND_HALF_UP)


def units_text(value):
    """A quantity for a sentence: "10", not "1E+1".

    `Decimal("10.000000").normalize()` is `1E+1`, which is the right number and
    the wrong thing to show somebody who typed 10. The `f` format undoes the
    exponent that normalising introduced.
    """
    return f"{Decimal(value).normalize():f}"


def _rate(value):
    """A percentage to two places. Adding zero collapses Decimal's negative
    zero, so a nil return reads as 0.00 rather than -0.00."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP) + ZERO


def _pct(numerator, denominator):
    if not denominator:
        return None
    return _rate(Decimal(numerator) / Decimal(denominator) * HUNDRED)


# --- Holding period -------------------------------------------------------


def holding_period(start, end=None):
    """Days held plus a human label such as "2 years 3 months"."""
    end = end or date.today()
    days = (end - start).days
    if days < 0:
        days = 0

    years, remainder = divmod(days, 365)
    months = remainder // 30
    if months >= 12:  # 364 leftover days would otherwise read "12 months"
        years += 1
        months = 0
    parts = []
    if years:
        parts.append(f"{years} year{'s' if years > 1 else ''}")
    if months:
        parts.append(f"{months} month{'s' if months > 1 else ''}")
    if not parts:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    return {"days": days, "years": round(days / 365, 2), "label": " ".join(parts)}


# --- Rate of return -------------------------------------------------------

#: Annualising a period shorter than this says more about the calendar than the
#: investment: a 3% move over a fortnight reads as +100% a year.
MIN_ANNUALISE_DAYS = 90

#: Bisection bounds for the internal rate of return. -99.9999% is "essentially
#: everything went"; 100000% is past any real return. Both ends exist so that a
#: bracket is found whenever one exists at all.
#: The solve itself runs in floats - see xirr() - so these are floats.
IRR_LOW = -0.999999
IRR_HIGH = 1000.0
IRR_TOLERANCE = 1e-8
IRR_ITERATIONS = 200


def annualised_pct(cost, value, days):
    """Compound annual growth: the one rate that turns `cost` into `value`.

    Assumes the whole of `cost` went in on day one. Exactly true for a single
    purchase, and a fiction for anything bought more than once - which is what
    `xirr` is for.
    """
    if days < MIN_ANNUALISE_DAYS or Decimal(cost) <= 0 or Decimal(value) <= 0:
        return None
    try:
        # In floats, like xirr: the answer is reported to two decimal places and
        # Decimal's fractional power is the most expensive call in the module.
        growth = float(value) / float(cost)
        return _rate((growth ** (365.0 / days) - 1.0) * 100.0)
    except (ArithmeticError, ValueError):
        return None


def _npv(rate, series):
    """What the flows are worth today, discounted at an annual rate.

    `series` is (years_from_start, amount) in floats, prepared once by `xirr`.
    """
    total = 0.0
    base = 1.0 + rate
    for years, amount in series:
        discount = base ** years
        # A long series at the bottom of the bracket underflows the discount to
        # zero; the present value there is unbounded, and inf keeps the sign
        # test meaningful instead of raising.
        total += amount / discount if discount else math.copysign(math.inf, amount)
    return total


def xirr(flows):
    """The annual rate that balances a set of dated cash flows, or None.

    This is the measure that copes with money going in more than once. Twelve
    SIP instalments are twelve different holding periods; any single-period
    formula has to pretend they are one, and overstates the return by treating
    last month's money as if it had been invested from the start.

    Solved by bisection rather than Newton-Raphson: a few dozen more iterations
    for a method that cannot diverge or land on the wrong root of a series that
    changes sign more than once. The bisection runs in floats - the answer is
    reported to two decimal places, and Decimal's fractional powers cost about
    fifty times as much per iteration for precision nothing reads.

    None when there is no rate to find - fewer than two flows, all the money
    going the same way, or too short a period to annualise honestly.
    """
    dated = sorted((when, Decimal(amount)) for when, amount in flows if amount)
    if len(dated) < 2:
        return None
    start = dated[0][0]
    if (dated[-1][0] - start).days < MIN_ANNUALISE_DAYS:
        return None
    # Money must have gone both ways, or no rate can balance the series.
    if not (any(a < 0 for _, a in dated) and any(a > 0 for _, a in dated)):
        return None

    series = [(float((when - start).days) / 365.0, float(amount)) for when, amount in dated]
    low, high = IRR_LOW, IRR_HIGH
    at_low = _npv(low, series)
    if at_low * _npv(high, series) > 0:
        return None  # not bracketed: no sign change between the bounds

    middle = (low + high) / 2
    for _ in range(IRR_ITERATIONS):
        middle = (low + high) / 2
        value = _npv(middle, series)
        if abs(value) < IRR_TOLERANCE or (high - low) < IRR_TOLERANCE:
            break
        if value * at_low < 0:
            high = middle
        else:
            low, at_low = middle, value
    return _rate(middle * 100.0)


def transaction_flows(transactions, as_of):
    """Purchases as money out, sales as money in, dated."""
    flows = []
    for txn in transactions:
        if txn.txn_date > as_of or txn.kind in _ADJUSTMENTS:
            continue
        flows.append((txn.txn_date, -txn.amount if txn.kind == "BUY" else txn.amount))
    return flows


def returns(total_invested, total_gain, total_value, days, flows):
    """The same performance by three measures, because they answer different
    questions and disagreeing is the point.

    - **simple** ignores time entirely: what fraction of the money you put in
      has come back. This is what people mean by "how much did I make".
    - **compound** annualises that as if the whole sum went in on day one.
      Right for one purchase; optimistic to the point of meaningless for a SIP.
    - **xirr** solves for the rate that actually balances the dated cash flows.
      The one to trust once money has gone in more than once.
    """
    return {
        "simple": _pct(total_gain, total_invested),
        "compound": annualised_pct(total_invested, total_value, days),
        "xirr": xirr(flows),
    }


#: What the UI needs to label and explain the three, without hard-coding copy.
RETURN_BASES = [
    {
        "key": "simple",
        "label": "Simple",
        "note": "Total gain as a share of what you put in. Ignores how long it was held.",
    },
    {
        "key": "compound",
        "label": "Compound (CAGR)",
        "note": (
            "Annualised as if the whole amount went in on the first day. Accurate for a "
            "single purchase; overstates anything bought in instalments."
        ),
    },
    {
        "key": "xirr",
        "label": "XIRR",
        "note": (
            "Annualised over the actual dates money moved. The right measure for SIPs, "
            "top-ups and partial sales."
        ),
    },
]


# --- Ledger walk ----------------------------------------------------------


def build_lots(transactions):
    """Each purchase as a lot, with how much of it is left after every sale.

    Lots are what make a specific purchase sellable and correctable on its own:
    a sale can name the lot it came out of, and anything unnamed comes off the
    oldest purchases first.

    `sales` records which lots each sale *actually* drew on. That is not a
    detail: a FIFO sale does not necessarily consume the first purchase, because
    an earlier sale may already have eaten it, and the holding period of a gain
    follows the units that left rather than the position's opening date.
    """
    # One chronological pass, because a split has to land *between* the sales
    # before it and the sales after it - the lots it multiplies are whichever
    # ones are open at that moment, and nothing else.
    #
    # Within a day the order is buy, then split, then sell. That keeps a
    # same-day purchase available to a same-day sale however the broker happened
    # to list the rows, and it is what makes a purchase unreachable from a sale
    # that predates it: the lot simply does not exist yet when the sale is
    # reached. (That used to need an explicit date guard, after a correction
    # which moved a purchase past the sale depending on it passed validation and
    # then broke the position it had just orphaned.)
    ordered = sorted(
        transactions, key=lambda t: (t.txn_date, _REPLAY_ORDER.get(t.kind, 3), t.id or 0)
    )

    lots = []
    by_id = {}
    oversold = ZERO
    sales = []

    for txn in ordered:
        if txn.kind == "BUY":
            lot = {
                "txn": txn,
                "quantity": txn.quantity,
                "remaining": txn.quantity,
                "cost_per_unit": (txn.amount / txn.quantity) if txn.quantity else ZERO,
            }
            lots.append(lot)
            if txn.id is not None:
                by_id[txn.id] = lot
            continue

        if txn.kind == "SPLIT":
            # No money moves and nothing is disposed of. Each open lot keeps its
            # own cost and its own acquisition date - which is the point, since
            # both the holding period and the cost basis follow the original
            # purchase, not the split.
            ratio = txn.ratio or ONE
            if ratio <= 0:
                continue
            for lot in lots:
                lot["quantity"] *= ratio
                lot["remaining"] *= ratio
                lot["cost_per_unit"] /= ratio
            continue

        if txn.kind == "DEMERGE":
            # The mirror of a split: the units are untouched, part of what they
            # cost left with the company spun off. Dating it on its own day is
            # what keeps an earlier sale's booked gain where it was - the cost
            # only drops for the sales that come after.
            kept = txn.ratio or ONE
            if kept <= 0:
                continue
            for lot in lots:
                lot["cost_per_unit"] *= kept
            continue

        if txn.kind != "SELL":
            continue

        outstanding = txn.quantity
        consumed = []

        def take(lot):
            nonlocal outstanding
            taken = min(outstanding, lot["remaining"])
            if taken <= 0:
                return
            lot["remaining"] -= taken
            outstanding -= taken
            consumed.append((lot, taken))

        named = by_id.get(getattr(txn, "source_lot_id", None))
        if named is not None:
            take(named)

        for lot in lots:  # oldest first
            if outstanding <= 0:
                break
            take(lot)

        oversold += outstanding
        sales.append({"sale": txn, "consumed": consumed, "unmatched": outstanding})

    return {"lots": lots, "oversold": oversold, "sales": sales}


def gain_pieces(sale, consumed):
    """A sale's booked gain, split across the purchases it actually drew on.

    One sale can straddle the long-term line - ten units held two years and
    five held two months - and tax follows the units, not the sale. Proceeds
    divide by quantity; the cost is each lot's own.

    The last piece takes the remainder rather than its own rounded share, so
    the pieces add back to the gain that was booked, to the paisa.
    """
    total = sum((quantity for _, quantity in consumed), ZERO)
    if total <= 0 or sale.realized_gain is None:
        return []

    pieces = []
    booked = sale.realized_gain
    running = ZERO
    for index, (lot, quantity) in enumerate(consumed):
        share = money(sale.amount * quantity / total)
        if index == len(consumed) - 1:
            gain = booked - running
        else:
            gain = money(share - lot["cost_per_unit"] * quantity)
            running += gain
        pieces.append(
            {
                "lot": lot["txn"],
                "quantity": quantity,
                "proceeds": share,
                "gain": gain,
            }
        )
    return pieces


def walk_ledger(transactions):
    """Replay the ledger and report the position it leaves behind."""
    lots = build_lots(transactions)["lots"]

    units = sum((lot["remaining"] for lot in lots), ZERO)
    basis = sum((lot["remaining"] * lot["cost_per_unit"] for lot in lots), ZERO)

    total_bought = ZERO
    total_sold_proceeds = ZERO
    realised = ZERO
    total_charges = ZERO

    for txn in transactions:
        if txn.kind in _ADJUSTMENTS:
            continue  # no money moved, so it belongs in no total here
        total_charges += txn.charges
        if txn.kind == "BUY":
            total_bought += txn.amount
        else:
            total_sold_proceeds += txn.amount
            if txn.realized_gain is not None:
                realised += txn.realized_gain
            elif txn.cost_basis is not None:
                realised += txn.amount - txn.cost_basis

    # Floating dust after a full exit would otherwise leave a stray paisa.
    if units <= Decimal("0.0000005"):
        units = ZERO
        basis = ZERO

    return {
        "units_held": units,
        "cost_basis_held": basis,
        "total_invested": total_bought,
        "total_proceeds": total_sold_proceeds,
        "realized_gain": realised,
        "total_charges": total_charges,
    }


def open_lots(transactions):
    """Purchases with units still unsold - what a sale can be drawn from."""
    return [lot for lot in build_lots(transactions)["lots"] if lot["remaining"] > 0]


def realise(transactions, quantity, price_per_unit, charges=ZERO, lot_id=None):
    """Work out what a sale books: which cost leaves, and what gain remains.

    `lot_id` sells a named purchase; without it the units come off the oldest
    purchases first, so selling the whole holding is just `quantity = all of it`.
    """
    lots = open_lots(transactions)
    available = sum((lot["remaining"] for lot in lots), ZERO)

    if available <= 0:
        raise ValueError("Nothing is held on this investment.")

    if lot_id is not None:
        lot = next((item for item in lots if item["txn"].id == lot_id), None)
        if lot is None:
            raise ValueError("That purchase has no units left to sell.")
        if quantity > lot["remaining"]:
            raise ValueError(
                f"That purchase only has {units_text(lot['remaining'])} units left."
            )
        consumed = [(lot, quantity)]
    else:
        if quantity > available:
            raise ValueError("Cannot sell more units than are held.")
        consumed = []
        outstanding = quantity
        for lot in lots:
            if outstanding <= 0:
                break
            taken = min(outstanding, lot["remaining"])
            consumed.append((lot, taken))
            outstanding -= taken

    cost_basis = money(sum((lot["cost_per_unit"] * taken for lot, taken in consumed), ZERO))
    proceeds = money(quantity * price_per_unit - charges)
    return {
        "cost_basis": cost_basis,
        "amount": proceeds,
        "realized_gain": money(proceeds - cost_basis),
        "units_remaining": available - quantity,
    }


def ledger_problem(transactions):
    """Why this set of transactions would not hold together, or None if it does.

    Run before saving a correction: an edit that would sell units the ledger no
    longer has must be refused rather than quietly producing a negative holding.
    """
    state = build_lots(transactions)
    if state["oversold"] > 0:
        return (
            f"That would leave {units_text(state['oversold'])} units sold that were "
            "never bought. Adjust the sales first."
        )

    for txn in transactions:
        if txn.kind == "SELL" and getattr(txn, "source_lot_id", None):
            lot = next(
                (item for item in state["lots"] if item["txn"].id == txn.source_lot_id), None
            )
            if lot is None:
                return "A sale points at a purchase that is no longer there."
    return None


def rebook_sales(transactions):
    """Recompute cost basis and gain on every sale, oldest first.

    Called after a correction: the figures frozen at sale time were derived
    from numbers that have since changed, so leaving them would report a gain
    the ledger no longer supports. Returns the sales whose figures moved.
    """
    ordered = sorted(transactions, key=lambda t: (t.txn_date, _REPLAY_ORDER.get(t.kind, 3), t.id or 0))
    history = []
    changed = []

    for txn in ordered:
        if txn.kind in ("BUY",) or txn.kind in _ADJUSTMENTS:
            history.append(txn)
            continue

        try:
            booked = realise(
                history,
                txn.quantity,
                txn.price_per_unit,
                txn.charges,
                lot_id=getattr(txn, "source_lot_id", None),
            )
        except ValueError:
            history.append(txn)
            continue

        if txn.cost_basis != booked["cost_basis"] or txn.realized_gain != booked["realized_gain"]:
            txn.cost_basis = booked["cost_basis"]
            txn.realized_gain = booked["realized_gain"]
            changed.append(txn)

        txn.amount = booked["amount"]
        history.append(txn)

    return changed


# --- Fixed deposit valuation ---------------------------------------------


def fd_value_at(principal, rate_percent, start, on_date, compounding_per_year, cumulative):
    """Estimated FD value on a date. Compound for cumulative, simple for payout."""
    if on_date <= start or principal <= 0 or rate_percent <= 0:
        return Decimal(principal)

    years = Decimal((on_date - start).days) / DAYS_PER_YEAR
    rate = Decimal(rate_percent) / HUNDRED

    if cumulative:
        n = Decimal(compounding_per_year or 1)
        return Decimal(principal) * (1 + rate / n) ** (n * years)
    return Decimal(principal) * (1 + rate * years)


def fixed_deposit_projection(detail, principal, on_date=None):
    """Principal, accrued/expected interest and maturity value for one FD.

    Everything here is an *estimate* derived from the contracted rate - it is
    tagged as such so the UI never shows it as a market value.
    """
    on_date = on_date or date.today()
    cumulative = detail.payout_frequency == PayoutFrequency.CUMULATIVE
    effective_date = min(on_date, detail.maturity_date)

    value_now = fd_value_at(
        principal, detail.interest_rate, detail.start_date, effective_date,
        detail.compounding_per_year, cumulative,
    )
    value_at_maturity = fd_value_at(
        principal, detail.interest_rate, detail.start_date, detail.maturity_date,
        detail.compounding_per_year, cumulative,
    )
    accrued = value_now - Decimal(principal)

    return {
        "principal": money(principal),
        "interest_accrued": money(accrued),
        "maturity_amount": money(value_at_maturity),
        "expected_interest": money(value_at_maturity - Decimal(principal)),
        # A payout FD hands interest over as cash; the deposit itself stays at par.
        "current_value": money(value_now if cumulative else principal),
        "income_received": money(0) if cumulative else money(accrued),
        "is_matured": on_date >= detail.maturity_date,
        "days_to_maturity": (detail.maturity_date - on_date).days,
        "tenure": holding_period(detail.start_date, detail.maturity_date),
    }


# --- Position summary -----------------------------------------------------


def summarise(investment, as_of=None, with_returns=True):
    """Every number the API reports for one investment.

    Expects `transactions` and `valuations` to be prefetched; it never queries.

    `with_returns=False` leaves the three rates of return unsolved. Only for
    callers that want the amounts alone - the value-over-time chart re-derives
    every holding at twelve month ends and reads none of the rates, and solving
    an XIRR it will throw away is the most expensive thing on that page.
    """
    as_of = as_of or date.today()
    # Filtering by date is what makes an as-of-then snapshot (the value-over-time
    # chart) correct rather than today's ledger wearing an old date.
    transactions = [t for t in investment.transactions.all() if t.txn_date <= as_of]
    ledger = walk_ledger(transactions)

    units = ledger["units_held"]
    invested_held = money(ledger["cost_basis_held"])

    # A position closed without a sale - lapsed, transferred, written off - keeps
    # its units in the ledger but is no longer held, so it must stop carrying a
    # current value into every total. Judged by date, not by status, so an
    # as-of-then snapshot still values it for the years it *was* open.
    if investment.closed_on is not None and investment.closed_on <= as_of:
        units = ZERO
        invested_held = money(0)
    total_invested = money(ledger["total_invested"])
    realized_gain = money(ledger["realized_gain"])
    income_received = ZERO

    valuation = None
    current_price = None
    estimated = False
    fd = None

    if investment.category == Category.FIXED_DEPOSIT:
        detail = getattr(investment, "fixed_deposit_detail", None)
        if detail and units > 0:
            fd = fixed_deposit_projection(detail, ledger["cost_basis_held"], as_of)
            current_value = fd["current_value"]
            income_received = fd["income_received"]
            estimated = True
            source = "ESTIMATED"
        else:
            fd = (
                fixed_deposit_projection(detail, ledger["total_invested"], as_of)
                if detail
                else None
            )
            current_value = money(0)
            source = "CLOSED"
    elif units <= 0:
        current_value = money(0)
        source = "CLOSED"
    else:
        valuation = next(
            (v for v in investment.valuations.all() if v.as_of <= as_of), None
        )
        if valuation is not None:
            current_price = valuation.price_per_unit
            current_value = money(units * current_price)
            source = valuation.source  # MANUAL or API
        else:
            # No price mark yet: show cost, and say so rather than inventing a gain.
            current_value = invested_held
            source = "COST"
            estimated = True

    unrealized_gain = money(current_value - invested_held)
    total_gain = money(unrealized_gain + realized_gain + income_received)
    end_date = min(investment.closed_on, as_of) if investment.closed_on else as_of
    held = holding_period(investment.opened_on, end_date)

    # What closing the position today would put in your pocket, which is the
    # flow that makes the series solvable for a rate.
    if with_returns:
        flows = transaction_flows(transactions, as_of)
        terminal = money(current_value + income_received)
        if terminal > 0:
            flows.append((as_of, terminal))

    return {
        "units_held": qty(units),
        "average_cost": money(invested_held / units) if units > 0 else ZERO,
        "invested": invested_held,
        "total_invested": total_invested,
        "current_value": current_value,
        "current_price": current_price,
        "unrealized_gain": unrealized_gain,
        "realized_gain": realized_gain,
        "income_received": money(income_received),
        # Profit already in hand - sales plus income. What the list shows as
        # "booked" beside the gain on what is still held.
        "booked_gain": money(realized_gain + income_received),
        "total_gain": total_gain,
        "total_proceeds": money(ledger["total_proceeds"]),
        "total_charges": money(ledger["total_charges"]),
        # The headline figure stays the simple one, so every existing caller
        # keeps its meaning; `returns` carries all three.
        "return_pct": _pct(total_gain, total_invested),
        "returns": (
            returns(
                total_invested,
                total_gain,
                money(current_value + realized_gain + income_received),
                held["days"],
                flows,
            )
            if with_returns
            else None
        ),
        "unrealized_return_pct": _pct(unrealized_gain, invested_held),
        "valuation_source": source,
        "valuation_date": valuation.as_of if valuation else None,
        "is_estimated": estimated,
        "holding_period": held,
        "fixed_deposit": fd,
    }


def portfolio_totals(summaries, flows=None, days=None):
    """Aggregate a list of per-investment summaries into portfolio figures.

    `flows` are every holding's cash flows merged, which is the only way to get
    a portfolio XIRR: rates cannot be averaged, they have to be re-solved over
    the combined series.
    """
    invested = money(sum(s["invested"] for s in summaries))
    total_invested = money(sum(s["total_invested"] for s in summaries))
    current_value = money(sum(s["current_value"] for s in summaries))
    realized = money(sum(s["realized_gain"] + s["income_received"] for s in summaries))
    unrealized = money(current_value - invested)
    total_gain = money(unrealized + realized)
    return {
        "invested": invested,
        "total_invested": total_invested,
        "current_value": current_value,
        "unrealized_gain": unrealized,
        "realized_gain": realized,
        "total_gain": total_gain,
        "return_pct": _pct(total_gain, total_invested),
        "returns": returns(
            total_invested,
            total_gain,
            money(current_value + realized),
            days if days is not None else 0,
            flows or [],
        ),
        "unrealized_return_pct": _pct(unrealized, invested),
    }


def closing_status(category):
    """Status a position moves to once the last unit leaves it."""
    return Status.MATURED if category == Category.FIXED_DEPOSIT else Status.SOLD
