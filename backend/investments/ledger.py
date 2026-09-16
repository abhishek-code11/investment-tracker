"""Writing to the ledger.

One place where a purchase or a sale becomes rows. The API actions, the SIP
catch-up and the broker import all book money through here, so a partial sale
entered by hand and one read out of a tradebook cost exactly the same basis and
leave the position in the same state.

Nothing here reads the request: callers hand over facts, this works out what
they mean for the position.
"""

from decimal import Decimal

from . import metrics
from .models import Status, Transaction, TransactionKind

ZERO = Decimal("0")


def ledger_of(investment):
    """Transactions straight from the database, in ledger order.

    `investment` usually arrives with its transactions prefetched, and that
    cache is a snapshot from before this request wrote anything. Re-booking or
    deciding status from it would use figures that are already out of date.
    """
    return list(Transaction.objects.filter(investment=investment).order_by("txn_date", "id"))


def sync_opened_on(investment):
    """The position opens on its earliest purchase.

    Recording a forgotten earlier buy has to move the start date back with it,
    otherwise the holding period - and every return derived from it - would be
    measured from the wrong day.
    """
    earliest = (
        Transaction.objects.filter(investment=investment, kind=TransactionKind.BUY)
        .order_by("txn_date", "id")
        .values_list("txn_date", flat=True)
        .first()
    )
    if earliest and earliest != investment.opened_on:
        investment.opened_on = earliest
        investment.save(update_fields=["opened_on", "updated_at"])


def sync_status(investment, closed_on=None):
    """Keep status in step with the ledger.

    A sale that empties the position closes it; a correction that puts units
    back has to be able to reopen it again, otherwise fixing a typo would leave
    a live holding marked as sold.
    """
    held = metrics.walk_ledger(ledger_of(investment))["units_held"]

    if held > 0:
        if investment.status == Status.ACTIVE and investment.closed_on is None:
            return
        investment.status = Status.ACTIVE
        investment.closed_on = None
    else:
        if investment.status == Status.ACTIVE:
            investment.status = metrics.closing_status(investment.category)
        last_sale = (
            investment.transactions.filter(kind=TransactionKind.SELL)
            .order_by("-txn_date", "-id")
            .values_list("txn_date", flat=True)
            .first()
        )
        investment.closed_on = closed_on or last_sale or investment.closed_on

    investment.save(update_fields=["status", "closed_on", "updated_at"])


def record_buy(
    investment,
    *,
    txn_date,
    quantity,
    price_per_unit,
    charges=ZERO,
    notes="",
    user=None,
    external_ref="",
    amount=None,
):
    """Add units to a position.

    `amount` overrides the derived cost. Only a caller apportioning a known
    total across several purchases needs it - a demerger splitting one cost
    across the lots it came from - so that the parcels add back to that total
    exactly instead of drifting a paisa per parcel.
    """
    transaction = Transaction.objects.create(
        investment=investment,
        kind=TransactionKind.BUY,
        txn_date=txn_date,
        quantity=quantity,
        price_per_unit=price_per_unit,
        charges=charges,
        amount=metrics.money(quantity * price_per_unit + charges) if amount is None else amount,
        notes=notes,
        external_ref=external_ref,
        created_by=user,
    )
    sync_opened_on(investment)
    return transaction


def rebook(investment):
    """Recompute dependent sales, then bring status and dates back in step.

    Anything that moves a figure an earlier sale was priced from has to run
    this: the cost basis and gain frozen at sale time were derived from numbers
    that have just changed, and leaving them reports a profit the ledger no
    longer supports.
    """
    for sale in metrics.rebook_sales(ledger_of(investment)):
        sale.save(update_fields=["cost_basis", "realized_gain", "amount"])
    sync_status(investment)
    sync_opened_on(investment)


def record_split(
    investment,
    *,
    txn_date,
    ratio,
    notes="",
    user=None,
    external_ref="",
):
    """Multiply the units held, divide what each one cost.

    Not a trade: no money moves, nothing is disposed of and no gain is booked.
    Each open lot keeps its own acquisition date, so a holding split after three
    years is still held for three years - which is what the tax on it turns on.

    Quantity is a required, positive column on every row, and a split has no
    quantity of its own; it carries 1 and the real figure lives in `ratio`.
    """
    transaction = Transaction.objects.create(
        investment=investment,
        kind=TransactionKind.SPLIT,
        txn_date=txn_date,
        quantity=Decimal("1"),
        price_per_unit=ZERO,
        charges=ZERO,
        amount=ZERO,
        ratio=ratio,
        notes=notes,
        external_ref=external_ref,
        created_by=user,
    )
    return transaction


def open_lots_at(investment, on_date):
    """The purchases still holding units on a date, with their cost by then.

    Replaying only up to the date is what makes this the position *as it stood*:
    a sale that came later has not eaten into these lots yet, and an adjustment
    that came later has not moved their cost.
    """
    history = [txn for txn in ledger_of(investment) if txn.txn_date <= on_date]
    return [lot for lot in metrics.build_lots(history)["lots"] if lot["remaining"] > 0]


def record_demerger(parent, *, txn_date, child, units, cost_percent, user=None, notes=""):
    """Move part of a holding's cost into the shares it was demerged into.

    A demerger creates no cost, it divides cost that was already paid. The
    parent keeps the rest, and the shares received carry what left - so the two
    halves add back to what the holder actually spent, and neither is invented.

    Each parcel of the new company is booked against the purchase it came out
    of and **dated on that purchase's own day**, because the holding period of
    demerged shares runs from when the original shares were bought. That is not
    a nicety: it decides whether a sale is taxed as long term.

    The proportion is the one the company declares in its scheme of
    arrangement. Nothing here derives it - there is no feed for it, and a
    derived proportion is a derived capital gain.

    ponytail: the link between the two holdings is recorded in the notes on
    each, not as a foreign key. The cost, the dates and the audit trail all
    live in the rows; a key would buy navigation and cost an on_delete answer
    that is wrong either way. Add one when a screen actually needs to walk it.
    """
    lots = open_lots_at(parent, txn_date)
    if not lots:
        raise ValueError("Nothing was held on that date, so there is no cost to divide.")
    if not 0 < cost_percent < 100:
        raise ValueError("The share of cost moving across must be above 0 and below 100.")
    if units <= 0:
        raise ValueError("Say how many units of the new company were received.")

    kept = (Decimal("100") - Decimal(cost_percent)) / Decimal("100")
    held_units = sum((lot["remaining"] for lot in lots), ZERO)
    held_cost = metrics.money(sum((lot["remaining"] * lot["cost_per_unit"] for lot in lots), ZERO))
    moving = held_cost - metrics.money(held_cost * kept)

    label = notes or f"From the demerger of {parent.name} on {txn_date}"

    # Apportion across the lots, the last one taking the remainder rather than
    # its own rounded share, so the parcels add back to the stated totals
    # exactly - the rule `metrics.gain_pieces` already follows.
    spent, given = ZERO, ZERO
    for index, lot in enumerate(lots):
        last = index == len(lots) - 1
        lot_cost = lot["remaining"] * lot["cost_per_unit"]
        share = moving - spent if last else metrics.money(moving * lot_cost / held_cost)
        parcel = units - given if last else metrics.qty(units * lot["remaining"] / held_units)
        spent += share
        given += parcel
        if parcel <= 0:
            continue
        record_buy(
            child,
            txn_date=lot["txn"].txn_date,
            quantity=parcel,
            price_per_unit=metrics.qty(share / parcel),
            charges=ZERO,
            amount=share,
            notes=label,
            user=user,
            external_ref="",
        )

    demerger = Transaction.objects.create(
        investment=parent,
        kind=TransactionKind.DEMERGE,
        txn_date=txn_date,
        quantity=Decimal("1"),
        price_per_unit=ZERO,
        charges=ZERO,
        amount=ZERO,
        ratio=kept,
        notes=f"{cost_percent}% of cost moved to {child.name} on demerger",
        created_by=user,
    )

    # Sales already booked after this date were priced on cost that has just
    # left the holding. Sales before it are untouched, which is the whole point
    # of dating the event rather than editing the purchases.
    rebook(parent)
    sync_status(child)
    return demerger


def record_sell(
    investment,
    *,
    txn_date,
    quantity,
    price_per_unit,
    charges=ZERO,
    lot_id=None,
    notes="",
    user=None,
    external_ref="",
):
    """Sell part or all of a position.

    The realised gain and the cost consumed are worked out here and frozen onto
    the row: the purchase it came out of is never touched.
    """
    booked = metrics.realise(
        ledger_of(investment), quantity, price_per_unit, charges, lot_id=lot_id
    )
    transaction = Transaction.objects.create(
        investment=investment,
        kind=TransactionKind.SELL,
        txn_date=txn_date,
        quantity=quantity,
        price_per_unit=price_per_unit,
        charges=charges,
        amount=booked["amount"],
        cost_basis=booked["cost_basis"],
        realized_gain=booked["realized_gain"],
        source_lot_id=lot_id,
        notes=notes,
        external_ref=external_ref,
        created_by=user,
    )
    sync_status(investment, closed_on=txn_date)
    return transaction
