"""Portfolio aggregation.

Every report is built from `metrics.summarise` so a number can never disagree
with the same number on the investment screen.
"""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Prefetch

from . import metrics
from .models import (
    Category,
    Investment,
    PayoutFrequency,
    Status,
    Transaction,
    TransactionKind,
    Valuation,
)

ZERO = Decimal("0")
_ONE_DAY = timedelta(days=1)


def loaded(queryset):
    """Attach everything `summarise` needs, in a fixed number of queries."""
    return queryset.select_related(
        "owner",
        "stock_detail",
        "mutual_fund_detail",
        "fixed_deposit_detail",
        "gold_detail",
    ).prefetch_related(
        # `source_lot` is followed by the churn report to date each sale's units;
        # joining it here keeps that a fixed query count rather than one per sale.
        Prefetch(
            "transactions",
            queryset=Transaction.objects.select_related("source_lot").order_by("txn_date", "id"),
        ),
        Prefetch("valuations", queryset=Valuation.objects.order_by("-as_of", "-id")),
    )


def summarise_all(investments, as_of=None):
    return [(inv, metrics.summarise(inv, as_of=as_of)) for inv in investments]


def investment_flows(investment, summary, as_of):
    """One holding's dated cash flows, with what closing it today would return."""
    flows = metrics.transaction_flows(
        [t for t in investment.transactions.all() if t.txn_date <= as_of], as_of
    )
    terminal = metrics.money(summary["current_value"] + summary["income_received"])
    if terminal > 0:
        flows.append((as_of, terminal))
    return flows


def merged_flows(pairs, as_of=None):
    """Every holding's cash flows in one series.

    A portfolio XIRR has to be re-solved over the combined flows: rates are not
    averages and cannot be added up, so summing per-holding figures would give
    a number that belongs to no portfolio.
    """
    as_of = as_of or date.today()
    flows = []
    for investment, summary in pairs:
        flows.extend(investment_flows(investment, summary, as_of))
    return flows


def portfolio(pairs, as_of=None):
    as_of = as_of or date.today()
    summaries = [summary for _, summary in pairs]
    earliest = min((inv.opened_on for inv, _ in pairs), default=as_of)
    totals = metrics.portfolio_totals(
        summaries,
        flows=merged_flows(pairs, as_of),
        days=(as_of - earliest).days,
    )
    totals["active_count"] = sum(1 for inv, _ in pairs if inv.status == Status.ACTIVE)
    totals["closed_count"] = sum(1 for inv, _ in pairs if inv.status != Status.ACTIVE)
    totals["investment_count"] = len(pairs)
    return totals


def by_category(pairs):
    """One row per category, including categories the user holds nothing in."""
    buckets = defaultdict(list)
    for investment, summary in pairs:
        buckets[investment.category].append((investment, summary))

    rows = []
    for value, label in Category.choices:
        group = buckets.get(value, [])
        totals = metrics.portfolio_totals([s for _, s in group]) if group else metrics.portfolio_totals([])
        ranked = sorted(
            (pair for pair in group if pair[1]["return_pct"] is not None),
            key=lambda pair: pair[1]["return_pct"],
        )
        rows.append(
            {
                "category": value,
                "label": label,
                "count": len(group),
                "active_count": sum(1 for inv, _ in group if inv.status == Status.ACTIVE),
                **totals,
                "best": _brief(ranked[-1]) if ranked else None,
                "worst": _brief(ranked[0]) if len(ranked) > 1 else None,
            }
        )
    return rows


def _brief(pair):
    investment, summary = pair
    return {
        "id": investment.id,
        "name": investment.name,
        "total_gain": summary["total_gain"],
        "return_pct": summary["return_pct"],
    }


def by_user(users_with_pairs):
    rows = []
    for user, pairs in users_with_pairs:
        totals = portfolio(pairs)
        rows.append(
            {
                "user_id": user.id,
                "username": user.username,
                "display_name": user.display_name or user.username,
                "is_active": user.is_active,
                "role": user.role,
                **totals,
            }
        )
    rows.sort(key=lambda row: row["current_value"], reverse=True)
    return rows


def value_timeline(investments, months=12, as_of=None):
    """Invested vs. portfolio value at each month end, oldest first.

    Re-derives each point from the ledger as it stood on that date, so a sale
    or a back-dated purchase shows up in the right month.
    """
    as_of = as_of or date.today()
    if not investments:
        return []

    points = []
    for offset in range(months - 1, -1, -1):
        point_date = _month_end(as_of, offset)
        relevant = [inv for inv in investments if inv.opened_on <= point_date]
        if not relevant and not points:
            continue
        # Amounts only: the chart plots three sums and reads no rate, so the
        # per-holding XIRR at each of twelve month ends is pure waste.
        summaries = [
            metrics.summarise(inv, as_of=point_date, with_returns=False) for inv in relevant
        ]
        totals = metrics.portfolio_totals(summaries)
        points.append(
            {
                "date": point_date,
                "invested": totals["invested"],
                "current_value": totals["current_value"],
                "realized_gain": totals["realized_gain"],
                # How much of that value is a stand-in rather than a price. A
                # holding with no valuation on or before this date is carried at
                # cost, and a chart that draws cost as market value invents a
                # flat stretch followed by a jump on the day the first price was
                # marked. The client needs this to say which part it is guessing.
                "estimated": metrics.money(
                    sum(
                        (
                            summary["current_value"]
                            for summary in summaries
                            if summary["valuation_source"] == "COST"
                        ),
                        ZERO,
                    )
                ),
            }
        )
    return points


def _month_end(anchor, months_back):
    """The last day of the month `months_back` before `anchor` (anchor itself for 0)."""
    if months_back == 0:
        return anchor
    year, month = anchor.year, anchor.month - months_back
    while month < 1:
        month += 12
        year -= 1
    next_month_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return date(next_month_year, next_month, 1) - _ONE_DAY


def history(pairs, limit=200):
    """Chronological record of money movements and what each one realised."""
    events = []
    for investment, _ in pairs:
        for txn in investment.transactions.all():
            events.append(
                {
                    "date": txn.txn_date,
                    "kind": txn.kind,
                    "investment_id": investment.id,
                    "investment_name": investment.name,
                    "category": investment.category,
                    "owner_name": investment.owner.display_name or investment.owner.username,
                    "quantity": txn.quantity,
                    "amount": txn.amount,
                    "realized_gain": txn.realized_gain,
                }
            )
    events.sort(key=lambda event: (event["date"], event["investment_id"]), reverse=True)
    return events[:limit]


def monthly_activity(pairs, months=12, as_of=None):
    """Per-month invested / withdrawn / realised, newest month last."""
    as_of = as_of or date.today()
    cutoff = _month_end(as_of, months - 1).replace(day=1)
    buckets = {}

    for investment, _ in pairs:
        for txn in investment.transactions.all():
            if txn.txn_date < cutoff:
                continue
            key = txn.txn_date.strftime("%Y-%m")
            bucket = buckets.setdefault(
                key, {"month": key, "invested": ZERO, "withdrawn": ZERO, "realized_gain": ZERO,
                      "buys": 0, "sells": 0}
            )
            if txn.kind == TransactionKind.BUY:
                bucket["invested"] += txn.amount
                bucket["buys"] += 1
            else:
                bucket["withdrawn"] += txn.amount
                bucket["realized_gain"] += txn.realized_gain or ZERO
                bucket["sells"] += 1

    return [buckets[key] for key in sorted(buckets)]


def visible_investments(user, owner_id=None, family_id=None):
    """The authorisation boundary for every read of investment data.

    Three scopes, widest last:

    - a member sees their own rows;
    - a family admin sees every row belonging to their own family, and cannot
      address any other family however they ask;
    - a super admin sees everything, optionally narrowed to one family.

    Both requested ids are *filters*, never grants: the scope is established
    first from who the caller is, and `owner_id` is applied afterwards so it can
    only ever narrow what that scope already allowed. Asking for an owner in
    someone else's family therefore yields an empty queryset - a 404 rather than
    a 403, so no row's existence leaks.
    """
    queryset = Investment.objects.all()

    if user.is_super_admin:
        if family_id:
            queryset = queryset.filter(owner__family_id=family_id)
    elif user.administers_family_id:
        # Pinned to their own family - a family_id from the request is ignored
        # rather than honoured, so it cannot be used to step sideways.
        queryset = queryset.filter(owner__family_id=user.administers_family_id)
    else:
        queryset = queryset.filter(owner=user)

    if owner_id:
        queryset = queryset.filter(owner_id=owner_id)
    return queryset


# --- Performance, for hold-or-sell decisions ------------------------------

#: Holding-period buckets, longest label first when rendered.
HOLDING_BUCKETS = [
    ("UP_TO_1M", "Up to 1 month", 0, 30),
    ("1M_TO_3M", "1 to 3 months", 31, 91),
    ("3M_TO_6M", "3 to 6 months", 92, 182),
    ("6M_TO_1Y", "6 months to 1 year", 183, 365),
    ("OVER_1Y", "More than 1 year", 366, None),
]


def bucket_for(days):
    for key, _, low, high in HOLDING_BUCKETS:
        if days >= low and (high is None or days <= high):
            return key
    return HOLDING_BUCKETS[-1][0]


BUCKET_ORDER = {key: index for index, (key, _, _, _) in enumerate(HOLDING_BUCKETS)}


def performance(pairs, as_of=None):
    """One row per holding and one per purchase lot, each with its return.

    A holding bought more than once spans several holding periods, so it carries
    `holding_buckets`: every period its open purchases fall into. Filtering on
    one period would otherwise hide a recent top-up behind the date of the first
    purchase - the holding would look older than half of it actually is.
    """
    as_of = as_of or date.today()
    holdings, lot_rows = [], []

    for investment, summary in pairs:
        held_days = summary["holding_period"]["days"]
        price = summary["current_price"]
        is_open = investment.status == Status.ACTIVE

        own_lots = []
        if is_open:
            for lot in metrics.open_lots(list(investment.transactions.all())):
                cost = metrics.money(lot["remaining"] * lot["cost_per_unit"])
                value = metrics.money(lot["remaining"] * price) if price is not None else cost
                gain = metrics.money(value - cost)
                period = metrics.holding_period(lot["txn"].txn_date, as_of)
                own_lots.append(
                    {
                        "id": f"{investment.id}-{lot['txn'].id}",
                        "investment_id": investment.id,
                        "lot_id": lot["txn"].id,
                        "name": investment.name,
                        "category": investment.category,
                        "category_display": investment.get_category_display(),
                        "owner_name": investment.owner.display_name or investment.owner.username,
                        "status": investment.status,
                        "opened_on": lot["txn"].txn_date,
                        "holding_period": period,
                        "holding_bucket": bucket_for(period["days"]),
                        "holding_buckets": [bucket_for(period["days"])],
                        "units_held": metrics.qty(lot["remaining"]),
                        "invested": cost,
                        "current_value": value,
                        "total_gain": gain,
                        "return_pct": (
                            (gain / cost * Decimal("100")).quantize(Decimal("0.01"))
                            if cost
                            else None
                        ),
                        "annualised_pct": metrics.annualised_pct(cost, value, period["days"]),
                        # One lot is one purchase, so its XIRR and its CAGR are
                        # the same figure by construction - there is only one
                        # date money went in. Both are offered anyway, so the
                        # basis selector does not have to special-case lots.
                        "returns": metrics.returns(
                            cost,
                            gain,
                            value,
                            period["days"],
                            [(lot["txn"].txn_date, -cost), (as_of, value)],
                        ),
                        # The inputs, not just the answers: a rate cannot be
                        # averaged, so a subtotal over whatever the user has
                        # filtered to has to be re-solved from the flows.
                        "compound_value": value,
                        "flows": [[lot["txn"].txn_date, -cost], [as_of, value]],
                        "valuation_source": summary["valuation_source"],
                        "purchases": 1,
                    }
                )
            lot_rows.extend(own_lots)

        overall_bucket = bucket_for(held_days)
        buckets = sorted(
            {row["holding_bucket"] for row in own_lots} or {overall_bucket},
            key=lambda key: BUCKET_ORDER[key],
        )
        lot_days = [row["holding_period"]["days"] for row in own_lots]

        holdings.append(
            {
                "id": investment.id,
                "name": investment.name,
                "category": investment.category,
                "category_display": investment.get_category_display(),
                "owner_name": investment.owner.display_name or investment.owner.username,
                "status": investment.status,
                "opened_on": investment.opened_on,
                "closed_on": investment.closed_on,
                "holding_period": summary["holding_period"],
                # The bucket of the position as a whole - its oldest units.
                "holding_bucket": overall_bucket,
                # Every bucket its open purchases fall into; what the filter uses.
                "holding_buckets": buckets,
                "shortest_hold": (
                    metrics.holding_period(as_of - timedelta(days=min(lot_days)), as_of)
                    if lot_days
                    else summary["holding_period"]
                ),
                "invested": summary["total_invested"],
                "current_value": summary["current_value"],
                "total_gain": summary["total_gain"],
                "return_pct": summary["return_pct"],
                "annualised_pct": metrics.annualised_pct(
                    summary["total_invested"],
                    summary["current_value"] + summary["realized_gain"] + summary["income_received"],
                    held_days,
                ),
                # Computed in `summarise` from this holding's own dated flows.
                "returns": summary["returns"],
                "compound_value": metrics.money(
                    summary["current_value"] + summary["realized_gain"]
                    + summary["income_received"]
                ),
                "flows": [
                    [when, amount] for when, amount in investment_flows(investment, summary, as_of)
                ],
                "valuation_source": summary["valuation_source"],
                "units_held": summary["units_held"],
                "purchases": sum(
                    1 for txn in investment.transactions.all() if txn.kind == TransactionKind.BUY
                ),
                "open_lots": len(own_lots),
            }
        )

    return {
        "as_of": as_of,
        # The whole-portfolio figures, solved over every holding's flows. A
        # filtered subset cannot have its own XIRR without a round trip, so the
        # client shows these unfiltered and labels them as such.
        "portfolio": portfolio(pairs, as_of=as_of),
        "return_bases": metrics.RETURN_BASES,
        "annualise_floor_days": metrics.MIN_ANNUALISE_DAYS,
        "buckets": [
            {"key": key, "label": label, "from_days": low, "to_days": high}
            for key, label, low, high in HOLDING_BUCKETS
        ],
        "holdings": sorted(holdings, key=lambda row: row["current_value"], reverse=True),
        "lots": sorted(lot_rows, key=lambda row: row["current_value"], reverse=True),
    }


def _add_months(day, months):
    """First of the month `months` after `day`'s month."""
    index = day.month - 1 + months
    return date(day.year + index // 12, index % 12 + 1, 1)


def maturities(pairs, months=None, as_of=None):
    """Active deposits by the month they pay out, so the money can be planned for.

    `months` is the window: 1 is this calendar month, 3 is this month and the
    next two, None is everything still to come. A deposit already past its
    maturity date but still marked active is reported apart as `overdue` - that
    money has arrived and is the most urgent to place.
    """
    as_of = as_of or date.today()
    until = _add_months(as_of, months) if months else None
    overdue, upcoming = [], []

    for investment, summary in pairs:
        fd = summary.get("fixed_deposit")
        if investment.status != Status.ACTIVE or fd is None:
            continue
        detail = investment.fixed_deposit_detail
        cumulative = detail.payout_frequency == PayoutFrequency.CUMULATIVE
        row = {
            "id": investment.id,
            "name": investment.name,
            "owner_name": investment.owner.display_name or investment.owner.username,
            "institution": detail.institution,
            "interest_rate": detail.interest_rate,
            "payout_frequency": detail.get_payout_frequency_display(),
            "start_date": detail.start_date,
            "maturity_date": detail.maturity_date,
            "days_to_maturity": fd["days_to_maturity"],
            "principal": fd["principal"],
            "maturity_amount": fd["maturity_amount"],
            # A payout deposit has handed its interest over along the way; what
            # lands at maturity is the principal. A cumulative one pays it all now.
            "amount_due": fd["maturity_amount"] if cumulative else fd["principal"],
        }
        if detail.maturity_date < as_of:
            overdue.append(row)
        elif until is None or detail.maturity_date < until:
            upcoming.append(row)

    by_month = defaultdict(list)
    for row in sorted(upcoming, key=lambda row: (row["maturity_date"], row["name"])):
        by_month[row["maturity_date"].strftime("%Y-%m")].append(row)

    def total(rows, field):
        return metrics.money(sum((row[field] for row in rows), ZERO))

    return {
        "as_of": as_of,
        "months": months,
        "count": len(upcoming),
        "principal": total(upcoming, "principal"),
        "amount_due": total(upcoming, "amount_due"),
        "overdue": sorted(overdue, key=lambda row: row["maturity_date"]),
        "overdue_amount_due": total(overdue, "amount_due"),
        "by_month": [
            {
                "month": month,
                "count": len(rows),
                "principal": total(rows, "principal"),
                "amount_due": total(rows, "amount_due"),
                "deposits": rows,
            }
            for month, rows in by_month.items()
        ],
    }
