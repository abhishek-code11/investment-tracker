"""Reading a broker's own export, and working out whose export it is.

Three things live here and nothing else: how to get rows out of a file, how to
tell whose file it is, and how to turn its rows into one shape the rest of the
app understands. What those trades *mean* for a portfolio is `importing`'s job,
and how they are written is `ledger`'s.

**Adapters are data, not classes.** A broker differs from another broker in
what its columns are called, how it spells "buy", and how it writes a date -
nothing more. Expressing that as two subclasses invites the parsing logic to be
written twice and drift; expressing it as a `BrokerSpec` row means a third
broker is a dict entry, and there is exactly one parser to get right.

Detection reads the workbook, never the filename: exports get renamed, mailed
on, and saved from a browser as "(1).xlsx". The structure is the only honest
evidence of what a file is.
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import csv
import hashlib
import io
import re

#: Below this, we say so and ask rather than guess. A wrong guess writes a
#: column of prices into a column of quantities, which is money-wrong.
CONFIDENCE_THRESHOLD = 0.7

#: Two specs this close together is not a match, it is a coin toss.
AMBIGUOUS_MARGIN = 0.1

#: Preamble rows above the real header ("Tradebook for AB1234", blank, ...).
MAX_HEADER_SCAN = 25

MAX_ROWS = 20000


class ImportProblem(Exception):
    """The file cannot be read at all - not that a row in it is odd."""


@dataclass(frozen=True)
class BrokerSpec:
    broker: str
    broker_label: str
    report: str
    report_label: str
    #: field -> header spellings that mean it, best first.
    fields: dict
    #: Fields without which the file cannot be this report, whatever else matches.
    required: tuple
    #: Headers that make this report *this broker's*. The confidence score.
    signature: tuple
    #: Broker's word for a side -> our TransactionKind.
    sides: dict
    date_formats: tuple = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y")
    #: Segments that are equity trades. Anything else is skipped with a reason,
    #: never mapped onto a share holding.
    equity_segments: tuple = ("EQ", "EQUITY", "CASH", "NSE_EQ", "BSE_EQ")


ZERODHA_TRADEBOOK = BrokerSpec(
    broker="ZERODHA",
    broker_label="Zerodha (Kite)",
    report="TRADEBOOK",
    report_label="Tradebook",
    fields={
        "symbol": ("symbol", "tradingsymbol", "scrip"),
        "isin": ("isin",),
        "txn_date": ("trade date", "date"),
        "kind": ("trade type", "type", "buy sell"),
        "quantity": ("quantity", "qty"),
        "price": ("price", "trade price", "avg price", "average price"),
        "trade_id": ("trade id", "trade no", "trade number"),
        "order_id": ("order id", "order no"),
        "exchange": ("exchange",),
        "segment": ("segment",),
        "name": ("company", "company name", "security name"),
        "time": ("order execution time", "trade time"),
    },
    required=("symbol", "txn_date", "kind", "quantity", "price"),
    signature=("symbol", "isin", "trade date", "trade type", "trade id", "order id"),
    sides={"buy": "BUY", "b": "BUY", "sell": "SELL", "s": "SELL"},
)

UPSTOX_TRADEBOOK = BrokerSpec(
    broker="UPSTOX",
    broker_label="Upstox",
    report="TRADEBOOK",
    report_label="Tradebook",
    fields={
        "symbol": ("scrip code", "scrip", "symbol", "tradingsymbol"),
        "isin": ("isin",),
        "txn_date": ("trade date", "date"),
        "kind": ("side", "trade type", "type", "buy sell"),
        "quantity": ("quantity", "qty"),
        "price": ("price", "trade price", "rate"),
        "trade_id": ("trade num", "trade number", "trade id"),
        "order_id": ("order num", "order number", "order id"),
        "exchange": ("exchange",),
        "segment": ("segment",),
        "name": ("company", "company name", "scrip name"),
        "time": ("trade time",),
    },
    required=("symbol", "txn_date", "kind", "quantity", "price"),
    signature=("company", "scrip code", "exchange", "segment", "trade num", "trade time", "side"),
    sides={"buy": "BUY", "b": "BUY", "sell": "SELL", "s": "SELL"},
)

SPECS = (ZERODHA_TRADEBOOK, UPSTOX_TRADEBOOK)


def spec_for(broker, report="TRADEBOOK"):
    return next(
        (spec for spec in SPECS if spec.broker == broker and spec.report == report), None
    )


def choices():
    """What the user can pick from when we will not guess."""
    return [
        {
            "broker": spec.broker,
            "broker_label": spec.broker_label,
            "report": spec.report,
            "report_label": spec.report_label,
        }
        for spec in SPECS
    ]


# --- Reading the file -----------------------------------------------------


@dataclass
class Sheet:
    name: str
    rows: list


def _norm(value):
    """Header text as a comparable key: 'Trade Date ' -> 'trade date'."""
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def read(upload):
    """Every sheet of an uploaded .csv / .xlsx as rows of raw cell values."""
    name = (getattr(upload, "name", "") or "").lower()
    data = upload.read()
    if not data:
        raise ImportProblem("That file is empty.")

    if name.endswith(".xlsx") or data[:2] == b"PK":
        return _read_xlsx(data)
    return _read_csv(data)


def _read_csv(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [row for row in csv.reader(io.StringIO(text), dialect)][: MAX_ROWS + MAX_HEADER_SCAN]
    return [Sheet(name="", rows=rows)]


def _read_xlsx(data):
    try:
        from openpyxl import load_workbook
    except ImportError:  # pragma: no cover - openpyxl is in requirements
        raise ImportProblem(
            "Excel files need the openpyxl package. Save the report as CSV instead."
        )
    try:
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ImportProblem("That file could not be opened as a spreadsheet.")

    sheets = []
    for worksheet in book.worksheets:
        # Broker exports are written by report generators, not by Excel, and
        # their sheets declare a dimension of "A1". Read-only mode believes it
        # and hands back a single cell, so ask openpyxl to work the real extent
        # out from the rows themselves.
        if hasattr(worksheet, "reset_dimensions"):
            worksheet.reset_dimensions()
        rows = []
        for index, row in enumerate(worksheet.iter_rows(values_only=True)):
            if index >= MAX_ROWS + MAX_HEADER_SCAN:
                break
            rows.append(list(row))
        sheets.append(Sheet(name=worksheet.title, rows=rows))
    book.close()
    return sheets


# --- Detection ------------------------------------------------------------


@dataclass
class Detection:
    spec: object = None
    sheet: int = 0
    header_row: int = 0
    confidence: float = 0.0
    columns: dict = field(default_factory=dict)
    missing: tuple = ()
    unmatched_headers: tuple = ()
    candidates: list = field(default_factory=list)
    reason: str = ""
    #: The user named the broker. Then the only question is whether the columns
    #: are there - a partial header match is theirs to make, not ours to refuse.
    forced: bool = False

    @property
    def is_confident(self):
        return self.spec is not None and (self.forced or self.confidence >= CONFIDENCE_THRESHOLD)


def _match_columns(spec, headers):
    """Which column index each field of the spec is in, by header text."""
    lookup = {}
    for index, header in enumerate(headers):
        key = _norm(header)
        if key and key not in lookup:
            lookup[key] = index

    columns = {}
    for name, spellings in spec.fields.items():
        for spelling in spellings:
            if spelling in lookup:
                columns[name] = lookup[spelling]
                break
    return columns, lookup


def _score(spec, headers):
    """(confidence, columns, missing required fields).

    A file missing a required column is not this report at all, however many
    other headers happen to line up - so it scores zero rather than "probably".
    """
    columns, lookup = _match_columns(spec, headers)
    missing = tuple(name for name in spec.required if name not in columns)
    if missing:
        return 0.0, columns, missing, lookup
    hits = sum(1 for header in spec.signature if header in lookup)
    return hits / len(spec.signature), columns, (), lookup


def detect(sheets, forced_broker="", forced_report="TRADEBOOK"):
    """Whose export this is, from the workbook's own structure.

    Every sheet and every plausible header row is scored against every spec,
    because brokers put a title and a blank line above the table and Excel
    exports carry more than one sheet. The best pairing wins; a close second or
    a weak best means we say so instead of guessing.
    """
    forced = spec_for(forced_broker, forced_report) if forced_broker else None
    attempts = []

    for sheet_index, sheet in enumerate(sheets):
        for row_index, row in enumerate(sheet.rows[:MAX_HEADER_SCAN]):
            if not row or sum(1 for cell in row if _norm(cell)) < 3:
                continue
            for spec in ([forced] if forced else SPECS):
                confidence, columns, missing, lookup = _score(spec, row)
                attempts.append(
                    Detection(
                        spec=spec,
                        sheet=sheet_index,
                        header_row=row_index,
                        confidence=confidence,
                        columns=columns,
                        missing=missing,
                        unmatched_headers=tuple(
                            sorted(key for key in lookup if key not in _mapped(spec, columns, lookup))
                        ),
                    )
                )

    if not attempts:
        return Detection(reason="No table with column headings was found in that file.")

    attempts.sort(key=lambda item: (item.confidence, -item.header_row), reverse=True)
    best = attempts[0]

    if forced:
        # The user has told us what this is; the only question left is whether
        # the columns are there.
        best.forced = not best.missing
        if best.missing:
            best.reason = _missing_reason(best)
        return best

    runner_up = next(
        (item for item in attempts if item.spec is not best.spec and item.confidence > 0), None
    )
    best.candidates = choices()

    if best.confidence == 0:
        best.reason = _missing_reason(best)
        best.spec = None
    elif best.confidence < CONFIDENCE_THRESHOLD:
        best.reason = "The columns in that file only partly match a report we know."
        best.spec = None
    elif runner_up and best.confidence - runner_up.confidence < AMBIGUOUS_MARGIN:
        best.reason = (
            f"That file looks equally like {best.spec.broker_label} and "
            f"{runner_up.spec.broker_label}."
        )
        best.spec = None
    return best


def _mapped(spec, columns, lookup):
    """The header keys that were actually used, for reporting the rest."""
    used = set()
    for name, index in columns.items():
        for spelling in spec.fields.get(name, ()):
            if lookup.get(spelling) == index:
                used.add(spelling)
                break
    return used


def _missing_reason(detection):
    if not detection.spec:
        return "We could not tell which report that file is."
    missing = ", ".join(detection.missing) or "the expected columns"
    return f"A {detection.spec.broker_label} {detection.spec.report_label.lower()} needs {missing}."


# --- Normalising ----------------------------------------------------------


@dataclass
class NormalizedTransaction:
    """One trade, in the only shape the rest of the importer knows about."""

    row: int
    kind: str
    txn_date: date
    symbol: str
    quantity: Decimal
    price_per_unit: Decimal
    isin: str = ""
    name: str = ""
    exchange: str = ""
    segment: str = ""
    trade_id: str = ""
    order_id: str = ""
    external_ref: str = ""
    #: The upload it was read from. Several files import as one batch, and a
    #: row is worth nothing to the person checking it if they cannot see which
    #: file made the claim.
    source: str = ""

    @property
    def key(self):
        """What makes two rows the same instrument: the ISIN if there is one.

        A ticker gets renamed and reused; an ISIN does not.

        The exchange is deliberately *not* part of it. One demat account holds
        one pile of shares, and buying on the NSE to sell on the BSE is ordinary;
        keying on the exchange splits that pile in two and then refuses the half
        holding the sales for having no purchases behind it.

        ponytail: two different companies sharing a ticker across the two
        exchanges would now merge. Rare, and far cheaper than the split it
        replaces. If it ever bites, resolve the ISIN before grouping rather than
        putting the exchange back.
        """
        return self.isin.upper() or self.symbol.upper()


def _text(row, index):
    if index is None or index >= len(row):
        return ""
    value = row[index]
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _to_date(value, formats):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    # Brokers write the time next to the date as often as not.
    text = text.replace("T", " ").split(" ")[0].split("+")[0]
    for pattern in formats:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def _to_decimal(value):
    text = re.sub(r"[^0-9.\-]", "", str(value or "").strip())
    if not text or text in {"-", "."}:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _ref(broker, trade_id, symbol, kind, when, quantity, price):
    """A stable id for one broker row - the id *and* what it says.

    A broker's trade number is not the unique key it looks like. Upstox reuses
    the original number on the two rows a stock split generates, and writes
    "BONUS" as the number on every bonus issue across every scrip; keying on it
    alone silently drops real trades as duplicates. Hashing the row's own facts
    alongside it keeps re-uploading the same file a no-op while letting genuinely
    different rows through.

    A row with no number at all gets no reference: `importing` matches those by
    shape instead, which is the only thing left to match them on.
    """
    if not trade_id:
        return ""
    facts = f"{symbol}|{kind}|{when}|{quantity}|{price}".encode()
    return f"{broker}:{trade_id[:24]}:{hashlib.sha1(facts).hexdigest()[:10]}"


def parse(sheets, detection, source=""):
    """Rows into `NormalizedTransaction`s, plus the rows we would not touch.

    A row we cannot read is never guessed at: it comes back as a problem with
    its line number, and the preview shows it. Money is not a place for a
    best-effort reading of an ambiguous cell.
    """
    spec = detection.spec
    sheet = sheets[detection.sheet]
    columns = detection.columns
    trades, problems = [], []

    def problem(line, reason, symbol=None):
        entry = {"row": line, "reason": reason, "file": source}
        if symbol is not None:
            entry["symbol"] = symbol
        problems.append(entry)

    for offset, row in enumerate(sheet.rows[detection.header_row + 1 :]):
        line = detection.header_row + 2 + offset  # 1-based, as a spreadsheet counts
        if not row or not any(_norm(cell) for cell in row):
            continue
        if len(trades) >= MAX_ROWS:
            problem(line, f"Stopped after {MAX_ROWS} rows.")
            break

        symbol = _text(row, columns.get("symbol")).upper()
        segment = _text(row, columns.get("segment")).upper()
        side = _norm(_text(row, columns.get("kind")))
        when = _to_date(
            row[columns["txn_date"]] if columns["txn_date"] < len(row) else "", spec.date_formats
        )
        quantity = _to_decimal(_text(row, columns.get("quantity")))
        price = _to_decimal(_text(row, columns.get("price")))

        if not symbol:
            continue  # totals row, footnote, spacer
        if segment and not any(part in segment for part in spec.equity_segments):
            problem(line, f"{segment} is not an equity trade.", symbol)
            continue
        kind = spec.sides.get(side)
        if kind is None:
            problem(line, f"'{side or '-'}' is not a buy or a sell.", symbol)
            continue
        if when is None:
            problem(line, "The trade date is unreadable.", symbol)
            continue
        if when > date.today():
            problem(line, "The trade date is in the future.", symbol)
            continue
        if quantity is None or quantity <= 0:
            problem(line, "The quantity is not a number above zero.", symbol)
            continue
        if price is None or price < 0:
            problem(line, "The price is not a number.", symbol)
            continue

        trade_id = _text(row, columns.get("trade_id"))
        trades.append(
            NormalizedTransaction(
                row=line,
                kind=kind,
                txn_date=when,
                symbol=symbol,
                quantity=quantity,
                price_per_unit=price,
                isin=_text(row, columns.get("isin")).upper(),
                name=_text(row, columns.get("name")),
                exchange=_text(row, columns.get("exchange")).upper()[:8],
                segment=segment,
                trade_id=trade_id,
                order_id=_text(row, columns.get("order_id")),
                external_ref=_ref(spec.broker, trade_id, symbol, kind, when, quantity, price),
                source=source,
            )
        )

    return trades, problems
