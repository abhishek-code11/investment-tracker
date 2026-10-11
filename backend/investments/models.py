"""Domain model.

Shape of the data, and why:

    Investment   the position a user holds (one row per holding)
      Transaction  append-only money ledger: every BUY and SELL ever made
      Valuation    time series of price marks (manual today, API later)
      *Detail      exactly one thin per-category row of descriptive fields

Money is *never* stored as a mutable "current amount" on the position. Amounts
are derived from the ledger, so editing a name can never silently rewrite
history, and partial sells / SIP instalments need no schema change.
"""

from decimal import Decimal

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

MONEY = {"max_digits": 18, "decimal_places": 2}
QUANTITY = {"max_digits": 18, "decimal_places": 6}
PRICE = {"max_digits": 18, "decimal_places": 6}

ZERO = Decimal("0")


class Category(models.TextChoices):
    STOCK = "STOCK", "Stocks"
    MUTUAL_FUND = "MUTUAL_FUND", "Mutual funds"
    FIXED_DEPOSIT = "FIXED_DEPOSIT", "Fixed deposits"
    # Stored as GOLD because that is what is already in the rows; it now covers
    # any metal, which is what `GoldDetail.metal` says.
    #   ponytail: value and label disagree. Renaming the value means a data
    #   migration plus renaming GoldDetail / gold_detail / DETAIL_ACCESSORS for
    #   no functional gain - do it if a third detail model ever joins them.
    GOLD = "GOLD", "Commodities"


class Status(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    SOLD = "SOLD", "Sold"
    MATURED = "MATURED", "Matured"
    CLOSED = "CLOSED", "Closed"


class TransactionKind(models.TextChoices):
    BUY = "BUY", "Buy"
    SELL = "SELL", "Sell"
    #: A stock split or consolidation. Not a trade: no money moves and nothing
    #: is disposed of, the units held simply multiply and their cost per unit
    #: divides. Brokers post it as a sell-and-rebuy of the whole position, which
    #: would book fictitious disposals and reset the holding period, so the
    #: importer collapses that pair into one of these.
    SPLIT = "SPLIT", "Split"
    #: A demerger. Also not a trade, and the mirror image of a split: the units
    #: held do not change, but part of what they cost leaves with the company
    #: being spun off, and turns up as the cost of the shares received in it.
    DEMERGE = "DEMERGE", "Demerger"


#: Ledger events that adjust a position without any money moving and without
#: anything being disposed of. Everything that branches on BUY-or-SELL has to
#: let these through instead of guessing which one they resemble.
ADJUSTMENTS = frozenset({TransactionKind.SPLIT, TransactionKind.DEMERGE})


class ValuationSource(models.TextChoices):
    MANUAL = "MANUAL", "Manually entered"
    API = "API", "Market data provider"
    # Derived rather than quoted: e.g. gold per gram worked out from the
    # international spot price. Kept separate so the UI can say so.
    REFERENCE = "REFERENCE", "Indicative reference price"


class Investment(models.Model):
    """A single holding belonging to exactly one user."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,  # financial history outlives account cleanup
        related_name="investments",
    )
    category = models.CharField(max_length=20, choices=Category.choices)
    name = models.CharField(max_length=160)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    opened_on = models.DateField(help_text="Date the position was first opened.")
    closed_on = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=3, default="INR")
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-opened_on", "-id"]
        indexes = [
            models.Index(fields=["owner", "status"]),
            models.Index(fields=["owner", "category"]),
            models.Index(fields=["opened_on"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(closed_on__isnull=True)
                | models.Q(closed_on__gte=models.F("opened_on")),
                name="investment_closed_after_opened",
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.get_category_display()})"

    @property
    def is_open(self):
        return self.status == Status.ACTIVE

    @property
    def detail(self):
        """The category-specific row, or None if it has not been created yet."""
        attr = DETAIL_ACCESSORS.get(self.category)
        return getattr(self, attr, None) if attr else None


class Transaction(models.Model):
    """One immutable money event against a position.

    Rows are append-only by policy: the API exposes no update/delete, so a
    correction is a new compensating row. `cost_basis` and `realized_gain` are
    snapshotted onto SELL rows at the moment of sale so that a later
    back-dated buy can never retroactively rewrite a booked gain.
    """

    investment = models.ForeignKey(
        Investment, on_delete=models.CASCADE, related_name="transactions"
    )
    kind = models.CharField(max_length=10, choices=TransactionKind.choices)
    txn_date = models.DateField()
    quantity = models.DecimalField(**QUANTITY, validators=[MinValueValidator(Decimal("0.000001"))])
    price_per_unit = models.DecimalField(**PRICE, validators=[MinValueValidator(ZERO)])
    charges = models.DecimalField(**MONEY, default=ZERO, validators=[MinValueValidator(ZERO)])
    amount = models.DecimalField(
        **MONEY,
        help_text="BUY: cash out (qty x price + charges). SELL: net proceeds (qty x price - charges).",
    )
    #: What an adjustment does, read against its own kind. On a SPLIT: units
    #: after, per unit before - 10 for a 1:10 split, 0.5 for a 2:1
    #: consolidation. On a DEMERGE: the fraction of its cost the holding keeps,
    #: so 0.82 when 18% of it left with the demerged company. Null on a trade,
    #: where it would mean nothing.
    ratio = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.000001"))],
        help_text="For a SPLIT: how many units each held unit becomes.",
    )
    cost_basis = models.DecimalField(**MONEY, null=True, blank=True)
    realized_gain = models.DecimalField(**MONEY, null=True, blank=True)
    source_lot = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,  # a purchase with sales against it cannot vanish
        null=True,
        blank=True,
        related_name="sales",
        help_text=(
            "For a SELL: the specific purchase these units came out of. Null means the "
            "sale draws from the oldest purchases first."
        ),
    )
    notes = models.CharField(max_length=255, blank=True)
    external_ref = models.CharField(
        max_length=64,
        blank=True,
        help_text=(
            "The broker's own id for an imported trade, as 'BROKER:trade id'. What makes "
            "re-importing the same tradebook a no-op instead of a doubled position."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["txn_date", "id"]
        indexes = [models.Index(fields=["investment", "txn_date"])]
        constraints = [
            # The database, not the importer, is what guarantees a trade lands
            # once: two people uploading the same file at the same moment still
            # only get one row.
            models.UniqueConstraint(
                fields=["investment", "external_ref"],
                condition=~models.Q(external_ref=""),
                name="one_row_per_broker_trade",
            ),
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="txn_quantity_positive"),
            models.CheckConstraint(
                condition=models.Q(price_per_unit__gte=0), name="txn_price_non_negative"
            ),
            models.CheckConstraint(condition=models.Q(charges__gte=0), name="txn_charges_non_negative"),
            # An adjustment with no ratio would be a row that silently did
            # nothing to the position it claims to adjust; a ratio on a trade
            # would be a number nothing reads.
            models.CheckConstraint(
                condition=models.Q(kind__in=["SPLIT", "DEMERGE"], ratio__gt=0)
                | (~models.Q(kind__in=["SPLIT", "DEMERGE"]) & models.Q(ratio__isnull=True)),
                name="txn_ratio_only_on_adjustments",
            ),
        ]

    def __str__(self):
        if self.kind == TransactionKind.SPLIT:
            return f"SPLIT 1:{self.ratio} on {self.txn_date}"
        if self.kind == TransactionKind.DEMERGE:
            return f"DEMERGE keeping {self.ratio} of cost on {self.txn_date}"
        return f"{self.kind} {self.quantity} @ {self.price_per_unit} on {self.txn_date}"

    @property
    def gross(self):
        return self.quantity * self.price_per_unit


class Valuation(models.Model):
    """A price mark for a position on a given date.

    One row per day per investment; re-marking the same day replaces it. The
    `source` column is what lets a future price provider write alongside manual
    entries without either pretending to be the other.
    """

    investment = models.ForeignKey(Investment, on_delete=models.CASCADE, related_name="valuations")
    as_of = models.DateField()
    price_per_unit = models.DecimalField(**PRICE, validators=[MinValueValidator(ZERO)])
    source = models.CharField(
        max_length=10, choices=ValuationSource.choices, default=ValuationSource.MANUAL
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-as_of", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["investment", "as_of"], name="one_valuation_per_day"),
            models.CheckConstraint(
                condition=models.Q(price_per_unit__gte=0), name="valuation_price_non_negative"
            ),
        ]

    def __str__(self):
        return f"{self.investment_id} @ {self.price_per_unit} on {self.as_of}"


# --- Category detail rows -------------------------------------------------
# Each is a 1:1 extension of Investment. Adding a fifth asset class later means
# adding one model + one serializer here; nothing existing changes.


class StockExchange(models.TextChoices):
    NSE = "NSE", "NSE"
    BSE = "BSE", "BSE"
    OTHER = "OTHER", "Other"


class StockDetail(models.Model):
    investment = models.OneToOneField(
        Investment, on_delete=models.CASCADE, primary_key=True, related_name="stock_detail"
    )
    symbol = models.CharField(max_length=32)
    exchange = models.CharField(max_length=8, choices=StockExchange.choices, default=StockExchange.NSE)
    # The identifier that outlives a ticker rename, captured when the holding is
    # picked from the security list.
    isin = models.CharField("ISIN", max_length=12, blank=True)
    sector = models.CharField(max_length=80, blank=True)

    class Meta:
        indexes = [models.Index(fields=["symbol"])]  # a price provider will look up by symbol

    def save(self, *args, **kwargs):
        self.symbol = self.symbol.strip().upper()
        super().save(*args, **kwargs)


class SchemeType(models.TextChoices):
    EQUITY = "EQUITY", "Equity"
    DEBT = "DEBT", "Debt"
    HYBRID = "HYBRID", "Hybrid"
    INDEX = "INDEX", "Index"
    ELSS = "ELSS", "ELSS"
    OTHER = "OTHER", "Other"


class InvestmentMode(models.TextChoices):
    LUMPSUM = "LUMPSUM", "Lump sum"
    SIP = "SIP", "SIP"


class SipFrequency(models.TextChoices):
    WEEKLY = "WEEKLY", "Weekly"
    FORTNIGHTLY = "FORTNIGHTLY", "Fortnightly"
    MONTHLY = "MONTHLY", "Monthly"
    QUARTERLY = "QUARTERLY", "Quarterly"


class MutualFundDetail(models.Model):
    investment = models.OneToOneField(
        Investment, on_delete=models.CASCADE, primary_key=True, related_name="mutual_fund_detail"
    )
    amc = models.CharField("AMC", max_length=120, blank=True)
    folio_number = models.CharField(max_length=60, blank=True)
    scheme_code = models.CharField(
        max_length=32, blank=True, db_index=True, help_text="AMFI scheme code; the NAV feed keys on this."
    )
    isin = models.CharField("ISIN", max_length=12, blank=True)
    scheme_type = models.CharField(max_length=10, choices=SchemeType.choices, default=SchemeType.EQUITY)
    mode = models.CharField(
        max_length=10,
        choices=InvestmentMode.choices,
        default=InvestmentMode.LUMPSUM,
        help_text="A SIP is simply many BUY transactions on one position.",
    )

    # --- SIP schedule. Only meaningful when mode is SIP. ---
    sip_frequency = models.CharField(
        max_length=12, choices=SipFrequency.choices, default=SipFrequency.MONTHLY, blank=True
    )
    sip_amount = models.DecimalField(
        **MONEY, null=True, blank=True, help_text="Rupees debited per instalment."
    )
    sip_end_date = models.DateField(
        null=True, blank=True, help_text="Leave blank while the SIP is still running."
    )

    @property
    def has_schedule(self):
        return self.mode == InvestmentMode.SIP and bool(self.sip_amount) and self.sip_amount > 0


class PayoutFrequency(models.TextChoices):
    CUMULATIVE = "CUMULATIVE", "Cumulative (reinvested)"
    MONTHLY = "MONTHLY", "Monthly payout"
    QUARTERLY = "QUARTERLY", "Quarterly payout"
    HALF_YEARLY = "HALF_YEARLY", "Half-yearly payout"
    YEARLY = "YEARLY", "Yearly payout"


class FixedDepositDetail(models.Model):
    investment = models.OneToOneField(
        Investment, on_delete=models.CASCADE, primary_key=True, related_name="fixed_deposit_detail"
    )
    institution = models.CharField(max_length=120)
    interest_rate = models.DecimalField(
        max_digits=6, decimal_places=3, help_text="Annual rate, percent."
    )
    start_date = models.DateField()
    maturity_date = models.DateField()
    payout_frequency = models.CharField(
        max_length=12, choices=PayoutFrequency.choices, default=PayoutFrequency.CUMULATIVE
    )
    compounding_per_year = models.PositiveSmallIntegerField(
        default=4, help_text="Indian FDs compound quarterly by convention."
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(maturity_date__gt=models.F("start_date")),
                name="fd_matures_after_start",
            ),
            models.CheckConstraint(
                condition=models.Q(interest_rate__gte=0) & models.Q(interest_rate__lte=100),
                name="fd_rate_in_range",
            ),
        ]


class Metal(models.TextChoices):
    """Which metal a commodity holding is.

    The whole valuation path is per-gram of a stated purity, and that is the
    same arithmetic for every metal - only the spot ticker differs. So adding
    one is this line plus a ticker in `prices.SPOT_TICKERS`.
    """

    GOLD = "GOLD", "Gold"
    SILVER = "SILVER", "Silver"


class GoldForm(models.TextChoices):
    PHYSICAL = "PHYSICAL", "Physical"
    DIGITAL = "DIGITAL", "Digital"
    ETF = "ETF", "ETF"
    SGB = "SGB", "Sovereign gold bond"


class GoldUnit(models.TextChoices):
    GRAM = "GRAM", "Grams"
    UNIT = "UNIT", "Units"


class GoldDetail(models.Model):
    """A commodity holding: gold or silver, in whatever form it is held."""

    investment = models.OneToOneField(
        Investment, on_delete=models.CASCADE, primary_key=True, related_name="gold_detail"
    )
    metal = models.CharField(max_length=10, choices=Metal.choices, default=Metal.GOLD)
    form = models.CharField(max_length=10, choices=GoldForm.choices, default=GoldForm.PHYSICAL)
    unit = models.CharField(max_length=6, choices=GoldUnit.choices, default=GoldUnit.GRAM)
    purity = models.CharField(max_length=20, blank=True, help_text="e.g. 24K, 22K")
    # An ETF or sovereign bond trades under a symbol and can be quoted exactly.
    # Physical and digital gold cannot, and fall back to a reference price.
    symbol = models.CharField(max_length=32, blank=True)
    isin = models.CharField("ISIN", max_length=12, blank=True)

    @property
    def is_listed(self):
        return self.form in {GoldForm.ETF, GoldForm.SGB} and bool(self.symbol)

    @property
    def is_weighed(self):
        """Held by weight, so it is priced off a per-gram market rate."""
        return self.form in {GoldForm.PHYSICAL, GoldForm.DIGITAL} and self.unit == GoldUnit.GRAM

    def save(self, *args, **kwargs):
        # Normalised here too: the server is the authority on stored shape.
        self.symbol = (self.symbol or "").strip().upper()
        self.isin = (self.isin or "").strip().upper()
        super().save(*args, **kwargs)


DETAIL_ACCESSORS = {
    Category.STOCK: "stock_detail",
    Category.MUTUAL_FUND: "mutual_fund_detail",
    Category.FIXED_DEPOSIT: "fixed_deposit_detail",
    Category.GOLD: "gold_detail",
}


class SecurityKind(models.TextChoices):
    EQUITY = "EQUITY", "Listed share"
    ETF = "ETF", "Exchange traded fund"
    MF_SCHEME = "MF_SCHEME", "Mutual fund scheme"


class Security(models.Model):
    """A tradable listing, mirrored from the exchange's own master file.

    This is the lookup table behind "type a company name, pick it from a list".
    It exists so nobody has to know that Infosys trades as INFY: the name is
    what people remember, the symbol is what the price provider needs, and the
    ISIN is the identifier that stays put even when a symbol is renamed.

    Refreshed with `manage.py import_securities`; it is reference data, so it
    is safe to re-import at any time.
    """

    #: Ticker for a listed instrument; the AMFI scheme code for a fund.
    symbol = models.CharField(max_length=32)
    name = models.CharField(max_length=200)
    kind = models.CharField(
        max_length=10, choices=SecurityKind.choices, default=SecurityKind.EQUITY
    )
    exchange = models.CharField(
        max_length=8, choices=StockExchange.choices, default=StockExchange.NSE, blank=True
    )
    issuer = models.CharField(
        max_length=140, blank=True, help_text="Fund house, for a mutual fund scheme."
    )
    isin = models.CharField("ISIN", max_length=12, blank=True)
    #: BSE scrip code. An Upstox tradebook identifies a share by this number and
    #: nothing else, so it is the only bridge from that file to a real ticker.
    bse_code = models.CharField("BSE code", max_length=8, blank=True, db_index=True)
    series = models.CharField(max_length=4, blank=True, help_text="NSE series, e.g. EQ.")
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "securities"
        ordering = ["symbol"]
        constraints = [
            models.UniqueConstraint(
                fields=["kind", "exchange", "symbol"], name="one_listing_per_kind_and_exchange"
            )
        ]
        indexes = [
            models.Index(fields=["symbol"]),
            models.Index(fields=["isin"]),
            models.Index(fields=["name"]),
            models.Index(fields=["kind", "is_active"]),
        ]

    def __str__(self):
        return f"{self.symbol} - {self.name}"

    @property
    def ticker(self):
        """The symbol as the price provider expects it.

        A fund has no ticker - its NAV is looked up by scheme code instead.
        """
        if self.kind == SecurityKind.MF_SCHEME:
            return ""
        suffix = {StockExchange.NSE: ".NS", StockExchange.BSE: ".BO"}.get(self.exchange, "")
        return f"{self.symbol}{suffix}"


class NoticeState(models.Model):
    """What one person has done with one notice.

    There is no table of notices: they are derived from the ledger whenever
    they are asked for, so they cannot go stale or disagree with the holding
    they point at (`investments.notifications`). Only the part belonging to the
    reader is stored - whether they have seen it, and whether they have put it
    away - keyed by the stable string each rule invents for itself.

    A key that stops being generated simply stops mattering; the row is small
    and harmless, and keeping it is what makes a dismissal stick if the same
    condition comes back.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notice_states"
    )
    key = models.CharField(max_length=160)
    seen_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="one_state_per_notice"),
        ]
        indexes = [models.Index(fields=["user", "dismissed_at"])]

    def __str__(self):
        return f"{self.user_id}:{self.key}"
