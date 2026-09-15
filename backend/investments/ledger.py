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
):
    """Add units to a position."""
    transaction = Transaction.objects.create(
        investment=investment,
        kind=TransactionKind.BUY,
        txn_date=txn_date,
        quantity=quantity,
        price_per_unit=price_per_unit,
        charges=charges,
        amount=metrics.money(quantity * price_per_unit + charges),
        notes=notes,
        external_ref=external_ref,
        created_by=user,
    )
    sync_opened_on(investment)
    return transaction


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
