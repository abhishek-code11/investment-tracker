"""SIP instalments: working out what is due, and posting it.

A SIP is not a special kind of investment - it is a schedule that produces
ordinary BUY transactions on one position. That is why nothing else in the app
needed changing to support it: each instalment is its own purchase lot, with its
own date, cost and holding period.

Instalments are **proposed, never posted silently**. Money leaving your bank is
a fact, not an inference: a mandate can bounce, be paused, or be stopped, and an
app that invents transactions would quietly corrupt your returns. So the app
works out what is due, shows it, and posts it when you say so.
"""

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from . import metrics, prices
from .models import InvestmentMode, SipFrequency, TransactionKind

ZERO = Decimal("0")

#: A guard against a typo in the start date generating thousands of rows.
MAX_INSTALMENTS = 600


def _add_months(start, months):
    """Same day-of-month later on, clamped to months that are too short."""
    month_index = start.month - 1 + months
    year = start.year + month_index // 12
    month = month_index % 12 + 1
    day = min(start.day, monthrange(year, month)[1])
    return date(year, month, day)


def due_dates(start, frequency, until, end_date=None):
    """Every instalment date from `start` up to `until` (inclusive)."""
    last = min(until, end_date) if end_date else until
    if start > last:
        return []

    dates = []
    if frequency in {SipFrequency.WEEKLY, SipFrequency.FORTNIGHTLY}:
        step = timedelta(days=7 if frequency == SipFrequency.WEEKLY else 14)
        current = start
        while current <= last and len(dates) < MAX_INSTALMENTS:
            dates.append(current)
            current += step
        return dates

    months = 3 if frequency == SipFrequency.QUARTERLY else 1
    index = 0
    while len(dates) < MAX_INSTALMENTS:
        current = _add_months(start, index * months)
        if current > last:
            break
        dates.append(current)
        index += 1
    return dates


def pending(investment, as_of=None):
    """Instalments the schedule says are due but which are not recorded yet.

    An instalment already posted for a date is never proposed again, so running
    this twice cannot double-count a month.
    """
    as_of = as_of or date.today()
    detail = getattr(investment, "mutual_fund_detail", None)
    if detail is None or not detail.has_schedule:
        return []

    recorded = {
        txn.txn_date
        for txn in investment.transactions.all()
        if txn.kind == TransactionKind.BUY
    }

    return [
        due
        for due in due_dates(
            investment.opened_on, detail.sip_frequency, as_of, detail.sip_end_date
        )
        if due not in recorded
    ]


def schedule_summary(investment, as_of=None):
    """What the UI needs to describe the SIP and offer to catch it up."""
    detail = getattr(investment, "mutual_fund_detail", None)
    if detail is None or detail.mode != InvestmentMode.SIP:
        return None

    as_of = as_of or date.today()
    outstanding = pending(investment, as_of)
    posted = sum(
        1 for txn in investment.transactions.all() if txn.kind == TransactionKind.BUY
    )

    still_running = detail.sip_end_date is None or detail.sip_end_date >= as_of
    next_due = None
    if detail.has_schedule and still_running:
        upcoming = due_dates(
            investment.opened_on,
            detail.sip_frequency,
            as_of + timedelta(days=400),
            detail.sip_end_date,
        )
        next_due = next((due for due in upcoming if due > as_of), None)

    return {
        "frequency": detail.sip_frequency,
        "frequency_display": detail.get_sip_frequency_display(),
        "amount": detail.sip_amount,
        "started_on": investment.opened_on,
        "ends_on": detail.sip_end_date,
        "instalments_posted": posted,
        "pending_count": len(outstanding),
        "pending_dates": outstanding[:24],
        "pending_amount": (
            metrics.money(detail.sip_amount * len(outstanding)) if detail.sip_amount else ZERO
        ),
        "next_due_on": next_due,
        "has_schedule": detail.has_schedule,
    }


def _nav_on_or_before(history, on):
    """The NAV published on a date, or the most recent one before it.

    Funds do not publish on weekends and holidays, so an instalment dated on one
    settles at the previous published NAV.
    """
    candidates = [day for day in history if day <= on]
    if not candidates:
        return None
    return history[max(candidates)]


def build_instalments(investment, as_of=None):
    """Price each pending instalment against the NAV published on its date.

    Returns (rows, error). Rows carry the units each instalment buys, so what
    gets posted is what actually happened rather than today's NAV backdated.
    """
    outstanding = pending(investment, as_of)
    if not outstanding:
        return [], None

    detail = investment.mutual_fund_detail
    try:
        history = prices.fetch_nav_history(detail.scheme_code)
    except prices.PriceUnavailable as exc:
        return [], str(exc)

    rows = []
    for due in outstanding:
        nav = _nav_on_or_before(history, due)
        if nav is None:
            rows.append({"txn_date": due, "nav": None, "units": None, "amount": detail.sip_amount})
            continue
        rows.append(
            {
                "txn_date": due,
                "nav": nav,
                "units": (detail.sip_amount / nav).quantize(Decimal("0.000001")),
                "amount": metrics.money(detail.sip_amount),
            }
        )
    return rows, None


def catch_up(investment, user, as_of=None):
    """Record every instalment the schedule says is due but is not yet on file.

    Idempotent: an instalment already recorded for a date is never added again,
    so this is safe to call on every create, price refresh and scheduled run.

    Returns (count_added, error). A failure to reach the NAV feed is reported,
    never guessed around - an instalment priced at the wrong NAV would buy the
    wrong number of units and quietly corrupt the position.
    """
    rows, problem = build_instalments(investment, as_of)
    if problem:
        return 0, problem

    priced = [row for row in rows if row["units"]]
    if not priced:
        return 0, None

    from .models import Transaction  # local import: models imports nothing from here

    Transaction.objects.bulk_create(
        [
            Transaction(
                investment=investment,
                kind=TransactionKind.BUY,
                txn_date=row["txn_date"],
                quantity=row["units"],
                price_per_unit=row["nav"],
                charges=ZERO,
                amount=metrics.money(row["units"] * row["nav"]),
                notes="SIP instalment",
                created_by=user,
            )
            for row in priced
        ]
    )
    return len(priced), None


def first_instalment(scheme_code, amount, on):
    """Price the opening instalment, so a SIP needs no manual units or NAV.

    Someone setting up a SIP knows the amount and the date; the units follow
    from the NAV published on that date, and asking them to work it out by hand
    is asking them to make an arithmetic mistake.
    """
    history = prices.fetch_nav_history(scheme_code)
    nav = _nav_on_or_before(history, on)
    if nav is None:
        raise prices.PriceUnavailable(
            "No NAV was published on or before that start date. Check the date, or record the "
            "first purchase yourself."
        )
    return {"nav": nav, "units": (Decimal(amount) / nav).quantize(Decimal("0.000001"))}
