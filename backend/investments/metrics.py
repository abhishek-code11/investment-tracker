"""Financial calculations. The single source of truth for every number the UI shows.

Cost basis method: **weighted average cost**.
    ponytail: average cost, not FIFO lots. Indian capital-gains tax is FIFO, so
    a tax report would need per-lot tracking (a `Lot` table fed by BUYs and
    consumed by SELLs). Average cost is exact for full exits and a documented
    approximation for partial ones - fine for a portfolio tracker, not for
    filing returns. Upgrade path is isolated to `realise()` below.

Every returned figure carries enough context for the UI to tell the user where
it came from: `valuation_source` says whether a current value is a real price
mark, a formula, or just the purchase cost standing in for one.
"""

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from .models import Category, PayoutFrequency, Status

ZERO = Decimal("0")
CENT = Decimal("0.01")
MICRO = Decimal("0.000001")
HUNDRED = Decimal("100")
DAYS_PER_YEAR = Decimal("365")


def money(value):
    """Round to paise. Every amount leaving this module goes through here."""
    return Decimal(value or 0).quantize(CENT, rounding=ROUND_HALF_UP)


def qty(value):
    """Round to the unit precision the database stores, so the API type is stable."""
    return Decimal(value or 0).quantize(MICRO, rounding=ROUND_HALF_UP)


def _pct(numerator, denominator):
    if not denominator:
        return None
    return (Decimal(numerator) / Decimal(denominator) * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)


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


# --- Ledger walk ----------------------------------------------------------


def build_lots(transactions):
    """Each purchase as a lot, with how much of it is left after every sale.

    Lots are what make a specific purchase sellable and correctable on its own:
    a sale can name the lot it came out of, and anything unnamed comes off the
    oldest purchases first.
    """
    ordered = sorted(transactions, key=lambda t: (t.txn_date, t.id or 0))

    lots = []
    by_id = {}
    for txn in ordered:
        if txn.kind != "BUY":
            continue
        lot = {
            "txn": txn,
            "quantity": txn.quantity,
            "remaining": txn.quantity,
            "cost_per_unit": (txn.amount / txn.quantity) if txn.quantity else ZERO,
        }
        lots.append(lot)
        if txn.id is not None:
            by_id[txn.id] = lot

    oversold = ZERO
    for txn in ordered:
        if txn.kind != "SELL":
            continue
        outstanding = txn.quantity

        named = by_id.get(getattr(txn, "source_lot_id", None))
        if named is not None:
            taken = min(outstanding, named["remaining"])
            named["remaining"] -= taken
            outstanding -= taken

        for lot in lots:  # oldest first
            if outstanding <= 0:
                break
            taken = min(outstanding, lot["remaining"])
            lot["remaining"] -= taken
            outstanding -= taken

        oversold += outstanding

    return {"lots": lots, "oversold": oversold}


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
                f"That purchase only has {lot['remaining'].normalize()} units left."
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
            f"That would leave {state['oversold'].normalize()} units sold that were "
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
    ordered = sorted(transactions, key=lambda t: (t.txn_date, t.id or 0))
    history = []
    changed = []

    for txn in ordered:
        if txn.kind == "BUY":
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


def summarise(investment, as_of=None):
    """Every number the API reports for one investment.

    Expects `transactions` and `valuations` to be prefetched; it never queries.
    """
    as_of = as_of or date.today()
    # Filtering by date is what makes an as-of-then snapshot (the value-over-time
    # chart) correct rather than today's ledger wearing an old date.
    transactions = [t for t in investment.transactions.all() if t.txn_date <= as_of]
    ledger = walk_ledger(transactions)

    units = ledger["units_held"]
    invested_held = money(ledger["cost_basis_held"])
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
        "total_gain": total_gain,
        "total_proceeds": money(ledger["total_proceeds"]),
        "total_charges": money(ledger["total_charges"]),
        "return_pct": _pct(total_gain, total_invested),
        "unrealized_return_pct": _pct(unrealized_gain, invested_held),
        "valuation_source": source,
        "valuation_date": valuation.as_of if valuation else None,
        "is_estimated": estimated,
        "holding_period": holding_period(investment.opened_on, end_date),
        "fixed_deposit": fd,
    }


def portfolio_totals(summaries):
    """Aggregate a list of per-investment summaries into portfolio figures."""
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
        "unrealized_return_pct": _pct(unrealized, invested),
    }


def closing_status(category):
    """Status a position moves to once the last unit leaves it."""
    return Status.MATURED if category == Category.FIXED_DEPOSIT else Status.SOLD
