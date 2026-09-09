"""Decision support for churning a portfolio: what to trim, hold, or harvest.

Three things drive a sensible sell decision, and none of them are visible on a
plain holdings list:

1. **Holding period, per purchase lot.** In India the tax on a gain depends on
   how long *those particular units* were held. Selling 20 days before a lot
   turns long-term can cost more in tax than the price move you were chasing.
2. **Realised gains already booked this financial year**, because the long-term
   equity exemption is an annual allowance - once it is used, the next rupee of
   gain is taxed.
3. **Concentration.** A position that has run up is also a position that has
   quietly become a larger share of the portfolio than intended.

Everything here is arithmetic on recorded data. It is informational, not tax or
investment advice: the rules below are the common cases, they change with each
Finance Act, and slab-rate outcomes depend on the individual's total income.
`assumptions()` returns exactly what was assumed so the numbers can be checked.
"""

from datetime import date, timedelta
from decimal import Decimal

from . import metrics
from .models import Category, SchemeType, Status

ZERO = Decimal("0")

#: India's financial year starts on 1 April.
FY_START_MONTH = 4

#: Long-term holding threshold in days, and the statutory flat rates where one
#: exists. `None` means the gain is taxed at the individual's slab rate, which
#: we cannot know, so no figure is offered rather than a fabricated one.
LONG_TERM_DAYS_EQUITY = 365
LONG_TERM_DAYS_OTHER = 730
STCG_RATE_EQUITY = Decimal("20")
LTCG_RATE = Decimal("12.5")

#: Annual exemption on long-term equity gains.
LTCG_EXEMPTION = Decimal("125000")

#: Fund categories treated as equity-oriented for holding-period purposes.
EQUITY_SCHEME_TYPES = {SchemeType.EQUITY, SchemeType.INDEX, SchemeType.ELSS}

#: A lot this close to turning long-term is worth waiting for.
NEARLY_LONG_TERM_DAYS = 60

#: A single holding above this share of the portfolio is worth a second look.
CONCENTRATION_LIMIT_PCT = Decimal("20")

#: A price older than this makes any sell decision guesswork.
STALE_PRICE_DAYS = 7


def financial_year(on=None):
    """The Indian financial year containing a date."""
    on = on or date.today()
    start_year = on.year if on.month >= FY_START_MONTH else on.year - 1
    start = date(start_year, FY_START_MONTH, 1)
    end = date(start_year + 1, FY_START_MONTH, 1) - timedelta(days=1)
    return {
        "label": f"{start_year}-{str(start_year + 1)[-2:]}",
        "start": start,
        "end": end,
    }


def tax_profile(investment):
    """Holding-period threshold and applicable flat rates for one holding.

    Returns `long_term_days=None` when there is no long-term benefit at all.
    """
    category = investment.category

    if category == Category.FIXED_DEPOSIT:
        return {
            "long_term_days": None,
            "short_rate": None,
            "long_rate": None,
            "basis": "FD interest is income taxed at your slab rate, not a capital gain.",
            "equity_oriented": False,
        }

    if category == Category.STOCK:
        return {
            "long_term_days": LONG_TERM_DAYS_EQUITY,
            "short_rate": STCG_RATE_EQUITY,
            "long_rate": LTCG_RATE,
            "basis": "Listed equity: long-term after 12 months.",
            "equity_oriented": True,
        }

    if category == Category.MUTUAL_FUND:
        detail = getattr(investment, "mutual_fund_detail", None)
        scheme_type = getattr(detail, "scheme_type", None)
        if scheme_type in EQUITY_SCHEME_TYPES:
            return {
                "long_term_days": LONG_TERM_DAYS_EQUITY,
                "short_rate": STCG_RATE_EQUITY,
                "long_rate": LTCG_RATE,
                "basis": "Equity-oriented fund: long-term after 12 months.",
                "equity_oriented": True,
            }
        if scheme_type == SchemeType.DEBT:
            return {
                "long_term_days": None,
                "short_rate": None,
                "long_rate": None,
                "basis": "Debt fund: gains are taxed at your slab rate with no long-term benefit.",
                "equity_oriented": False,
            }
        # Hybrid and unclassified funds turn on the actual equity share, which
        # this app does not record. Say so instead of guessing a threshold.
        return {
            "long_term_days": None,
            "short_rate": None,
            "long_rate": None,
            "basis": (
                "Treatment depends on the fund's equity share, which is not recorded here. "
                "Check the scheme documents."
            ),
            "equity_oriented": False,
        }

    # Gold in every form: long-term after 24 months.
    return {
        "long_term_days": LONG_TERM_DAYS_OTHER,
        "short_rate": None,
        "long_rate": LTCG_RATE,
        "basis": "Gold: long-term after 24 months; short-term gains follow your slab rate.",
        "equity_oriented": False,
    }


def _lot_rows(pairs, as_of):
    """One row per open purchase lot, with what it would realise if sold today."""
    rows = []

    for investment, summary in pairs:
        if investment.status != Status.ACTIVE:
            continue

        price = summary["current_price"]
        profile = tax_profile(investment)
        priced = price is not None

        for lot in metrics.open_lots(list(investment.transactions.all())):
            units = lot["remaining"]
            cost = metrics.money(units * lot["cost_per_unit"])
            value = metrics.money(units * price) if priced else cost
            gain = metrics.money(value - cost)
            held = metrics.holding_period(lot["txn"].txn_date, as_of)

            threshold = profile["long_term_days"]
            if threshold is None:
                holding_class = "NO_LONG_TERM_BENEFIT"
                days_to_long_term = None
            elif held["days"] >= threshold:
                holding_class = "LONG_TERM"
                days_to_long_term = 0
            else:
                holding_class = "SHORT_TERM"
                days_to_long_term = threshold - held["days"]

            tax_now = _indicative_tax(gain, holding_class, profile)
            tax_long = (
                _indicative_tax(gain, "LONG_TERM", profile)
                if holding_class == "SHORT_TERM"
                else None
            )

            rows.append(
                {
                    "investment_id": investment.id,
                    "name": investment.name,
                    "category": investment.category,
                    "owner_name": investment.owner.display_name or investment.owner.username,
                    "lot_id": lot["txn"].id,
                    "purchased_on": lot["txn"].txn_date,
                    "units": metrics.qty(units),
                    "cost_per_unit": metrics.money(lot["cost_per_unit"]),
                    "current_price": price,
                    "cost": cost,
                    "value": value,
                    "unrealised_gain": gain,
                    "return_pct": (
                        (gain / cost * Decimal("100")).quantize(Decimal("0.01")) if cost else None
                    ),
                    "holding_period": held,
                    "holding_class": holding_class,
                    "days_to_long_term": days_to_long_term,
                    "tax_basis": profile["basis"],
                    "priced": priced,
                    "valuation_source": summary["valuation_source"],
                    "tax_if_sold_now": tax_now,
                    "tax_if_long_term": tax_long,
                    # What waiting is worth. Worked out here so the UI never
                    # subtracts one money figure from another of its own.
                    "tax_saved_by_waiting": (
                        metrics.money(tax_now - tax_long)
                        if tax_now is not None and tax_long is not None
                        else None
                    ),
                }
            )

    return rows


def _indicative_tax(gain, holding_class, profile):
    """Tax at the statutory flat rate, or None where the slab rate applies.

    The long-term equity exemption is an annual, portfolio-wide allowance, so it
    cannot be applied to a single lot here; it is reported separately.
    """
    if gain <= 0:
        return ZERO
    rate = profile["long_rate"] if holding_class == "LONG_TERM" else profile["short_rate"]
    if rate is None:
        return None
    return metrics.money(gain * rate / Decimal("100"))


def _realised_this_year(pairs, year):
    """Gains already booked in this financial year, split by holding period.

    The holding period is taken from the purchases each sale *actually* drew on,
    re-derived by replaying the ledger. Reading it off the position's opening
    date instead looks equivalent and is not: once an earlier sale has eaten the
    first purchase, a later FIFO sale comes out of a much newer lot, and dating
    it from the opening date reports a short-term gain as long-term - taxed at
    the wrong rate, and charged against an exemption it should not touch.

    A sale that spans two lots is split between them, because one sale really
    can be part long-term and part short.
    """
    short_term = ZERO
    long_term = ZERO
    equity_long_term = ZERO
    events = []

    for investment, _ in pairs:
        profile = tax_profile(investment)
        threshold = profile["long_term_days"]

        for record in metrics.build_lots(list(investment.transactions.all()))["sales"]:
            txn = record["sale"]
            if txn.realized_gain is None:
                continue
            if not (year["start"] <= txn.txn_date <= year["end"]):
                continue

            pieces = metrics.gain_pieces(txn, record["consumed"])
            if not pieces:
                # Nothing matched - an oversold ledger, which `ledger_problem`
                # refuses to create. Report the sale whole rather than dropping
                # a realised gain, dated from the position as the best available.
                pieces = [
                    {
                        "lot": None,
                        "quantity": txn.quantity,
                        "proceeds": txn.amount,
                        "gain": txn.realized_gain,
                    }
                ]

            for piece in pieces:
                bought_on = piece["lot"].txn_date if piece["lot"] else investment.opened_on
                days = (txn.txn_date - bought_on).days
                is_long = threshold is not None and days >= threshold
                gain = piece["gain"]

                if is_long:
                    long_term += gain
                    if profile["equity_oriented"]:
                        equity_long_term += gain
                else:
                    short_term += gain

                events.append(
                    {
                        "investment_id": investment.id,
                        "name": investment.name,
                        "category": investment.category,
                        "sold_on": txn.txn_date,
                        "purchased_on": bought_on,
                        "units": piece["quantity"],
                        "proceeds": piece["proceeds"],
                        "realized_gain": gain,
                        "holding_days": days,
                        "holding_class": "LONG_TERM" if is_long else "SHORT_TERM",
                    }
                )

    used = min(max(equity_long_term, ZERO), LTCG_EXEMPTION)
    return {
        "short_term": metrics.money(short_term),
        "long_term": metrics.money(long_term),
        "total": metrics.money(short_term + long_term),
        "equity_long_term": metrics.money(equity_long_term),
        "ltcg_exemption_limit": metrics.money(LTCG_EXEMPTION),
        "ltcg_exemption_used": metrics.money(used),
        "ltcg_exemption_remaining": metrics.money(LTCG_EXEMPTION - used),
        "events": sorted(events, key=lambda row: row["sold_on"], reverse=True),
    }


def _concentration(pairs):
    """Each open holding's share of the portfolio, largest first."""
    live = [
        (investment, summary)
        for investment, summary in pairs
        if investment.status == Status.ACTIVE and summary["current_value"] > 0
    ]
    total = sum((summary["current_value"] for _, summary in live), ZERO)
    if total <= 0:
        return {"total_value": metrics.money(0), "holdings": [], "flagged": []}

    holdings = [
        {
            "investment_id": investment.id,
            "name": investment.name,
            "category": investment.category,
            "value": summary["current_value"],
            "weight_pct": (summary["current_value"] / total * Decimal("100")).quantize(
                Decimal("0.01")
            ),
            "unrealised_gain": summary["unrealized_gain"],
            "return_pct": summary["return_pct"],
        }
        for investment, summary in live
    ]
    holdings.sort(key=lambda row: row["weight_pct"], reverse=True)

    return {
        "total_value": metrics.money(total),
        "holdings": holdings,
        "flagged": [row for row in holdings if row["weight_pct"] > CONCENTRATION_LIMIT_PCT],
        "limit_pct": CONCENTRATION_LIMIT_PCT,
    }


def _stale(pairs, as_of):
    """Holdings whose price is old enough to make a sell decision guesswork."""
    stale = []
    for investment, summary in pairs:
        if investment.status != Status.ACTIVE:
            continue
        marked = summary["valuation_date"]
        if summary["valuation_source"] == "COST":
            age = None
        elif marked is None:
            continue
        else:
            age = (as_of - marked).days
            if age <= STALE_PRICE_DAYS:
                continue
        stale.append(
            {
                "investment_id": investment.id,
                "name": investment.name,
                "category": investment.category,
                "valuation_source": summary["valuation_source"],
                "valuation_date": marked,
                "days_old": age,
            }
        )
    return stale


def analyse(pairs, as_of=None):
    """The whole churn picture, ready to render."""
    as_of = as_of or date.today()
    year = financial_year(as_of)
    lots = _lot_rows(pairs, as_of)

    gainers = [row for row in lots if row["unrealised_gain"] > 0]

    hold_a_little_longer = sorted(
        (
            row
            for row in gainers
            if row["holding_class"] == "SHORT_TERM"
            and row["days_to_long_term"] is not None
            and row["days_to_long_term"] <= NEARLY_LONG_TERM_DAYS
        ),
        key=lambda row: row["days_to_long_term"],
    )

    free_to_sell = sorted(
        (row for row in gainers if row["holding_class"] == "LONG_TERM"),
        key=lambda row: row["unrealised_gain"],
        reverse=True,
    )

    losses = sorted(
        (row for row in lots if row["unrealised_gain"] < 0),
        key=lambda row: row["unrealised_gain"],
    )

    concentration = _concentration(pairs)
    heavy = {row["investment_id"] for row in concentration["flagged"]}

    return {
        "as_of": as_of,
        "financial_year": year,
        "realised": _realised_this_year(pairs, year),
        "hold_a_little_longer": hold_a_little_longer,
        "free_to_sell": free_to_sell,
        "loss_harvest": losses,
        # A long-term lot in an oversized holding is the clearest trim candidate:
        # the gain is taxed at the lower rate and the weight needs reducing anyway.
        "trim_candidates": [row for row in free_to_sell if row["investment_id"] in heavy],
        "concentration": concentration,
        "stale_prices": _stale(pairs, as_of),
        "lots": sorted(lots, key=lambda row: row["value"], reverse=True),
        "assumptions": assumptions(),
    }


def assumptions():
    """Exactly what the figures above assume, so they can be checked."""
    return {
        "financial_year_starts": "1 April",
        "long_term_after": {
            "Listed equity and equity-oriented funds": f"{LONG_TERM_DAYS_EQUITY} days",
            "Gold in any form": f"{LONG_TERM_DAYS_OTHER} days",
            "Debt and hybrid funds": "no long-term benefit assumed",
            "Fixed deposits": "interest income, not a capital gain",
        },
        "rates": {
            "Equity short-term": f"{STCG_RATE_EQUITY}%",
            "Long-term (where a flat rate applies)": f"{LTCG_RATE}%",
            "Slab-rate cases": "not estimated, because it depends on your total income",
        },
        "ltcg_exemption": f"Rs {LTCG_EXEMPTION:,.0f} a year on long-term equity gains",
        "concentration_limit_pct": str(CONCENTRATION_LIMIT_PCT),
        "stale_after_days": STALE_PRICE_DAYS,
        "disclaimer": (
            "Informational only, not tax or investment advice. These are the common cases; "
            "rules change with each Finance Act and your own position may differ. Confirm "
            "with a qualified adviser before acting."
        ),
    }
