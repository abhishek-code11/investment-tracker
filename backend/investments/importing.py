"""Reconciling a broker's trades against the portfolio, and posting them.

The importer's judgement lives here, and only here: which holding a trade
belongs to, which trades are already on file, and whether the file as a whole
would leave a ledger that makes sense. Everything above it is broker-specific
parsing (`brokers`); everything below it is the ordinary ledger write every
other part of the app uses (`ledger`). Nothing in this module knows what a
Zerodha column is called.

Two rules it will not bend:

- **A trade lands once.** Broker trade ids are recorded on the row, so the same
  tradebook uploaded twice adds nothing the second time. Where a report carries
  no trade id, an identical date/side/quantity/price on the same holding counts
  as the same trade.
- **Cost basis is never invented.** A tradebook that starts mid-story - sales of
  shares bought before the window it covers - is reported as a problem, not
  patched up with a fabricated opening purchase. A made-up purchase price is a
  made-up gain, in the tax year it is wrong in.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction as db_transaction

from . import ledger, metrics
from .models import (
    Category,
    Investment,
    Security,
    StockDetail,
    StockExchange,
    Transaction,
    TransactionKind,
)

ZERO = Decimal("0")

#: More than this and the preview is a wall rather than a check.
MAX_GROUPS = 200


@dataclass
class Group:
    """Every trade in the file for one instrument, and what it would do."""

    key: str
    symbol: str
    isin: str = ""
    name: str = ""
    exchange: str = ""
    investment: object = None
    fresh: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)
    problem: str = ""

    @property
    def buys(self):
        return [trade for trade in self.fresh if trade.kind == TransactionKind.BUY]

    @property
    def sells(self):
        return [trade for trade in self.fresh if trade.kind == TransactionKind.SELL]

    def as_dict(self):
        dates = sorted(trade.txn_date for trade in self.fresh) or None
        return {
            "key": self.key,
            "symbol": self.symbol,
            "isin": self.isin,
            "name": self.name or self.symbol,
            "exchange": self.exchange,
            "investment_id": self.investment.id if self.investment else None,
            "investment_name": self.investment.name if self.investment else None,
            "action": "SKIP" if self.problem else ("ADD" if self.investment else "CREATE"),
            "new_trades": len(self.fresh),
            "duplicates": len(self.duplicates),
            "buys": len(self.buys),
            "sells": len(self.sells),
            "units_in": metrics.qty(sum((t.quantity for t in self.buys), ZERO)),
            "units_out": metrics.qty(sum((t.quantity for t in self.sells), ZERO)),
            "invested": metrics.money(
                sum((t.quantity * t.price_per_unit for t in self.buys), ZERO)
            ),
            "proceeds": metrics.money(
                sum((t.quantity * t.price_per_unit for t in self.sells), ZERO)
            ),
            "first_date": dates[0] if dates else None,
            "last_date": dates[-1] if dates else None,
            "problem": self.problem,
        }


def _fingerprint(kind, txn_date, quantity, price):
    """What counts as "the same trade" when the report carries no trade id."""
    return (kind, txn_date, metrics.qty(quantity), metrics.qty(price))


def _exchange_of(raw):
    text = (raw or "").upper()
    if text.startswith("BSE"):
        return StockExchange.BSE
    if text.startswith("NSE"):
        return StockExchange.NSE
    return StockExchange.NSE if not text else StockExchange.OTHER


def _existing_by_key(investments):
    """The owner's share holdings, reachable by ISIN and by ticker."""
    by_isin, by_symbol = {}, {}
    for investment in investments:
        detail = getattr(investment, "stock_detail", None)
        if detail is None:
            continue
        if detail.isin:
            by_isin.setdefault(detail.isin.upper(), investment)
        by_symbol.setdefault(detail.symbol.upper(), investment)
    return by_isin, by_symbol


def plan(trades, *, owner, visible):
    """What importing these trades would do, without doing any of it.

    `visible` is the queryset the caller is allowed to see - the scoping helper
    decides that, not this function.
    """
    holdings = list(
        visible.filter(owner=owner, category=Category.STOCK).select_related("stock_detail")
    )
    by_isin, by_symbol = _existing_by_key(holdings)
    _fill_missing_isins(trades)

    grouped = defaultdict(list)
    for trade in trades:
        grouped[trade.key].append(trade)

    groups = []
    for key, rows in grouped.items():
        rows.sort(key=lambda trade: (trade.txn_date, trade.row))
        first = rows[0]
        investment = by_isin.get(first.isin.upper()) if first.isin else None
        if investment is None:
            investment = by_symbol.get(first.symbol.upper())

        group = Group(
            key=key,
            symbol=first.symbol,
            isin=first.isin,
            name=next((trade.name for trade in rows if trade.name), ""),
            exchange=first.exchange,
            investment=investment,
        )
        _split_already_recorded(group, rows)
        _check_ledger(group)
        groups.append(group)

    groups.sort(key=lambda item: (item.problem == "", item.symbol), reverse=True)
    return groups[:MAX_GROUPS]


def _fill_missing_isins(trades):
    """Look up the ISIN for exports that do not carry one.

    An Upstox tradebook has no ISIN column at all, so the same company bought
    through two brokers - or the same one on both exchanges - would otherwise
    land as two holdings. The security master already knows the mapping; where
    it does not, the ticker is still what we group on.
    """
    missing = {trade.symbol for trade in trades if not trade.isin}
    if not missing:
        return
    known = {
        security.symbol.upper(): security.isin
        for security in Security.objects.filter(symbol__in=missing).exclude(isin="")
    }
    for trade in trades:
        if not trade.isin:
            trade.isin = known.get(trade.symbol.upper(), "")


def _split_already_recorded(group, rows):
    """Fresh trades, and ones the ledger already has.

    A trade id settles it outright. Without one - and real exports do leave the
    column blank - the shape of the trade has to stand in, but only *as many
    times as the ledger actually holds it*: two identical rows in one file are
    two partial fills of one order at the same price, not one trade printed
    twice, and dropping the second would lose units.
    """
    refs, already = set(), Counter()
    if group.investment is not None:
        for txn in group.investment.transactions.all():
            if txn.external_ref:
                refs.add(txn.external_ref)
            else:
                already[_fingerprint(txn.kind, txn.txn_date, txn.quantity, txn.price_per_unit)] += 1

    for trade in rows:
        if trade.external_ref:
            if trade.external_ref in refs:
                group.duplicates.append(trade)
                continue
            refs.add(trade.external_ref)  # the same file listing a trade twice
            group.fresh.append(trade)
            continue

        mark = _fingerprint(trade.kind, trade.txn_date, trade.quantity, trade.price_per_unit)
        if already[mark]:
            already[mark] -= 1
            group.duplicates.append(trade)
            continue
        group.fresh.append(trade)


def _check_ledger(group):
    """Would the merged ledger hold together? Simulated, never written.

    The rows are the real thing, unsaved: the same `build_lots` the rest of the
    app runs on decides, so the preview cannot disagree with what a save does.
    """
    if not group.fresh:
        return
    existing = list(group.investment.transactions.all()) if group.investment else []
    proposed = existing + [
        Transaction(
            kind=trade.kind,
            txn_date=trade.txn_date,
            quantity=trade.quantity,
            price_per_unit=trade.price_per_unit,
            charges=ZERO,
            amount=metrics.money(trade.quantity * trade.price_per_unit),
        )
        for trade in group.fresh
    ]
    state = metrics.build_lots(proposed)
    if state["oversold"] > 0:
        group.problem = (
            f"This file sells {metrics.units_text(state['oversold'])} units of {group.symbol} "
            "that were never bought in it. Import the earlier tradebook first, or record the "
            "opening purchase by hand."
        )


def summarise(groups, row_problems):
    """The preview payload: what will happen, per holding, and what will not."""
    usable = [group for group in groups if not group.problem]
    return {
        "groups": [group.as_dict() for group in groups],
        "row_problems": row_problems,
        "totals": {
            "instruments": len(groups),
            "new_holdings": sum(1 for group in usable if group.investment is None),
            "existing_holdings": sum(1 for group in usable if group.investment is not None),
            "trades": sum(len(group.fresh) for group in usable),
            "duplicates": sum(len(group.duplicates) for group in groups),
            "skipped_rows": len(row_problems),
            "blocked": sum(1 for group in groups if group.problem),
            "invested": metrics.money(
                sum(
                    (
                        trade.quantity * trade.price_per_unit
                        for group in usable
                        for trade in group.buys
                    ),
                    ZERO,
                )
            ),
        },
    }


@db_transaction.atomic
def apply(groups, *, owner, user, broker_label=""):
    """Post every fresh trade. All of it or none of it.

    Trades go in through `ledger`, the same writer the buy and sell endpoints
    use, so FIFO cost basis, the realised gain frozen onto each sale and the
    position's status all come out identical to typing them in by hand.
    """
    created, updated, posted = [], [], 0

    for group in groups:
        if group.problem or not group.fresh:
            continue

        investment = group.investment
        if investment is None:
            investment = _create_holding(group, owner=owner, broker_label=broker_label)
            created.append(investment)
        else:
            updated.append(investment)

        for trade in sorted(group.fresh, key=lambda item: (item.txn_date, item.row)):
            write = ledger.record_buy if trade.kind == TransactionKind.BUY else ledger.record_sell
            write(
                investment,
                txn_date=trade.txn_date,
                quantity=trade.quantity,
                price_per_unit=trade.price_per_unit,
                # A tradebook lists the trade, not the contract note: brokerage
                # and taxes are on a different report, so charges stay at zero
                # rather than being invented.
                charges=ZERO,
                notes=f"Imported from {broker_label}" if broker_label else "Imported",
                user=user,
                external_ref=trade.external_ref,
            )
            posted += 1

    return {
        "trades_added": posted,
        "holdings_created": len(created),
        "holdings_updated": len(updated),
        "created": [{"id": item.id, "name": item.name} for item in created],
        "updated": [{"id": item.id, "name": item.name} for item in updated],
    }


def _create_holding(group, *, owner, broker_label):
    """A share holding for an instrument the portfolio has never seen.

    The name comes from the security master where we have it, so an import
    produces "Infosys Limited" rather than a row called INFY.
    """
    security = None
    if group.isin:
        security = Security.objects.filter(isin=group.isin).first()
    if security is None:
        security = Security.objects.filter(symbol=group.symbol).first()

    investment = Investment.objects.create(
        owner=owner,
        category=Category.STOCK,
        name=(group.name or (security.name if security else "") or group.symbol)[:160],
        opened_on=min(trade.txn_date for trade in group.fresh),
        notes=f"Imported from {broker_label}" if broker_label else "",
    )
    StockDetail.objects.create(
        investment=investment,
        symbol=group.symbol[:32],
        exchange=_exchange_of(group.exchange or (security.exchange if security else "")),
        isin=(group.isin or (security.isin if security else ""))[:12],
    )
    return investment
