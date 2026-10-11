import copy
from datetime import date
from decimal import Decimal

from django.db import transaction as db_transaction
from rest_framework import serializers

from . import metrics, prices, sip
from .models import (
    Category,
    FixedDepositDetail,
    GoldDetail,
    Investment,
    InvestmentMode,
    MutualFundDetail,
    Security,
    SecurityKind,
    Status,
    StockDetail,
    StockExchange,
    Transaction,
    TransactionKind,
    Valuation,
    ValuationSource,
)

ZERO = Decimal("0")


# --- Category detail serializers -----------------------------------------


class SecuritySerializer(serializers.ModelSerializer):
    """A row in the company-name lookup that drives the symbol picker."""

    ticker = serializers.CharField(read_only=True)

    class Meta:
        model = Security
        fields = ["id", "symbol", "name", "kind", "exchange", "issuer", "isin", "ticker"]


class StockDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = StockDetail
        fields = ["symbol", "exchange", "isin", "sector"]


class MutualFundDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = MutualFundDetail
        fields = [
            "amc",
            "folio_number",
            "scheme_code",
            "isin",
            "scheme_type",
            "mode",
            "sip_frequency",
            "sip_amount",
            "sip_end_date",
        ]


class FixedDepositDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = FixedDepositDetail
        fields = [
            "institution",
            "interest_rate",
            "start_date",
            "maturity_date",
            "payout_frequency",
            "compounding_per_year",
        ]

    #: No deposit runs longer than this. The point is not the exact bound - it is
    #: that a mistyped year (2400 for 2040) is a typo, and compounding a
    #: principal across four centuries produces a figure no column can hold.
    MAX_TENURE_DAYS = 365 * 50

    def validate(self, attrs):
        start = attrs.get("start_date") or getattr(self.instance, "start_date", None)
        maturity = attrs.get("maturity_date") or getattr(self.instance, "maturity_date", None)
        if start and maturity and maturity <= start:
            raise serializers.ValidationError(
                {"maturity_date": "Maturity date must be after the start date."}
            )
        if start and maturity and (maturity - start).days > self.MAX_TENURE_DAYS:
            raise serializers.ValidationError(
                {"maturity_date": "A deposit cannot run for more than 50 years. Check the year."}
            )
        rate = attrs.get("interest_rate")
        if rate is not None and not (ZERO <= rate <= Decimal("100")):
            raise serializers.ValidationError(
                {"interest_rate": "Interest rate must be between 0 and 100."}
            )
        return attrs


class GoldDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = GoldDetail
        fields = ["metal", "form", "unit", "symbol", "isin", "purity"]


DETAIL_SERIALIZERS = {
    Category.STOCK: StockDetailSerializer,
    Category.MUTUAL_FUND: MutualFundDetailSerializer,
    Category.FIXED_DEPOSIT: FixedDepositDetailSerializer,
    Category.GOLD: GoldDetailSerializer,
}

#: Detail fields that anchor other records and therefore cannot be edited later.
IMMUTABLE_DETAIL_FIELDS = {Category.FIXED_DEPOSIT: ("start_date",)}


# --- Ledger + valuation ---------------------------------------------------


class TransactionSerializer(serializers.ModelSerializer):
    kind_display = serializers.CharField(source="get_kind_display", read_only=True)
    units_remaining = serializers.SerializerMethodField()

    class Meta:
        model = Transaction
        fields = [
            "id",
            "kind",
            "kind_display",
            "txn_date",
            "quantity",
            "price_per_unit",
            "charges",
            "amount",
            "ratio",
            "cost_basis",
            "realized_gain",
            "source_lot",
            "units_remaining",
            "notes",
            "created_at",
        ]
        # Corrections go through the dedicated transaction endpoints, which
        # re-book dependent sales; they are never a blind field overwrite.
        read_only_fields = fields

    def get_units_remaining(self, obj):
        """Unsold units left in this purchase. None for a sale."""
        if obj.kind != TransactionKind.BUY:
            return None
        return self.context.get("lot_remaining", {}).get(obj.id)


class ValuationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Valuation
        fields = ["id", "as_of", "price_per_unit", "source", "created_at"]
        read_only_fields = ["id", "source", "created_at"]

    def validate_as_of(self, value):
        if value > date.today():
            raise serializers.ValidationError("A valuation cannot be dated in the future.")
        return value


class TradeSerializer(serializers.Serializer):
    """Shared shape for adding to, or selling out of, a position."""

    txn_date = serializers.DateField()
    quantity = serializers.DecimalField(
        max_digits=18, decimal_places=6, min_value=Decimal("0.000001"), required=False
    )
    price_per_unit = serializers.DecimalField(max_digits=18, decimal_places=6, min_value=ZERO)
    charges = serializers.DecimalField(
        max_digits=18, decimal_places=2, min_value=ZERO, required=False, default=ZERO
    )
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")

    def validate_txn_date(self, value):
        if value > date.today():
            raise serializers.ValidationError("Transaction date cannot be in the future.")
        return value


class OpeningPositionSerializer(serializers.Serializer):
    """A purchase the user supplies for units a tradebook cannot account for.

    Demerged and merged shares arrive in a demat account with no trade behind
    them, and the apportioned cost comes from the company's own scheme of
    arrangement - a number no price feed carries. So it is asked for, never
    derived: an invented cost is an invented capital gain, in the year it is
    wrong in.
    """

    symbol = serializers.CharField(max_length=32, allow_blank=True, required=False)
    isin = serializers.CharField(max_length=12, allow_blank=True, required=False)
    txn_date = serializers.DateField()
    quantity = serializers.DecimalField(max_digits=18, decimal_places=6, min_value=Decimal("0.000001"))
    price_per_unit = serializers.DecimalField(max_digits=18, decimal_places=6, min_value=ZERO)

    def validate_txn_date(self, value):
        if value > date.today():
            raise serializers.ValidationError("An opening purchase cannot be in the future.")
        return value

    def validate(self, attrs):
        if not (attrs.get("symbol") or attrs.get("isin")):
            raise serializers.ValidationError(
                {"symbol": ["Say which holding this opening purchase belongs to."]}
            )
        return attrs


class DemergerSerializer(serializers.Serializer):
    """A company split in two, and the cost that has to follow the shares.

    The proportion is the one declared in the company's own scheme of
    arrangement. It is asked for rather than derived: no price feed carries it,
    and a derived proportion is a derived capital gain.

    The new company is either a holding that already exists - resolved through
    the caller's own scope, so a demerger can never write into someone else's
    portfolio - or one named here and created.
    """

    txn_date = serializers.DateField()
    cost_percent = serializers.DecimalField(
        max_digits=7,
        decimal_places=4,
        min_value=Decimal("0.0001"),
        max_value=Decimal("99.9999"),
        help_text="Share of the holding's cost that moves to the new company.",
    )
    units = serializers.DecimalField(
        max_digits=18, decimal_places=6, min_value=Decimal("0.000001"),
        help_text="Units of the new company received.",
    )
    child_investment = serializers.IntegerField(required=False, allow_null=True)
    name = serializers.CharField(max_length=160, required=False, allow_blank=True)
    symbol = serializers.CharField(max_length=32, required=False, allow_blank=True)
    isin = serializers.CharField(max_length=12, required=False, allow_blank=True)
    exchange = serializers.ChoiceField(
        choices=StockExchange.choices, required=False, allow_blank=True
    )

    def validate_txn_date(self, value):
        if value > date.today():
            raise serializers.ValidationError("A demerger cannot be in the future.")
        return value

    def validate_child_investment(self, value):
        if value is None:
            return None
        visible = self.context["visible"]
        child = visible.filter(pk=value).first()
        if child is None:
            # Same shape as every other out-of-scope id: absent, not forbidden.
            raise serializers.ValidationError("No such holding.")
        if child.pk == self.context["investment"].pk:
            raise serializers.ValidationError("A holding cannot demerge into itself.")
        if child.category != Category.STOCK:
            raise serializers.ValidationError("Shares can only demerge into shares.")
        self._child = child
        return value

    def validate(self, attrs):
        parent = self.context["investment"]
        if parent.category != Category.STOCK:
            raise serializers.ValidationError(
                {"detail": "Only a shareholding can be demerged."}
            )
        if not attrs.get("child_investment") and not (attrs.get("name") or attrs.get("symbol")):
            raise serializers.ValidationError(
                {"name": ["Name the company received, or pick a holding it is already in."]}
            )
        return attrs

    @property
    def child(self):
        """The holding receiving the shares, existing or newly made."""
        existing = getattr(self, "_child", None)
        if existing is not None:
            return existing

        parent = self.context["investment"]
        data = self.validated_data
        symbol = (data.get("symbol") or "").upper()
        # Mirrors importing._create_holding rather than InvestmentCreateSerializer,
        # which ties the opening purchase to opened_on - a demerged holding's
        # parcels all predate the demerger, which is the point of them.
        child = Investment.objects.create(
            owner=parent.owner,
            category=Category.STOCK,
            name=(data.get("name") or symbol)[:160],
            opened_on=data["txn_date"],
            notes=f"Received in the demerger of {parent.name} on {data['txn_date']}",
        )
        StockDetail.objects.create(
            investment=child,
            symbol=(symbol or child.name)[:32],
            exchange=data.get("exchange") or StockExchange.NSE,
            isin=(data.get("isin") or "").upper()[:12],
        )
        return child


class ImportDemergerSerializer(serializers.Serializer):
    """A demerger told to the importer, naming both ends as the file spells them.

    Identified by symbol rather than by holding id because neither end need
    exist yet - both can be arriving in the same upload. The child keeps the
    file's own spelling of its ticker, which is what lets the next upload of the
    same tradebook reconcile against it.
    """

    child_symbol = serializers.CharField(max_length=32, allow_blank=True, required=False)
    child_isin = serializers.CharField(max_length=12, allow_blank=True, required=False)
    parent_symbol = serializers.CharField(max_length=32, allow_blank=True, required=False)
    parent_isin = serializers.CharField(max_length=12, allow_blank=True, required=False)
    txn_date = serializers.DateField()
    units = serializers.DecimalField(
        max_digits=18, decimal_places=6, min_value=Decimal("0.000001")
    )
    cost_percent = serializers.DecimalField(
        max_digits=7, decimal_places=4,
        min_value=Decimal("0.0001"), max_value=Decimal("99.9999"),
    )

    def validate_txn_date(self, value):
        if value > date.today():
            raise serializers.ValidationError("A demerger cannot be in the future.")
        return value

    def validate(self, attrs):
        if not (attrs.get("child_symbol") or attrs.get("child_isin")):
            raise serializers.ValidationError({"child_symbol": ["Name the company received."]})
        if not (attrs.get("parent_symbol") or attrs.get("parent_isin")):
            raise serializers.ValidationError(
                {"parent_symbol": ["Say which holding these shares came out of."]}
            )
        return attrs


class BuySerializer(TradeSerializer):
    """A purchase. Any past date is fine.

    A buy dated before the position was opened is not an error - it is usually
    an earlier purchase being recorded late. The position's opening date follows
    its earliest purchase rather than constraining it.
    """

    def validate(self, attrs):
        attrs.setdefault("quantity", Decimal("1"))
        return attrs


class SellSerializer(TradeSerializer):
    """Sell the whole holding, part of it, or one specific purchase."""

    lot = serializers.IntegerField(
        required=False,
        allow_null=True,
        help_text="Id of the purchase to sell out of. Omit to sell oldest units first.",
    )

    def validate(self, attrs):
        investment = self.context["investment"]
        transactions = list(
            Transaction.objects.filter(investment=investment).order_by("txn_date", "id")
        )
        lots = metrics.open_lots(transactions)
        held = sum((lot["remaining"] for lot in lots), ZERO)

        if held <= 0:
            raise serializers.ValidationError(
                {"detail": "This investment has already been fully closed."}
            )

        lot_id = attrs.get("lot")
        if lot_id:
            lot = next((item for item in lots if item["txn"].id == lot_id), None)
            if lot is None:
                raise serializers.ValidationError(
                    {"lot": "That purchase is not part of this investment, or is fully sold."}
                )
            attrs.setdefault("quantity", lot["remaining"])
            if attrs["quantity"] > lot["remaining"]:
                raise serializers.ValidationError(
                    {"quantity": f"That purchase only has {metrics.units_text(lot['remaining'])} units left."}
                )
            if attrs["txn_date"] < lot["txn"].txn_date:
                raise serializers.ValidationError(
                    {"txn_date": "Sale date cannot be before the purchase it comes from."}
                )
            return attrs

        attrs.setdefault("quantity", held)
        if attrs["quantity"] > held:
            raise serializers.ValidationError(
                {"quantity": f"You only hold {metrics.units_text(held)} units."}
            )

        # Without a named lot the units come off the oldest purchases, so the
        # sale only has to post-date the purchases it will actually consume.
        outstanding = attrs["quantity"]
        for lot in lots:
            if outstanding <= 0:
                break
            if attrs["txn_date"] < lot["txn"].txn_date:
                raise serializers.ValidationError(
                    {"txn_date": "Sale date cannot be before the purchases it draws from."}
                )
            outstanding -= min(outstanding, lot["remaining"])
        return attrs


# --- Investment -----------------------------------------------------------


class InvestmentSerializer(serializers.ModelSerializer):
    """Read shape. `metrics` is computed server-side on every read."""

    owner_name = serializers.CharField(source="owner.display_name", read_only=True)
    category_display = serializers.CharField(source="get_category_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    detail = serializers.SerializerMethodField()
    metrics = serializers.SerializerMethodField()

    class Meta:
        model = Investment
        fields = [
            "id",
            "owner",
            "owner_name",
            "category",
            "category_display",
            "name",
            "status",
            "status_display",
            "opened_on",
            "closed_on",
            "currency",
            "notes",
            "created_at",
            "updated_at",
            "detail",
            "metrics",
        ]
        read_only_fields = ["id", "owner", "status", "closed_on", "created_at", "updated_at"]

    def get_detail(self, obj):
        detail = obj.detail
        if detail is None:
            return None
        return DETAIL_SERIALIZERS[obj.category](detail).data

    def get_metrics(self, obj):
        computed = metrics.summarise(obj, as_of=self.context.get("as_of"))

        # One authority on whether a price can be fetched, so the refresh
        # button and the endpoint can never disagree.
        plan = prices.price_plan(obj) or {}
        computed["price_source_available"] = bool(plan.get("via")) and obj.status == Status.ACTIVE
        computed["price_source_note"] = plan.get("reason")
        return computed


class InvestmentDetailSerializer(InvestmentSerializer):
    transactions = serializers.SerializerMethodField()
    valuations = ValuationSerializer(many=True, read_only=True)
    sip = serializers.SerializerMethodField()
    listed_name = serializers.SerializerMethodField()

    class Meta(InvestmentSerializer.Meta):
        fields = InvestmentSerializer.Meta.fields + ["transactions", "valuations", "sip", "listed_name"]

    def get_listed_name(self, obj):
        """The exchange's current name for this share, found by ISIN.

        A company renames itself without asking; the holding keeps the name it
        was given, and this is what it trades as today. Detail view only - one
        query here would be one per row on the list.
        """
        isin = getattr(obj.detail, "isin", "") if obj.category in {Category.STOCK, Category.GOLD} else ""
        if not isin:
            return None
        security = (
            Security.objects.filter(isin=isin, is_active=True)
            .exclude(kind=SecurityKind.MF_SCHEME)
            .order_by("-exchange")  # NSE before BSE
            .first()
        )
        return security.name if security else None

    def get_sip(self, obj):
        """The SIP schedule and what it says is outstanding, or None."""
        return sip.schedule_summary(obj)

    def get_transactions(self, obj):
        """Each purchase carries how many of its units are still unsold, so the
        UI can offer to sell that specific lot."""
        transactions = list(obj.transactions.all())
        remaining = {
            lot["txn"].id: lot["remaining"] for lot in metrics.build_lots(transactions)["lots"]
        }
        return TransactionSerializer(
            transactions, many=True, context={"lot_remaining": remaining}
        ).data


class InvestmentCreateSerializer(serializers.ModelSerializer):
    """Creates the position, its detail row and the opening BUY in one atomic write.

    `owner` is taken from the request (admins may nominate another user); it is
    never read from client-supplied data on a member's request.
    """

    detail = serializers.DictField(write_only=True)
    # A SIP needs no opening purchase: the amount and the start date are enough,
    # and the units follow from the NAV published on that date.
    purchase = BuySerializer(write_only=True, required=False)
    current_price = serializers.DecimalField(
        max_digits=18,
        decimal_places=6,
        min_value=ZERO,
        required=False,
        allow_null=True,
        write_only=True,
        help_text="Optional opening price mark for market-priced categories.",
    )
    owner_id = serializers.IntegerField(required=False, write_only=True)

    class Meta:
        model = Investment
        fields = [
            "id",
            "category",
            "name",
            "opened_on",
            "currency",
            "notes",
            "detail",
            "purchase",
            "current_price",
            "owner_id",
        ]
        extra_kwargs = {"opened_on": {"required": False}}

    def validate_opened_on(self, value):
        if value and value > date.today():
            raise serializers.ValidationError("Investment date cannot be in the future.")
        return value

    def _is_scheduled_sip(self, category, detail):
        return (
            category == Category.MUTUAL_FUND
            and detail.get("mode") == InvestmentMode.SIP
            and detail.get("sip_amount")
            and detail["sip_amount"] > 0
            and detail.get("scheme_code")
        )

    def validate(self, attrs):
        category = attrs["category"]

        detail_serializer = DETAIL_SERIALIZERS[category](data=attrs.get("detail") or {})
        detail_serializer.is_valid(raise_exception=True)
        attrs["detail"] = detail_serializer.validated_data

        # A scheduled SIP prices its own instalments, so no purchase is asked for.
        if self._is_scheduled_sip(category, attrs["detail"]):
            if not attrs.get("opened_on"):
                raise serializers.ValidationError(
                    {"opened_on": "Enter the date the SIP started."}
                )
            attrs["sip_auto"] = True
            return attrs

        if not attrs.get("purchase"):
            raise serializers.ValidationError(
                {"purchase": "Enter the purchase details for this investment."}
            )

        if category == Category.FIXED_DEPOSIT:
            # An FD has one authoritative start date: the deposit's own.
            start = attrs["detail"]["start_date"]
            if start > date.today():
                raise serializers.ValidationError(
                    {"detail": {"start_date": "Start date cannot be in the future."}}
                )
            attrs["opened_on"] = start
            attrs["purchase"]["txn_date"] = start
            attrs["purchase"]["quantity"] = Decimal("1")
        elif not attrs.get("opened_on"):
            attrs["opened_on"] = attrs["purchase"]["txn_date"]

        if attrs["purchase"]["txn_date"] != attrs["opened_on"]:
            raise serializers.ValidationError(
                {"purchase": {"txn_date": "Opening purchase must be dated as the investment date."}}
            )
        if attrs["purchase"]["price_per_unit"] <= 0:
            raise serializers.ValidationError(
                {"purchase": {"price_per_unit": "Purchase price must be greater than zero."}}
            )
        return attrs

    @db_transaction.atomic
    def create(self, validated_data):
        request = self.context["request"]
        detail_data = validated_data.pop("detail")
        # Absent for a scheduled SIP, which prices its own instalments.
        purchase = validated_data.pop("purchase", None)
        current_price = validated_data.pop("current_price", None)
        owner_id = validated_data.pop("owner_id", None)

        owner = request.user
        if owner_id and request.user.is_admin:
            from accounts.scoping import visible_users

            # Scoped rather than global: a family admin may only ever create on
            # behalf of their own family, and an owner outside it reads as
            # unknown rather than forbidden - no cross-family existence leak.
            owner = visible_users(request.user).filter(pk=owner_id, is_active=True).first()
            if owner is None:
                raise serializers.ValidationError({"owner_id": "Unknown or inactive user."})

        auto_sip = validated_data.pop("sip_auto", False)

        investment = Investment.objects.create(owner=owner, **validated_data)
        DETAIL_SERIALIZERS[investment.category].Meta.model.objects.create(
            investment=investment, **detail_data
        )

        if auto_sip:
            self._open_sip(investment, detail_data, request.user)
            return investment

        quantity = purchase["quantity"]
        Transaction.objects.create(
            investment=investment,
            kind=TransactionKind.BUY,
            txn_date=purchase["txn_date"],
            quantity=quantity,
            price_per_unit=purchase["price_per_unit"],
            charges=purchase["charges"],
            amount=metrics.money(quantity * purchase["price_per_unit"] + purchase["charges"]),
            notes=purchase.get("notes", ""),
            created_by=request.user,
        )

        if current_price is not None and investment.category != Category.FIXED_DEPOSIT:
            Valuation.objects.create(
                investment=investment,
                as_of=date.today(),
                price_per_unit=current_price,
                source=ValuationSource.MANUAL,
                created_by=request.user,
            )
        return investment


    def _open_sip(self, investment, detail_data, user):
        """Record the first instalment, then every one due since.

        The whole point of entering a start date is not typing out the months
        that followed it, so they are filled in here at each date's own NAV.
        """
        scheme_code = detail_data["scheme_code"]
        amount = detail_data["sip_amount"]

        try:
            opening = sip.first_instalment(scheme_code, amount, investment.opened_on)
        except prices.PriceUnavailable as exc:
            raise serializers.ValidationError({"detail": str(exc)}) from exc

        Transaction.objects.create(
            investment=investment,
            kind=TransactionKind.BUY,
            txn_date=investment.opened_on,
            quantity=opening["units"],
            price_per_unit=opening["nav"],
            charges=ZERO,
            amount=metrics.money(opening["units"] * opening["nav"]),
            notes="SIP instalment",
            created_by=user,
        )

        # Everything from the next due date to today, in one go.
        sip.catch_up(investment, user)


class InvestmentUpdateSerializer(serializers.ModelSerializer):
    """Descriptive edits only.

    Amounts, dates of money movement and status are deliberately absent: those
    change by posting a transaction, never by overwriting a field.
    """

    detail = serializers.DictField(write_only=True, required=False)

    class Meta:
        model = Investment
        fields = ["name", "notes", "detail"]

    def validate_detail(self, value):
        serializer = DETAIL_SERIALIZERS[self.instance.category](
            self.instance.detail, data=value, partial=True
        )
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        # An FD's start date is also the date of its opening transaction and of
        # the position itself. Letting it drift here would put three records out
        # of step, so it is fixed once the deposit is recorded.
        for field in IMMUTABLE_DETAIL_FIELDS.get(self.instance.category, ()):
            if field in validated and validated[field] != getattr(self.instance.detail, field):
                raise serializers.ValidationError(
                    {field: "This cannot be changed after the investment is created."}
                )
            validated.pop(field, None)
        return validated

    @db_transaction.atomic
    def update(self, instance, validated_data):
        detail_data = validated_data.pop("detail", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()

        if detail_data:
            detail = instance.detail
            for field, value in detail_data.items():
                setattr(detail, field, value)
            detail.save()
        return instance


class CloseSerializer(serializers.Serializer):
    """Close a position without a sale (e.g. a lapsed or transferred holding)."""

    closed_on = serializers.DateField()
    status = serializers.ChoiceField(choices=[Status.CLOSED, Status.MATURED])
    notes = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")

    def validate_closed_on(self, value):
        if value > date.today():
            raise serializers.ValidationError("Close date cannot be in the future.")
        if value < self.context["investment"].opened_on:
            raise serializers.ValidationError("Close date cannot precede the investment date.")
        return value


class MarketPriceSerializer(serializers.Serializer):
    """One rate for one price group - every holding in it, in one go.

    A rate is a property of the market, so this is the shape the user actually
    has: "gold is Rs 14,940 a gram today", not fifteen separate numbers that
    have to agree.
    """

    group = serializers.CharField(
        max_length=64, help_text="Price group key, e.g. METAL:GOLD or TICKER:GOLDBEES.NS."
    )
    price_per_unit = serializers.DecimalField(max_digits=18, decimal_places=6, min_value=ZERO)
    as_of = serializers.DateField(required=False)

    def validate_price_per_unit(self, value):
        if value <= 0:
            raise serializers.ValidationError("Enter a rate greater than zero.")
        return value

    def validate_as_of(self, value):
        if value > date.today():
            raise serializers.ValidationError("A rate cannot be dated in the future.")
        return value


def transaction_amount(txn):
    """Cash moved: charges add to a purchase and subtract from a sale."""
    gross = txn.quantity * txn.price_per_unit
    if txn.kind == TransactionKind.BUY:
        return metrics.money(gross + txn.charges)
    return metrics.money(gross - txn.charges)


class TransactionUpdateSerializer(serializers.ModelSerializer):
    """Correct a transaction that was entered wrongly.

    Only the facts of the transaction are editable. Its derived figures
    (`amount`, and for a sale the cost basis and realised gain) are always
    recomputed from those facts, never accepted from the client.
    """

    class Meta:
        model = Transaction
        fields = ["txn_date", "quantity", "price_per_unit", "charges", "notes"]
        extra_kwargs = {
            "quantity": {"min_value": Decimal("0.000001")},
            "price_per_unit": {"min_value": ZERO},
            "charges": {"min_value": ZERO},
        }

    def validate_txn_date(self, value):
        if value > date.today():
            raise serializers.ValidationError("Transaction date cannot be in the future.")
        return value

    def validate(self, attrs):
        investment = self.instance.investment
        txn_date = attrs.get("txn_date", self.instance.txn_date)

        if self.instance.kind == TransactionKind.SELL and self.instance.source_lot_id:
            if txn_date < self.instance.source_lot.txn_date:
                raise serializers.ValidationError(
                    {"txn_date": "Sale date cannot be before the purchase it comes from."}
                )

        # Apply the change to a detached copy of the ledger and check the whole
        # thing still holds together before anything is written.
        proposed = []
        for txn in Transaction.objects.filter(investment=investment).order_by("txn_date", "id"):
            if txn.pk == self.instance.pk:
                txn = copy.copy(txn)
                for field, value in attrs.items():
                    setattr(txn, field, value)
                txn.amount = transaction_amount(txn)
            proposed.append(txn)

        problem = metrics.ledger_problem(proposed)
        if problem:
            raise serializers.ValidationError({"detail": problem})
        return attrs
