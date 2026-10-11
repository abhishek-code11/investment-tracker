"""Things worth telling somebody about, worked out from what is already known.

**There is no table of notifications.** They are derived from the ledger every
time they are asked for, in the same way a position is - which is what keeps a
notice from ever disagreeing with the page it points at. A stored notice goes
stale the moment a price moves or a trade is edited, and then the bell says one
thing while the holding says another.

What *is* stored is the only part the user owns: whether they have seen a
notice, and whether they have put it away (`NoticeState`). Each rule invents a
stable `key` for that, and decides its own granularity - a maturing deposit is
one notice for good, while SIP instalments falling due are a new notice each
time another one falls due, so dismissing this month's does not silence next
month's.

No I/O and no new arithmetic: every figure here comes from `metrics.summarise`
or `churn.analyse`, so a notice cannot quietly use a different number from the
report it came out of. The rules are the only thing this module adds, and each
one is a function of already-computed facts.
"""

from datetime import date
from decimal import Decimal

from . import churn, metrics, sip
from .models import Category, Status

ZERO = Decimal("0")

#: A run-up worth a word, and the window that makes it remarkable. A holding up
#: a fifth inside six months is doing something the yearly view would not show.
QUICK_GAIN_PCT = Decimal("15")
QUICK_GAIN_DAYS = 180

#: The other direction. No window: a fall this size is worth knowing about
#: whenever it happened.
SHARP_DROP_PCT = Decimal("-15")

#: A deposit this close to maturity needs a decision about what follows it.
MATURING_DAYS = 30

#: Valuations that came from a real price. A gain measured against cost because
#: no price was ever recorded is not a gain, and must not be announced as one.
PRICED_SOURCES = {"API", "MANUAL", "REFERENCE"}

#: Lower sorts first. Money about to be lost or locked in beats housekeeping.
PRIORITY = {
    "TAX_TIMING": 10,
    "MATURING": 20,
    "SIP_DUE": 30,
    "QUICK_GAIN": 40,
    "SHARP_DROP": 45,
    "LTCG_HEADROOM": 50,
    "CONCENTRATION": 60,
    "STALE_PRICE": 70,
}

#: What each kind is called in the UI's filter, in one place so the two agree.
KIND_LABELS = {
    "TAX_TIMING": "Tax timing",
    "MATURING": "Maturing",
    "SIP_DUE": "SIP due",
    "QUICK_GAIN": "Quick gain",
    "SHARP_DROP": "Sharp drop",
    "LTCG_HEADROOM": "Tax allowance",
    "CONCENTRATION": "Concentration",
    "STALE_PRICE": "Stale price",
}


def _notice(kind, key, tone, title, detail, *, investment=None, on=None, figures=()):
    """One notice.

    Amounts travel as `figures` - label plus a decimal string - and never
    inside `title` or `detail`. Money is rendered by `utils/format.js`, so a
    sentence with a number baked into it server-side is a number the client
    cannot group, localise, or show in the currency it shows everywhere else.
    """
    return {
        "key": key,
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "tone": tone,
        "title": title,
        "detail": detail,
        "figures": list(figures),
        "priority": PRIORITY[kind],
        "investment_id": investment.id if investment is not None else None,
        "owner_name": (
            investment.owner.display_name or investment.owner.username
            if investment is not None
            else None
        ),
        "on": on,
    }


def _figure(label, value):
    return {"label": label, "value": metrics.money(value)}


def _owner_suffix(investment, show_owner):
    """Whose holding it is - only where the reader has more than their own."""
    if not show_owner:
        return ""
    return f" · {investment.owner.display_name or investment.owner.username}"


# --- The rules ------------------------------------------------------------


def _movers(pairs, show_owner):
    """Holdings that have moved far enough to be worth a word."""
    for investment, summary in pairs:
        if investment.status != Status.ACTIVE:
            continue
        if summary["valuation_source"] not in PRICED_SOURCES:
            continue
        change = summary["unrealized_return_pct"]
        if change is None:
            continue

        period = summary["holding_period"] or {}
        days, label = period.get("days"), period.get("label", "")
        figures = [
            _figure("Invested", summary["invested"]),
            _figure("Worth now", summary["current_value"]),
        ]

        if change >= QUICK_GAIN_PCT and days is not None and days <= QUICK_GAIN_DAYS:
            yield _notice(
                "QUICK_GAIN",
                f"QUICK_GAIN:{investment.id}",
                "positive",
                f"{investment.name} is up {change}% in {label}",
                "A gain on a holding this young is taxed as short-term if it is "
                f"realised now{_owner_suffix(investment, show_owner)}.",
                investment=investment,
                figures=figures,
            )
        elif change <= SHARP_DROP_PCT:
            yield _notice(
                "SHARP_DROP",
                f"SHARP_DROP:{investment.id}",
                "warning",
                f"{investment.name} is down {abs(change)}%",
                f"Held {label}{_owner_suffix(investment, show_owner)}.",
                investment=investment,
                figures=figures,
            )


def _maturing(pairs, as_of, show_owner):
    """Deposits coming up to maturity, which need a decision before they roll."""
    for investment, summary in pairs:
        if investment.status != Status.ACTIVE or investment.category != Category.FIXED_DEPOSIT:
            continue
        detail = getattr(investment, "fixed_deposit_detail", None)
        if detail is None:
            continue
        days = (detail.maturity_date - as_of).days
        if days < 0 or days > MATURING_DAYS:
            continue
        yield _notice(
            "MATURING",
            f"MATURING:{investment.id}",
            "info",
            f"{investment.name} matures in {days} {'day' if days == 1 else 'days'}",
            f"{detail.institution} · {detail.interest_rate}% · "
            f"{detail.maturity_date:%d %b %Y}{_owner_suffix(investment, show_owner)}.",
            investment=investment,
            on=detail.maturity_date,
            figures=[_figure("Value at maturity", summary["fixed_deposit"]["maturity_amount"])],
        )


def _sip_due(pairs, as_of, show_owner):
    """Instalments the schedule says have fallen due but are not recorded."""
    for investment, _summary in pairs:
        if investment.status != Status.ACTIVE:
            continue
        due = sip.pending(investment, as_of)
        if not due:
            continue
        # Keyed on the latest instalment: dismissing this month's notice must
        # not silence the one next month.
        yield _notice(
            "SIP_DUE",
            f"SIP_DUE:{investment.id}:{max(due):%Y-%m-%d}",
            "info",
            f"{len(due)} SIP {'instalment' if len(due) == 1 else 'instalments'} due on {investment.name}",
            f"The earliest fell due {min(due):%d %b %Y}. Recording them prices each at the NAV "
            f"published on its own date{_owner_suffix(investment, show_owner)}.",
            investment=investment,
            on=min(due),
        )


def _tax_timing(report):
    """Gaining lots a short wait away from the lower long-term rate."""
    for row in report["hold_a_little_longer"]:
        saved = row["tax_saved_by_waiting"]
        figures = [_figure("Unrealised gain", row["unrealised_gain"])]
        if saved is not None and saved > 0:
            figures.append(_figure("Tax saved by waiting", saved))
        yield _notice(
            "TAX_TIMING",
            f"TAX_TIMING:{row['lot_id']}",
            "warning",
            f"{row['name']}: {row['days_to_long_term']} days to long-term",
            f"{metrics.units_text(row['units'])} units bought {row['purchased_on']:%d %b %Y}. "
            "The rate on the gain drops once the lot turns long-term.",
            on=row["purchased_on"],
            figures=figures,
        )


def _ltcg_headroom(report):
    """Unused long-term allowance, which does not carry into the next year."""
    realised = report["realised"]
    remaining = realised["ltcg_exemption_remaining"]
    if remaining <= 0 or not report["free_to_sell"]:
        return
    year = report["financial_year"]
    lots = len(report["free_to_sell"])
    yield _notice(
        "LTCG_HEADROOM",
        f"LTCG_HEADROOM:{year['label']}",
        "info",
        f"Long-term gain allowance part-used in {year['label']}",
        f"The annual exemption on long-term equity gains does not carry forward, and you hold "
        f"{lots} long-term {'lot' if lots == 1 else 'lots'} showing a gain.",
        figures=[
            _figure("Still exempt", remaining),
            _figure("Annual limit", realised["ltcg_exemption_limit"]),
        ],
    )


def _concentration(report):
    """Holdings that have quietly become a larger share than intended."""
    for row in report["concentration"]["flagged"]:
        yield _notice(
            "CONCENTRATION",
            f"CONCENTRATION:{row['investment_id']}",
            "warning",
            f"{row['name']} is {row['weight_pct']}% of the portfolio",
            f"Anything above {report['concentration']['limit_pct']}% of the total is worth a "
            "second look.",
            figures=[_figure("Value", row["value"])],
        )


def _stale(report):
    """Prices old enough to make any decision taken on them guesswork."""
    for row in report["stale_prices"]:
        age = (
            "No price has been recorded yet"
            if row["days_old"] is None
            else f"The last price is {row['days_old']} days old"
        )
        yield _notice(
            "STALE_PRICE",
            f"STALE_PRICE:{row['investment_id']}",
            "info",
            f"{row['name']} needs a price",
            f"{age}, so its value and its gain are only as good as that. Refresh it, or mark a "
            "price by hand.",
        )


RULES = (_tax_timing, _ltcg_headroom, _concentration, _stale)


def build(pairs, *, as_of=None, show_owner=False):
    """Every notice the portfolio currently warrants, most pressing first.

    `pairs` is `(investment, summary)` as `reports.summarise_all` returns it,
    already scoped to what the reader may see - this decides nothing about
    that. `show_owner` adds whose holding it is, which only helps a reader who
    has more portfolios than their own.
    """
    as_of = as_of or date.today()
    report = churn.analyse(pairs, as_of)

    notices = [
        *_movers(pairs, show_owner),
        *_maturing(pairs, as_of, show_owner),
        *_sip_due(pairs, as_of, show_owner),
    ]
    for rule in RULES:
        notices.extend(rule(report))

    notices.sort(key=lambda notice: (notice["priority"], notice["title"]))
    return notices


def kinds():
    """The kinds a client can filter by, in the order they are prioritised."""
    return [
        {"kind": kind, "label": KIND_LABELS[kind]}
        for kind in sorted(KIND_LABELS, key=lambda name: PRIORITY[name])
    ]
