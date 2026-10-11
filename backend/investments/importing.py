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

from . import brokers, ledger, metrics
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
ONE = Decimal("1")
HUNDRED = Decimal("100")

#: More than this listed and the preview is a wall rather than a check. It caps
#: what is *shown*, never what is imported - a file is not silently trimmed.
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
    #: The uploads this instrument's trades came out of.
    sources: list = field(default_factory=list)
    fresh: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)
    problem: str = ""
    #: Something worth saying about this instrument that does not stop it
    #: importing. A `problem` refuses; a `note` only warns.
    note: str = ""
    #: Splits found in the file, as {"txn_date", "ratio", "rows"}. Each replaces
    #: the sell-and-rebuy pair the broker wrote, which is not a trade at all.
    splits: list = field(default_factory=list)
    #: On a parent: the demerger the user has told us about, {"txn_date",
    #: "kept", "child"}. Its cost leaves here and arrives as the child's lots.
    demerger: dict = None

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
            "sources": self.sources,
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
            "note": self.note,
            "splits": [
                {"txn_date": split["txn_date"], "ratio": metrics.qty(split["ratio"])}
                for split in self.splits
            ],
            "demerger": (
                {
                    "txn_date": self.demerger["txn_date"],
                    "cost_percent": self.demerger["cost_percent"],
                    "child": self.demerger["child_label"],
                }
                if self.demerger
                else None
            ),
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


def plan(trades, *, owner, visible, openings=(), demergers=()):
    """What importing these trades would do, without doing any of it.

    `visible` is the queryset the caller is allowed to see - the scoping helper
    decides that, not this function.

    `openings` are purchases the user has supplied for holdings whose cost this
    file cannot explain - shares from a demerger or a merger, which no tradebook
    records, or a position older than the earliest export they still have. They
    are ordinary purchases and go in as ordinary purchases: stated by the person
    who knows, never derived by us.
    """
    trades = list(trades) + _opening_trades(openings)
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
        # `row` is a line number within one file, so the file has to come first
        # or two uploads interleave by line rather than staying in order.
        rows.sort(key=lambda trade: (trade.txn_date, trade.source, trade.row))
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
            sources=sorted({trade.source for trade in rows if trade.source}),
        )
        rows = _detect_splits(group, rows)
        _split_already_recorded(group, rows)
        _check_ledger(group)
        _note_unidentified(group)
        groups.append(group)

    _apply_demergers(groups, demergers)

    groups.sort(key=lambda item: (bool(item.problem), item.symbol))
    return groups


def _by_key(groups):
    """Every group reachable by ISIN and by ticker, as the UI names them."""
    index = {}
    for group in groups:
        for handle in (group.isin.upper(), group.symbol.upper(), group.key.upper()):
            if handle:
                index.setdefault(handle, group)
    return index


def _apply_demergers(groups, demergers):
    """Divide a parent's cost with the company it was demerged into.

    Runs after grouping, not before it like `_opening_trades`: the parcels are
    carved out of the parent's own lots, so the parent's ledger has to exist
    first. What the child receives is booked against the purchase it came out
    of and dated on that purchase's day - the holding period of demerged shares
    runs from when the original shares were bought.
    """
    if not demergers:
        return
    index = _by_key(groups)

    for instruction in demergers:
        child = index.get((instruction.get("child_isin") or "").upper()) or index.get(
            (instruction.get("child_symbol") or "").upper()
        )
        parent = index.get((instruction.get("parent_isin") or "").upper()) or index.get(
            (instruction.get("parent_symbol") or "").upper()
        )
        if child is None or parent is None or child is parent:
            continue

        txn_date = instruction["txn_date"]
        percent = Decimal(instruction["cost_percent"])
        units = Decimal(instruction["units"])
        kept = (HUNDRED - percent) / HUNDRED

        history = [txn for txn in proposed_ledger(parent) if txn.txn_date <= txn_date]
        lots = [lot for lot in metrics.build_lots(history)["lots"] if lot["remaining"] > 0]
        if not lots or units <= 0 or not 0 < percent < 100:
            continue

        # Parcels are carved out after the file's own rows have been checked
        # against the ledger, so they have to be de-duplicated here or a second
        # upload posts them again.
        already = {
            txn.external_ref
            for txn in (child.investment.transactions.all() if child.investment else [])
            if txn.external_ref
        }

        held_units = sum((lot["remaining"] for lot in lots), ZERO)
        held_cost = metrics.money(
            sum((lot["remaining"] * lot["cost_per_unit"] for lot in lots), ZERO)
        )
        if held_cost <= 0:
            continue
        moving = held_cost - metrics.money(held_cost * kept)

        # Apportioned the same way `ledger.record_demerger` does it, last parcel
        # taking the remainder, so the two routes produce identical rows.
        spent, given = ZERO, ZERO
        for position, lot in enumerate(lots):
            last = position == len(lots) - 1
            lot_cost = lot["remaining"] * lot["cost_per_unit"]
            share = moving - spent if last else metrics.money(moving * lot_cost / held_cost)
            parcel = units - given if last else metrics.qty(units * lot["remaining"] / held_units)
            spent += share
            given += parcel
            if parcel <= 0:
                continue
            ref = f"DEMERGER:{parent.key}:{txn_date}:{lot['txn'].txn_date}:{position}"
            if ref in already:
                continue
            child.fresh.append(
                brokers.NormalizedTransaction(
                    row=0,
                    kind=TransactionKind.BUY,
                    txn_date=lot["txn"].txn_date,
                    symbol=child.symbol,
                    quantity=parcel,
                    price_per_unit=metrics.qty(share / parcel),
                    isin=child.isin,
                    source="demerger",
                    external_ref=ref,
                )
            )

        on_file = parent.investment is not None and any(
            txn.kind == TransactionKind.DEMERGE and txn.txn_date == txn_date
            for txn in parent.investment.transactions.all()
        )
        if not on_file:
            parent.demerger = {
                "txn_date": txn_date,
                "kept": kept,
                "cost_percent": percent,
                "child_label": child.name or child.symbol,
            }
        # Both ends change shape, so both are judged again.
        _check_ledger(parent)
        _check_ledger(child)


def _opening_trades(openings):
    """The user's stated opening positions, as ordinary purchases."""
    return [
        brokers.NormalizedTransaction(
            row=0,
            kind=TransactionKind.BUY,
            txn_date=opening["txn_date"],
            symbol=(opening.get("symbol") or "").upper(),
            quantity=opening["quantity"],
            price_per_unit=opening["price_per_unit"],
            isin=(opening.get("isin") or "").upper(),
            source="opening position",
            # Deterministic, so committing twice cannot post it twice.
            external_ref=(
                f"OPENING:{opening.get('isin') or opening.get('symbol')}:{opening['txn_date']}"
            ),
        )
        for opening in openings
    ]


def _fill_missing_isins(trades):
    """Look up the ISIN for exports that do not carry one.

    An Upstox tradebook has no ISIN column at all, so the same company bought
    through two brokers - or the same one on both exchanges - would otherwise
    land as two holdings. The security master already knows the mapping; where
    it does not, the ticker is still what we group on.

    Upstox also writes the *BSE scrip code* where a ticker belongs, and not
    consistently: the same company is "532648" in one year's file and "YESBANK"
    in another. A number prices nothing and matches no other broker's export, so
    it is translated back to the ticker here, before anything is grouped.

    Nothing is invented: a code the security master does not know is left exactly
    as it came in.
    """
    missing = {trade.symbol for trade in trades if not trade.isin}
    if not missing:
        return

    # Usually a number, but Upstox also writes NSE's own codes ("N1466" for an
    # ETF, "204028" for an SME share) that no published list carries; those are
    # recorded on the listing's `bse_code` by hand once identified, so every
    # unrecognised symbol is tried as a code. A real BSE code is all digits and
    # no ticker is, so a ticker can never be captured by this.
    by_code = {
        security.bse_code: security
        for security in Security.objects.filter(bse_code__in=missing).exclude(isin="")
    }
    known = {
        security.symbol.upper(): security.isin
        for security in Security.objects.filter(symbol__in=missing).exclude(isin="")
    }

    for trade in trades:
        if trade.isin:
            continue
        # A code is never a ticker, so the code wins where we can read it.
        security = by_code.get(trade.symbol)
        if security is not None:
            trade.isin = security.isin
            trade.symbol = security.symbol
            continue
        trade.isin = known.get(trade.symbol.upper(), "")


#: A broker reprices a split to 2dp, so the rebuy is worth a rupee or two more
#: than the sell it reverses. Wide enough for that, far too narrow for a trade.
SPLIT_VALUE_TOLERANCE = Decimal("0.01")


def _detect_splits(group, rows):
    """Pull the sell-and-rebuy pairs a split is posted as out of the trades.

    A broker cannot write "this split 1:10" into a tradebook, so it writes the
    only thing the format allows: the whole holding sold at what it cost, and
    bought straight back at a tenth of the price. Booked literally that is a
    disposal of the entire position - fictitious gains against whichever lots
    FIFO happens to reach, and a holding period restarting on the split date,
    which is what the tax on it turns on.

    The signature is unmistakable and cheap to test: on one day the sales come
    to exactly the whole position, the purchases put back the same money at a
    different number of units. Returns the rows that are real trades.

    ponytail: a genuine round-trip of the entire holding, rebought the same day
    for the same money at a different price, would be read as a split. It needs
    all three to coincide. If it ever happens, ask rather than guess.
    """
    by_date = defaultdict(list)
    for trade in rows:
        by_date[trade.txn_date].append(trade)

    position = ZERO
    collapsed = set()
    for txn_date in sorted(by_date):
        day = by_date[txn_date]
        sells = [trade for trade in day if trade.kind == TransactionKind.SELL]
        buys = [trade for trade in day if trade.kind == TransactionKind.BUY]
        sold = sum((trade.quantity for trade in sells), ZERO)
        bought = sum((trade.quantity for trade in buys), ZERO)

        if sells and buys and position > 0 and sold == position and bought != sold:
            out = sum((t.quantity * t.price_per_unit for t in sells), ZERO)
            back = sum((t.quantity * t.price_per_unit for t in buys), ZERO)
            if out > 0 and abs(back - out) <= out * SPLIT_VALUE_TOLERANCE:
                ratio = metrics.qty(bought / sold)
                group.splits.append(
                    {
                        "txn_date": txn_date,
                        "ratio": ratio,
                        "rows": len(day),
                        "already": _split_on_file(group, txn_date, ratio),
                    }
                )
                collapsed.update(id(trade) for trade in day)
                position = bought
                continue

        position += bought - sold

    if not collapsed:
        return rows
    return [trade for trade in rows if id(trade) not in collapsed]


def _ratio_text(ratio):
    """A split ratio as a person writes it: 10, or 0.5 - never 1E+1."""
    return f"{ratio.normalize():f}"


def _split_on_file(group, txn_date, ratio):
    """Has this split already been recorded against the holding?

    Re-uploading a tradebook must stay a no-op, and the rows a split is written
    as are dropped rather than saved - so there is no trade reference to match
    on the second pass. The split itself is the thing to look for.
    """
    if group.investment is None:
        return False
    return any(
        txn.kind == TransactionKind.SPLIT and txn.txn_date == txn_date and txn.ratio == ratio
        for txn in group.investment.transactions.all()
    )


def _note_unidentified(group):
    """Say so when a scrip code could not be turned into a ticker.

    The trades are fine and import in full, but the holding will carry a number
    where its ticker belongs, and a number quotes no price - so the position
    would sit at cost for ever with nothing on screen explaining why. Delisted,
    debt and SME scrips are absent from BSE's active list and land here.
    """
    if group.isin or not group.symbol.isdigit():
        return
    group.note = (
        f"{group.symbol} is a scrip code, not a ticker, and we could not identify it. "
        "This imports normally, but it will not fetch a price until you set the ticker "
        "on the holding."
    )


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


def proposed_ledger(group):
    """This holding's ledger as it would stand once the file is in.

    Real `Transaction` objects, unsaved: what is already on file, plus the
    trades about to be posted, plus the adjustments recognised in the file. The
    same rows the save will produce, so nothing decided from them can disagree
    with what actually happens.
    """
    existing = list(group.investment.transactions.all()) if group.investment else []
    return (
        existing
        + [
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
        + [
            Transaction(
                kind=TransactionKind.SPLIT,
                txn_date=split["txn_date"],
                quantity=ONE,
                price_per_unit=ZERO,
                charges=ZERO,
                amount=ZERO,
                ratio=split["ratio"],
            )
            for split in group.splits
            if not split["already"]
        ]
        + (
            [
                Transaction(
                    kind=TransactionKind.DEMERGE,
                    txn_date=group.demerger["txn_date"],
                    quantity=ONE,
                    price_per_unit=ZERO,
                    charges=ZERO,
                    amount=ZERO,
                    ratio=group.demerger["kept"],
                )
            ]
            if group.demerger
            else []
        )
    )


def _check_ledger(group):
    """Would the merged ledger hold together? Simulated, never written.

    The rows are the real thing, unsaved: the same `build_lots` the rest of the
    app runs on decides, so the preview cannot disagree with what a save does.
    """
    if not group.fresh:
        return
    state = metrics.build_lots(proposed_ledger(group))
    group.problem = ""
    if state["oversold"] > 0:
        group.problem = (
            f"This file sells {metrics.units_text(state['oversold'])} units of {group.symbol} "
            "that were never bought in it. Either the purchase is in an earlier tradebook - "
            "upload them together - or these units came from a demerger, a merger or a transfer "
            "in, which no tradebook records. Tell us below where they came from and this imports "
            "with the rest."
        )


def summarise(groups, row_problems):
    """The preview payload: what will happen, per holding, and what will not.

    Only the first `MAX_GROUPS` instruments are listed - past that the page is a
    wall, not a check - but every total counts the whole file, and `not_shown`
    says how many were left off the list. What is imported is never trimmed.
    """
    usable = [group for group in groups if not group.problem]
    return {
        "groups": [group.as_dict() for group in groups[:MAX_GROUPS]],
        "not_shown": max(0, len(groups) - MAX_GROUPS),
        "row_problems": row_problems,
        "totals": {
            "instruments": len(groups),
            "new_holdings": sum(1 for group in usable if group.investment is None),
            "existing_holdings": sum(1 for group in usable if group.investment is not None),
            "trades": sum(len(group.fresh) for group in usable),
            "duplicates": sum(len(group.duplicates) for group in groups),
            "skipped_rows": len(row_problems),
            "blocked": sum(1 for group in groups if group.problem),
            "splits": sum(
                1 for group in usable for split in group.splits if not split["already"]
            ),
            "demergers": sum(1 for group in usable if group.demerger),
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
def apply(groups, *, owner, user):
    """Post every fresh trade. All of it or none of it.

    Trades go in through `ledger`, the same writer the buy and sell endpoints
    use, so FIFO cost basis, the realised gain frozen onto each sale and the
    position's status all come out identical to typing them in by hand.
    """
    created, updated, posted, splits_posted, demergers_posted = [], [], 0, 0, 0

    for group in groups:
        pending = [split for split in group.splits if not split["already"]]
        if group.problem or not (group.fresh or pending or group.demerger):
            continue

        investment = group.investment
        if investment is None:
            investment = _create_holding(group, owner=owner)
            created.append(investment)
        else:
            updated.append(investment)

        # Splits post in date order alongside the trades, never after them: a
        # sale following a split has to find the multiplied units, and
        # `record_sell` works its FIFO out from the ledger as it stands.
        timeline = [
            (trade.txn_date, 0 if trade.kind == TransactionKind.BUY else 2, trade.source, trade.row, trade)
            for trade in group.fresh
        ] + [(split["txn_date"], 1, "", 0, split) for split in pending]

        if group.demerger:
            timeline.append((group.demerger["txn_date"], 1, "", 0, group.demerger))

        # ponytail: one ledger call per trade, and `record_sell` re-reads the
        # holding's whole ledger to work out FIFO - O(n^2) reads on a sell-heavy
        # file. Going through `ledger` is the point (an imported trade books what
        # a typed one books), and real tradebooks are hundreds of rows. If a
        # multi-thousand-row import starts timing out, carry the lot state across
        # the loop per group rather than refetching it per sale.
        for _, _, _, _, item in sorted(timeline, key=lambda row: row[:4]):
            if isinstance(item, dict) and "kept" in item:
                Transaction.objects.create(
                    investment=investment,
                    kind=TransactionKind.DEMERGE,
                    txn_date=item["txn_date"],
                    quantity=ONE,
                    price_per_unit=ZERO,
                    charges=ZERO,
                    amount=ZERO,
                    ratio=item["kept"],
                    notes=(
                        f"{item['cost_percent']}% of cost moved to "
                        f"{item['child_label']} on demerger"
                    ),
                    created_by=user,
                )
                demergers_posted += 1
                continue

            if isinstance(item, dict):
                ledger.record_split(
                    investment,
                    txn_date=item["txn_date"],
                    ratio=item["ratio"],
                    # normalize() alone renders 10 as "1E+1".
                    notes=f"1:{_ratio_text(item['ratio'])} split, from the tradebook",
                    user=user,
                    external_ref=f"SPLIT:{item['txn_date']}:{item['ratio']}",
                )
                splits_posted += 1
                continue

            trade = item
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
                notes=f"Imported from {trade.source}" if trade.source else "Imported",
                user=user,
                external_ref=trade.external_ref,
            )
            posted += 1

        # A sale already on file after the demerger date was priced on cost that
        # has just left the holding.
        if group.demerger:
            ledger.rebook(investment)

    return {
        "trades_added": posted,
        "splits_added": splits_posted,
        "demergers_added": demergers_posted,
        "holdings_created": len(created),
        "holdings_updated": len(updated),
        "created": [{"id": item.id, "name": item.name} for item in created],
        "updated": [{"id": item.id, "name": item.name} for item in updated],
    }


def _create_holding(group, *, owner):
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
        opened_on=min(
            trade.txn_date for trade in (group.fresh or [])
        ) if group.fresh else min(
            split["txn_date"] for split in (group.splits or [group.demerger])
        ),
        notes=f"Imported from {', '.join(group.sources)}" if group.sources else "",
    )
    StockDetail.objects.create(
        investment=investment,
        symbol=group.symbol[:32],
        exchange=_exchange_of(group.exchange or (security.exchange if security else "")),
        isin=(group.isin or (security.isin if security else ""))[:12],
    )
    return investment
