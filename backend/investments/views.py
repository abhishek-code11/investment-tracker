from datetime import date
from decimal import Decimal
import json
import logging

from django.db import transaction as db_transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from django.http import Http404
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Family
from accounts.permissions import IsAdminRole
from accounts.scoping import visible_users
from config.params import date_param, int_param

from . import brokers, churn, importing, ipo, ledger, metrics, notifications, prices, reports, securities, sip
from .models import (
    Category,
    Investment,
    InvestmentMode,
    NoticeState,
    Security,
    SecurityKind,
    Status,
    Transaction,
    TransactionKind,
    Valuation,
    ValuationSource,
)
from .serializers import (
    BuySerializer,
    CloseSerializer,
    MarketPriceSerializer,
    InvestmentCreateSerializer,
    InvestmentDetailSerializer,
    InvestmentSerializer,
    DemergerSerializer,
    ImportDemergerSerializer,
    InvestmentUpdateSerializer,
    OpeningPositionSerializer,
    SecuritySerializer,
    SellSerializer,
    TransactionSerializer,
    TransactionUpdateSerializer,
    transaction_amount,
    ValuationSerializer,
)

ORDERABLE = {"name", "opened_on", "created_at", "status", "category"}


#: Ledger reads and writes live in `ledger`, so the import posts trades through
#: exactly the same code as these endpoints.
_ledger = ledger.ledger_of


def _transactions_payload(investment):
    """Transactions with how much of each purchase is still unsold."""
    transactions = list(investment.transactions.all())
    remaining = {
        lot["txn"].id: lot["remaining"] for lot in metrics.build_lots(transactions)["lots"]
    }
    return TransactionSerializer(
        transactions, many=True, context={"lot_remaining": remaining}
    ).data



def _owner_filter(request):
    """The `owner` query parameter, honoured only for admins."""
    owner = int_param(request.query_params, "owner")
    return owner if owner and request.user.is_admin else None


logger = logging.getLogger(__name__)

#: Typed back before an irreversible sweep. One deliberate word is the whole
#: difference between "clear this out" and a misfired click.
ERASE_WORD = "DELETE"


def _family_filter(request):
    """The `family` query parameter, honoured only for super admins.

    A family admin is pinned to their own family inside
    `visible_investments`, so their request never needs to name one - and a
    name they do send is ignored rather than trusted.
    """
    family = int_param(request.query_params, "family")
    return family if family and request.user.is_super_admin else None


def _scope(request):
    """Owner and family filters for the caller, as positional scope args."""
    return _owner_filter(request), _family_filter(request)


def _list_totals(pairs):
    """Portfolio figures for a set of rows, plus the sums of the list's columns.

    The table shows, per row, the cost and value of what is still held for an
    open position, and cost and proceeds for a closed one. `invested_shown` and
    `value_shown` are the sums of those two columns, so they add up to what is
    on screen.
    """
    totals = metrics.portfolio_totals([summary for _, summary in pairs])
    totals["count"] = len(pairs)
    totals["invested_shown"] = metrics.money(
        sum(s["invested"] if inv.status == Status.ACTIVE else s["total_invested"] for inv, s in pairs)
    )
    totals["value_shown"] = metrics.money(
        sum(s["current_value"] if inv.status == Status.ACTIVE else s["total_proceeds"] for inv, s in pairs)
    )
    # The gain and return *of those two columns*, so the tiles add up: for a
    # held position that is the gain on what is still held. `total_gain` also
    # counts profit already booked by part-selling a position that is still
    # held, against a cost that includes the units sold - true, but it does not
    # reconcile with "invested" and "value" as shown. That booked part is
    # reported on its own instead, and listed per sale under "Closed".
    totals["gain_shown"] = metrics.money(totals["value_shown"] - totals["invested_shown"])
    totals["return_pct_shown"] = metrics._pct(totals["gain_shown"], totals["invested_shown"])
    totals["booked_on_held"] = metrics.money(
        sum(s["booked_gain"] for inv, s in pairs if inv.status == Status.ACTIVE)
    )
    return totals


class InvestmentPagination(PageNumberPagination):
    """25 a page unless the list asks for more with `?page_size=`.

    ponytail: "All" on the list is the cap below; raise it, or stream, if a
    family ever holds more than a thousand positions.
    """

    page_size = 25
    page_size_query_param = "page_size"
    max_page_size = 1000


class InvestmentViewSet(viewsets.ModelViewSet):
    """Investments, scoped to what the caller is allowed to see.

    Authorisation lives in `get_queryset`, so a member asking for someone
    else's id gets a 404 - no object, no existence leak, no per-view `if`.
    """

    throttle_scope = "write"
    pagination_class = InvestmentPagination

    def list(self, request, *args, **kwargs):
        """One page of rows, plus totals over *every* row the filters match.

        The totals cover the whole filtered list, not just this page, so they
        answer "what does this selection add up to" whatever the page size.
        """
        response = super().list(request, *args, **kwargs)
        response.data["totals"] = _list_totals(
            reports.summarise_all(self.filter_queryset(self.get_queryset()))
        )
        # The rows on this page alone, so the figures can match what is on
        # screen whatever page size is chosen.
        response.data["page_totals"] = _list_totals(
            reports.summarise_all(self.paginator.page.object_list)
        )
        return response

    def get_queryset(self):
        queryset = reports.loaded(reports.visible_investments(self.request.user, *_scope(self.request)))
        params = self.request.query_params

        category = params.get("category")
        if category:
            queryset = queryset.filter(category=category)

        status_param = params.get("status")
        if status_param == "OPEN":
            queryset = queryset.filter(status=Status.ACTIVE)
        elif status_param == "CLOSED":
            queryset = queryset.exclude(status=Status.ACTIVE)
        elif status_param:
            queryset = queryset.filter(status=status_param)

        search = (params.get("search") or "").strip()
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search)
                | Q(notes__icontains=search)
                | Q(stock_detail__symbol__icontains=search)
                | Q(mutual_fund_detail__amc__icontains=search)
                | Q(fixed_deposit_detail__institution__icontains=search)
            )

        if self.action == "sales":  # the dates there are sale dates, see `sales`
            return queryset

        date_from = date_param(params, "date_from")
        if date_from:
            queryset = queryset.filter(opened_on__gte=date_from)
        date_to = date_param(params, "date_to")
        if date_to:
            queryset = queryset.filter(opened_on__lte=date_to)

        ordering = params.get("ordering") or "-opened_on"
        if ordering.lstrip("-") in ORDERABLE:
            queryset = queryset.order_by(ordering, "-id")
        return queryset

    def get_serializer_class(self):
        if self.action == "create":
            return InvestmentCreateSerializer
        if self.action in {"update", "partial_update"}:
            return InvestmentUpdateSerializer
        if self.action == "retrieve":
            return InvestmentDetailSerializer
        return InvestmentSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        investment = serializer.save()
        investment = self.get_queryset().get(pk=investment.pk)
        return Response(
            InvestmentDetailSerializer(investment, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        super().update(request, *args, **kwargs)
        investment = self.get_queryset().get(pk=self.get_object().pk)
        return Response(
            InvestmentDetailSerializer(investment, context=self.get_serializer_context()).data
        )

    def destroy(self, request, *args, **kwargs):
        """Delete only a position that never realised anything.

        Once money has been taken out, the record is history: close it instead.
        """
        investment = self.get_object()
        if investment.transactions.filter(kind=TransactionKind.SELL).exists():
            raise ValidationError(
                {"detail": "This investment has recorded sales and cannot be deleted. Close it instead."}
            )
        investment.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=["get"])
    def sales(self, request):
        """Every sale in scope, newest first - one row per trade.

        A partial sale leaves its holding ACTIVE, so a list of closed *holdings*
        never shows it. This lists the trades instead, from still-held and
        exited positions alike. Scope, category and search are the holding
        list's own (`get_queryset`); `date_from`/`date_to` are sale dates here.
        """
        sales = (
            Transaction.objects.filter(
                investment__in=self.get_queryset().values("pk"), kind=TransactionKind.SELL
            )
            .select_related("investment__owner")
            .order_by("-txn_date", "-id")
        )
        date_from = date_param(request.query_params, "date_from")
        if date_from:
            sales = sales.filter(txn_date__gte=date_from)
        date_to = date_param(request.query_params, "date_to")
        if date_to:
            sales = sales.filter(txn_date__lte=date_to)

        def totals(rows):
            proceeds = sum((row["proceeds"] for row in rows), Decimal("0"))
            cost = sum((row["cost_basis"] or Decimal("0") for row in rows), Decimal("0"))
            gain = sum((row["realized_gain"] or Decimal("0") for row in rows), Decimal("0"))
            return {
                "count": len(rows),
                "proceeds": metrics.money(proceeds),
                "cost_basis": metrics.money(cost),
                "realized_gain": metrics.money(gain),
                "return_pct": metrics._pct(gain, cost),
            }

        def row(sale):
            holding = sale.investment
            return {
                "id": sale.id,
                "investment_id": holding.id,
                "name": holding.name,
                "category": holding.category,
                "owner_name": holding.owner.display_name,
                "holding_status": holding.status,
                "txn_date": sale.txn_date,
                "quantity": sale.quantity,
                "price_per_unit": sale.price_per_unit,
                "proceeds": sale.amount,
                "cost_basis": sale.cost_basis,
                "realized_gain": sale.realized_gain,
                "return_pct": metrics._pct(sale.realized_gain, sale.cost_basis)
                if sale.cost_basis is not None and sale.realized_gain is not None
                else None,
            }

        page = [row(sale) for sale in self.paginate_queryset(sales)]
        response = self.get_paginated_response(page)
        # ponytail: totals replay every matching sale in Python; an aggregate
        # query if a family's sale count ever makes this slow.
        response.data["totals"] = totals([row(sale) for sale in sales])
        response.data["page_totals"] = totals(page)
        return response

    @action(detail=False, methods=["post"], url_path="delete")
    @db_transaction.atomic
    def erase(self, request):
        """Delete holdings: the chosen ones, or every one in scope.

        `destroy` refuses an investment that has realised money, because at
        that point deleting it is usually a mistake and closing it was meant.
        This is the other intent said out loud - erasing records on purpose -
        so it takes the sales and their booked gains with it. The UI says so
        before it asks, and `all` additionally has to be spelled out.

        Authorisation is the scoping helper and nothing else: `owner` narrows
        what the caller could already see and can never widen it, so a member
        naming somebody else's id erases nothing rather than somebody else's
        portfolio.
        """
        scope = reports.visible_investments(request.user, int_param(request.data, "owner"))

        ids = request.data.get("ids")
        if str(request.data.get("all", "")).lower() in {"1", "true", "yes", "on"}:
            if str(request.data.get("confirm", "")).strip().upper() != ERASE_WORD:
                raise ValidationError({"confirm": [f"Type {ERASE_WORD} to erase everything."]})
        elif ids:
            if not isinstance(ids, list):
                raise ValidationError({"ids": ["Send a list of investment ids."]})
            try:
                ids = [int(value) for value in ids]
            except (TypeError, ValueError):
                raise ValidationError({"ids": ["Investment ids must be whole numbers."]})
            scope = scope.filter(pk__in=ids)
        else:
            raise ValidationError({"ids": ["Choose what to delete."]})

        names = list(scope.values_list("name", flat=True))
        if not names:
            return Response({"investments": 0, "transactions": 0, "names": []})

        # `Transaction.source_lot` PROTECTs the purchase a sale came out of, so
        # that link goes before the rows can.
        Transaction.objects.filter(investment__in=scope).update(source_lot=None)
        _, per_model = scope.delete()

        # No audit table in this app, so the log is the record of who erased
        # what - the rows themselves are gone.
        logger.warning(
            "%s erased %d investment(s): %s",
            request.user.username,
            per_model.get("investments.Investment", 0),
            ", ".join(names[:20]) + (" ..." if len(names) > 20 else ""),
        )
        return Response(
            {
                "investments": per_model.get("investments.Investment", 0),
                "transactions": per_model.get("investments.Transaction", 0),
                "names": names[:20],
            }
        )

    def _sync_opened_on(self, investment):
        ledger.sync_opened_on(investment)

    def _sync_status(self, investment, closed_on=None):
        ledger.sync_status(investment, closed_on=closed_on)

    def _respond_with(self, investment):
        investment = self.get_queryset().get(pk=investment.pk)
        return Response(
            InvestmentDetailSerializer(investment, context=self.get_serializer_context()).data
        )

    @action(detail=True, methods=["post"])
    @db_transaction.atomic
    def buy(self, request, pk=None):
        """Add units to an existing position (a further purchase or SIP instalment)."""
        investment = self.get_object()
        if investment.status != Status.ACTIVE:
            raise ValidationError({"detail": "This investment is closed."})

        serializer = BuySerializer(data=request.data, context={"investment": investment})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        ledger.record_buy(
            investment,
            txn_date=data["txn_date"],
            quantity=data["quantity"],
            price_per_unit=data["price_per_unit"],
            charges=data["charges"],
            notes=data.get("notes", ""),
            user=request.user,
        )
        return self._respond_with(investment)

    @action(detail=True, methods=["post"])
    @db_transaction.atomic
    def sell(self, request, pk=None):
        """Sell part or all of a position.

        The realised gain and the cost basis consumed are computed here and
        frozen onto the row: the original purchase is never touched.
        """
        investment = self.get_object()
        # Same gate as `buy`: a position closed without a sale still has units
        # in the ledger, and selling out of it would silently reopen it.
        if investment.status != Status.ACTIVE:
            raise ValidationError({"detail": "This investment is closed."})

        serializer = SellSerializer(data=request.data, context={"investment": investment})
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        ledger.record_sell(
            investment,
            txn_date=data["txn_date"],
            quantity=data["quantity"],
            price_per_unit=data["price_per_unit"],
            charges=data["charges"],
            lot_id=data.get("lot") or None,
            notes=data.get("notes", ""),
            user=request.user,
        )
        return self._respond_with(investment)

    @action(detail=True, methods=["post"])
    def close(self, request, pk=None):
        """Close a position without proceeds (lapsed, transferred, written off)."""
        investment = self.get_object()
        if investment.status != Status.ACTIVE:
            raise ValidationError({"detail": "This investment is already closed."})

        serializer = CloseSerializer(data=request.data, context={"investment": investment})
        serializer.is_valid(raise_exception=True)
        investment.status = serializer.validated_data["status"]
        investment.closed_on = serializer.validated_data["closed_on"]
        if serializer.validated_data.get("notes"):
            investment.notes = f"{investment.notes}\n{serializer.validated_data['notes']}".strip()
        investment.save(update_fields=["status", "closed_on", "notes", "updated_at"])
        return self._respond_with(investment)

    def _markable(self):
        """The open holdings a rate may be written onto, for this caller.

        A rate is a market fact, but whose books it lands in is still an
        authorisation question - so the peer set comes out of the same scoping
        helper as every other read, never `.objects.all()`.
        """
        return prices.priceable(
            reports.loaded(reports.visible_investments(self.request.user)).filter(
                status=Status.ACTIVE
            )
        )

    @action(detail=True, methods=["get", "post"])
    def valuations(self, request, pk=None):
        """Price marks. POST re-marks a date; FDs are formula-valued and reject marks.

        The rate is applied to every holding priced off the same market, not
        just this one: a gram of gold is worth a gram of gold, so marking one
        bar and leaving the other at last month's rate would report a portfolio
        that does not exist. Each peer is scaled by its own purity.
        """
        investment = self.get_object()

        if request.method == "GET":
            return Response(ValuationSerializer(investment.valuations.all(), many=True).data)

        if investment.category == Category.FIXED_DEPOSIT:
            raise ValidationError(
                {"detail": "A fixed deposit is valued from its interest rate, not a price mark."}
            )

        serializer = ValuationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Entered against this holding, so read it as this holding's own price
        # and back out the shared rate it implies before spreading it.
        reference = prices.to_reference(investment, serializer.validated_data["price_per_unit"])
        marked = prices.mark_group(
            prices.peers(investment, self._markable()),
            reference,
            serializer.validated_data["as_of"],
            request.user,
        )

        response = self._respond_with(investment)
        response.data["marked"] = {
            "count": len(marked),
            "group": prices.plan_key(investment),
            "group_label": (
                prices.group_label(prices.plan_key(investment))
                if prices.plan_key(investment)
                else None
            ),
            "reference": reference.quantize(Decimal("0.0001")),
            "holdings": [row["name"] for row in marked],
        }
        return response

    @action(detail=True, methods=["get", "post"], url_path="sip-instalments")
    def sip_instalments(self, request, pk=None):
        """What the SIP schedule owes, and (on POST) record it.

        GET proposes; POST commits. Instalments are never posted on their own:
        a mandate can bounce or be paused, and inventing transactions would
        quietly corrupt the returns this whole app exists to report.
        """
        investment = self.get_object()
        schedule = sip.schedule_summary(investment)
        if schedule is None:
            raise ValidationError({"detail": "This investment is not set up as a SIP."})
        if not schedule["has_schedule"]:
            raise ValidationError(
                {"detail": "Set the SIP instalment amount before catching up instalments."}
            )

        rows, problem = sip.build_instalments(investment)
        if problem:
            raise ValidationError({"detail": problem})

        if request.method == "GET":
            return Response({"schedule": schedule, "instalments": rows})

        priced = [row for row in rows if row["units"]]
        if not priced:
            raise ValidationError({"detail": "Nothing is due to be posted."})

        with db_transaction.atomic():
            Transaction.objects.bulk_create(
                [
                    Transaction(
                        investment=investment,
                        kind=TransactionKind.BUY,
                        txn_date=row["txn_date"],
                        quantity=row["units"],
                        price_per_unit=row["nav"],
                        charges=0,
                        amount=metrics.money(row["units"] * row["nav"]),
                        notes="SIP instalment",
                        created_by=request.user,
                    )
                    for row in priced
                ]
            )
            self._sync_status(investment)
            self._sync_opened_on(investment)

        return self._respond_with(investment)

    @action(detail=True, methods=["get"])
    def transactions(self, request, pk=None):
        investment = self.get_object()
        return Response(_transactions_payload(investment))

    @action(
        detail=True,
        methods=["patch", "delete"],
        url_path=r"transactions/(?P<txn_id>[0-9]+)",
    )
    @db_transaction.atomic
    def transaction(self, request, pk=None, txn_id=None):
        """Correct or remove one recorded transaction.

        Reached through `get_object`, so a transaction can only ever be touched
        by someone allowed to see the investment that owns it.

        Any change here re-books every later sale: the cost basis and gain
        frozen at sale time were derived from figures that have just moved, and
        leaving them would report a profit the ledger no longer supports.
        """
        investment = self.get_object()
        try:
            txn = investment.transactions.get(pk=txn_id)
        except Transaction.DoesNotExist:
            raise Http404

        if request.method == "DELETE":
            return self._delete_transaction(investment, txn)

        serializer = TransactionUpdateSerializer(txn, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        updated.amount = transaction_amount(updated)
        updated.save(update_fields=["amount"])

        self._rebook(investment)
        return self._respond_with(investment)

    def _delete_transaction(self, investment, txn):
        if txn.kind == TransactionKind.BUY:
            if txn.sales.exists():
                raise ValidationError(
                    {
                        "detail": (
                            "This purchase has sales recorded against it. Remove those sales "
                            "first, or edit this purchase instead."
                        )
                    }
                )
            remaining = [item for item in _ledger(investment) if item.pk != txn.pk]
            problem = metrics.ledger_problem(remaining)
            if problem:
                raise ValidationError({"detail": problem})

        if investment.transactions.count() == 1:
            raise ValidationError(
                {
                    "detail": (
                        "An investment needs at least one purchase. Delete the whole "
                        "investment instead."
                    )
                }
            )

        txn.delete()
        self._rebook(investment)  # also moves the opening date if it needs to
        return self._respond_with(investment)

    def _rebook(self, investment):
        """Recompute dependent sales, then bring status and dates back in step."""
        transactions = _ledger(investment)
        for sale in metrics.rebook_sales(transactions):
            sale.save(update_fields=["cost_basis", "realized_gain", "amount"])
        self._sync_status(investment)
        self._sync_opened_on(investment)

    @action(detail=False, methods=["post"], url_path="refresh-prices", throttle_scope="prices")
    def refresh_prices(self, request):
        """Pull live prices for every priceable holding the caller can see.

        Scoped through `get_queryset`, so this can only ever touch the caller's
        own investments (or, for an admin, the user they are filtered to). The
        active list filters apply, so refreshing while filtered to Stocks
        refreshes exactly what is on screen.
        """
        # Bring SIPs up to date first, so a newly posted instalment is included
        # in the very same refresh rather than a run behind.
        added, sip_problems = self._catch_up_sips(request)

        queryset = self.get_queryset().filter(
            status=Status.ACTIVE, category__in=prices.SUPPORTED_CATEGORIES
        )
        # A company that changed ticker is followed before Yahoo is asked, so
        # the rename costs no failed refresh. Only the caller's own scope moves.
        _, followed = securities.sync_holdings(list(queryset.values_list("id", flat=True)))
        report = prices.refresh_prices(list(queryset), request.user)
        report["sip_instalments_added"] = added
        report["sip_problems"] = sip_problems
        report["tickers_updated"] = followed
        # New listings and renames reach the master in the background; this
        # refresh does not wait for them.
        report["stock_list_refreshing"] = securities.refresh_list_if_stale()

        if not report["updated"] and not report["failed"]:
            report["detail"] = "There are no holdings that can be priced automatically yet."
        return Response(report)

    def _catch_up_sips(self, request):
        """Post any SIP instalments that have fallen due, for everything visible."""
        added, problems = 0, []
        scheduled = self.get_queryset().filter(
            status=Status.ACTIVE,
            category=Category.MUTUAL_FUND,
            mutual_fund_detail__mode=InvestmentMode.SIP,
        )
        for investment in scheduled:
            with db_transaction.atomic():
                count, problem = sip.catch_up(investment, request.user)
                if count:
                    self._sync_opened_on(investment)
                    self._sync_status(investment)
            added += count
            if problem:
                problems.append({"id": investment.id, "name": investment.name, "reason": problem})
        return added, problems

    @action(detail=True, methods=["post"])
    @db_transaction.atomic
    def demerge(self, request, pk=None):
        """Divide this holding's cost with the company it was demerged into.

        Reached through `get_object`, and the receiving holding is resolved
        through the same scoped queryset, so neither end can be one the caller
        is not allowed to see.

        The cost moves, it is not created: what leaves here is what the new
        shares carry, and each parcel of them is dated on the purchase it came
        out of, because that is where their holding period starts.
        """
        investment = self.get_object()
        serializer = DemergerSerializer(
            data=request.data,
            context={"investment": investment, "visible": self.get_queryset()},
        )
        serializer.is_valid(raise_exception=True)

        try:
            ledger.record_demerger(
                investment,
                txn_date=serializer.validated_data["txn_date"],
                child=serializer.child,
                units=serializer.validated_data["units"],
                cost_percent=serializer.validated_data["cost_percent"],
                user=request.user,
            )
        except ValueError as exc:
            raise ValidationError({"detail": str(exc)}) from exc

        return self._respond_with(investment)

    @action(detail=True, methods=["get"], url_path="priceable")
    def priceable(self, request, pk=None):
        """Whether this holding can be priced, and by what."""
        plan = prices.price_plan(self.get_object()) or {}
        return Response(
            {
                "can_fetch": bool(plan.get("via")),
                "via": plan.get("via"),
                "reason": plan.get("reason"),
            }
        )

    @action(detail=True, methods=["post"], url_path="refresh-price", throttle_scope="prices")
    def refresh_price(self, request, pk=None):
        """Pull a live price for one holding and return it fully recalculated."""
        investment = self.get_object()
        if investment.status != Status.ACTIVE:
            raise ValidationError({"detail": "This investment is closed."})
        if securities.sync_holdings([investment.pk])[1]:
            investment = self.get_object()  # its ticker just moved; read it fresh

        report = prices.refresh_prices([investment], request.user)
        if report["failed"]:
            raise ValidationError({"detail": report["failed"][0]["reason"]})
        if report["skipped"]:
            raise ValidationError({"detail": report["skipped"][0]["reason"]})
        return self._respond_with(investment)


class MarketPriceView(APIView):
    """Rates by market rather than by holding.

    GET lists every price group the caller holds something in - one row per
    market, with the rate currently in force and how many holdings it covers.
    POST sets one, which is the same write the per-holding mark performs; the
    two are deliberately the same operation reached from either end.
    """

    throttle_scope = "write"

    def _markable(self):
        return prices.priceable(
            reports.loaded(reports.visible_investments(self.request.user)).filter(
                status=Status.ACTIVE
            )
        )

    def get(self, request):
        return Response({"groups": prices.groups_in_scope(self._markable())})

    def post(self, request):
        serializer = MarketPriceSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        group = serializer.validated_data["group"]

        holdings = [item for item in self._markable() if prices.plan_key(item) == group]
        if not holdings:
            # Not "forbidden": a group the caller holds nothing in simply is not
            # theirs to see, the same 404 rule the rest of the API follows.
            raise Http404

        marked = prices.mark_group(
            holdings,
            serializer.validated_data["price_per_unit"],
            serializer.validated_data.get("as_of") or date.today(),
            request.user,
        )
        return Response(
            {
                "group": group,
                "group_label": prices.group_label(group),
                "count": len(marked),
                "holdings": marked,
                "detail": (
                    f"{prices.group_label(group)} set for {len(marked)} "
                    f"{'holding' if len(marked) == 1 else 'holdings'}."
                ),
            }
        )


class SecuritySearchView(APIView):
    """Type-ahead over the locally mirrored exchange listing.

    Nobody should have to remember that Infosys trades as INFY. Searching by
    company name, symbol or ISIN against our own indexed table keeps this a
    single fast query with no outbound call per keystroke.
    """

    def get(self, request):
        query = (request.query_params.get("q") or "").strip()
        if len(query) < 2:
            return Response([])

        try:
            limit = max(1, min(int(request.query_params.get("limit", 12)), 25))
        except (TypeError, ValueError):
            limit = 12

        upper = query.upper()
        queryset = Security.objects.filter(is_active=True)

        # A stock form should not offer fund schemes, and vice versa.
        kinds = [k for k in (request.query_params.get("kind") or "").split(",") if k]
        if kinds:
            queryset = queryset.filter(kind__in=kinds)

        # Every word must appear somewhere in the name, so "gold bees" finds
        # NIPINDETFGOLDBEES and "parag parikh flexi" narrows instead of widening.
        by_name = Q()
        for token in query.split():
            by_name &= Q(name__icontains=token)

        matches = queryset.filter(
            by_name | Q(symbol__istartswith=upper) | Q(isin__iexact=upper)
        )[:120]

        def rank(security):
            """Exact symbol first, then symbol prefix, then where the name matches."""
            name = security.name.upper()
            if security.symbol == upper or security.isin == upper:
                return (0, security.symbol)
            if security.symbol.startswith(upper):
                return (1, len(security.symbol), security.symbol)
            if name.startswith(upper):
                return (2, len(name), security.symbol)
            return (3, name.find(upper), security.symbol)

        ordered = sorted(matches, key=rank)
        return Response(SecuritySerializer(ordered[:limit], many=True).data)


def _timeline_months(request):
    """How far back the value-over-time chart reaches. Clamped, not trusted.

    ponytail: the whole series is recomputed per request; cache it if the ten
    year view starts costing more than a few hundred milliseconds.
    """
    try:
        months = int(request.query_params.get("months", 12))
    except (TypeError, ValueError):
        return 12
    return max(1, min(months, 120))


class DashboardView(APIView):
    """Portfolio overview: the caller's own, one member's, or a whole family's."""

    def get(self, request):
        owner_id, family_id = _scope(request)
        investments = list(
            reports.loaded(reports.visible_investments(request.user, owner_id, family_id))
        )
        pairs = reports.summarise_all(investments)

        scope_user = request.user
        if owner_id:
            # Resolved through the scoped roster, so the name of a member the
            # caller may not see never comes back in the payload.
            scope_user = visible_users(request.user).filter(pk=owner_id).first() or request.user

        family = None
        if family_id:
            family = Family.objects.filter(pk=family_id).first()
        elif request.user.administers_family_id:
            family = request.user.family

        aggregate_view = request.user.is_admin and not owner_id
        if aggregate_view:
            scope_name = family.name if family else "All families"
        else:
            scope_name = scope_user.display_name or scope_user.username

        return Response(
            {
                "scope": {
                    "user_id": None if aggregate_view else scope_user.id,
                    "user_name": scope_name,
                    "is_family_view": aggregate_view,
                    "family_id": family.id if family else None,
                    "family_name": family.name if family else None,
                },
                "totals": reports.portfolio(pairs),
                "categories": reports.by_category(pairs),
                "timeline": reports.value_timeline(investments, months=_timeline_months(request)),
                "recent": reports.history(pairs, limit=8),
            }
        )


class CategoryReportView(APIView):
    def get(self, request):
        pairs = reports.summarise_all(
            reports.loaded(reports.visible_investments(request.user, *_scope(request)))
        )
        return Response({"totals": reports.portfolio(pairs), "categories": reports.by_category(pairs)})


class UserReportView(APIView):
    """Member-wise portfolio comparison.

    Scoped like every other read: a family admin compares only their own
    household, a super admin compares everyone or one family via `?family=`.
    Both the investments and the roster of users come from the scoping helpers
    rather than from `.objects.all()`, so a family admin cannot see a member of
    another family even as a zero row.
    """

    permission_classes = [IsAdminRole]

    def get(self, request):
        family_id = _family_filter(request)
        investments = list(
            reports.loaded(reports.visible_investments(request.user, None, family_id))
        )
        by_owner = {}
        for investment in investments:
            by_owner.setdefault(investment.owner_id, []).append(investment)

        rows = reports.by_user(
            [
                (user, reports.summarise_all(by_owner.get(user.id, [])))
                for user in visible_users(request.user, family_id)
            ]
        )
        pairs = reports.summarise_all(investments)
        return Response({"totals": reports.portfolio(pairs), "users": rows})


class PerformanceReportView(APIView):
    """Every holding and every purchase lot with its return, for hold-or-sell calls.

    Rows carry a holding-period bucket so the client can filter instantly rather
    than round-tripping for each dropdown change.
    """

    def get(self, request):
        pairs = reports.summarise_all(
            reports.loaded(reports.visible_investments(request.user, *_scope(request)))
        )
        return Response(reports.performance(pairs))


class ChurnReportView(APIView):
    """What to trim, hold a little longer, or harvest - and why.

    Scoped like every other read: a member sees only their own holdings.
    """

    def get(self, request):
        investments = list(
            reports.loaded(reports.visible_investments(request.user, *_scope(request)))
        )
        pairs = reports.summarise_all(investments)
        return Response(churn.analyse(pairs))


class MaturityReportView(APIView):
    """Deposits maturing in the next `?months=` (all to come if absent), by month."""

    def get(self, request):
        months = int_param(request.query_params, "months")
        if months is not None and not 1 <= months <= 120:
            raise ValidationError({"months": "Must be between 1 and 120."})
        investments = reports.visible_investments(request.user, *_scope(request)).filter(
            category=Category.FIXED_DEPOSIT, status=Status.ACTIVE
        )
        pairs = reports.summarise_all(reports.loaded(investments))
        return Response(reports.maturities(pairs, months=months))


class HistoryReportView(APIView):
    def get(self, request):
        investments = list(reports.loaded(reports.visible_investments(request.user, *_scope(request))))
        pairs = reports.summarise_all(investments)
        closed = [
            {
                "id": inv.id,
                "name": inv.name,
                "category": inv.category,
                "status": inv.status,
                "opened_on": inv.opened_on,
                "closed_on": inv.closed_on,
                "total_invested": summary["total_invested"],
                "total_proceeds": summary["total_proceeds"],
                "realized_gain": summary["realized_gain"],
                "return_pct": summary["return_pct"],
                "holding_period": summary["holding_period"],
            }
            for inv, summary in pairs
            if inv.status != Status.ACTIVE
        ]
        return Response(
            {
                "monthly": reports.monthly_activity(pairs),
                "events": reports.history(pairs),
                "closed": sorted(closed, key=lambda row: row["closed_on"] or date.min, reverse=True),
            }
        )


class NotificationView(APIView):
    """What the portfolio currently warrants telling somebody, and its state.

    The notices are worked out from the ledger on every call rather than stored
    (`investments.notifications` says why); what is stored is only whether this
    reader has seen each one or put it away. Scoped like every other read, so a
    member's bell carries their own holdings and an admin's carries the
    family's - and because the state is per user, two admins looking at the
    same family each keep their own.
    """

    #: A notice nobody generated is not a notice. Marking is limited to keys
    #: that came out of this same computation, so a stray client cannot fill the
    #: table with rows that mean nothing.
    def _build(self, request):
        investments = list(
            reports.loaded(reports.visible_investments(request.user, *_scope(request)))
        )
        pairs = reports.summarise_all(investments)
        return notifications.build(pairs, show_owner=request.user.is_admin)

    def _payload(self, request, notices):
        states = {
            state.key: state
            for state in NoticeState.objects.filter(
                user=request.user, key__in=[notice["key"] for notice in notices]
            )
        }
        shown, unread = [], 0
        for notice in notices:
            state = states.get(notice["key"])
            if state is not None and state.dismissed_at is not None:
                continue
            seen = state is not None and state.seen_at is not None
            unread += 0 if seen else 1
            shown.append({**notice, "seen": seen})
        return {"notices": shown, "unread": unread, "kinds": notifications.kinds()}

    def get(self, request):
        return Response(self._payload(request, self._build(request)))

    def post(self, request):
        """Mark notices seen, or put them away. Returns the refreshed list."""
        action = str(request.data.get("action") or "").lower()
        if action not in {"seen", "dismiss"}:
            raise ValidationError({"action": ["Must be 'seen' or 'dismiss'."]})

        notices = self._build(request)
        live = {notice["key"] for notice in notices}
        if request.data.get("all"):
            keys = live
        else:
            asked = request.data.get("keys") or []
            if not isinstance(asked, list):
                raise ValidationError({"keys": ["Send a list of notice keys."]})
            keys = {str(key) for key in asked} & live

        field = "seen_at" if action == "seen" else "dismissed_at"
        now = timezone.now()
        # ponytail: one upsert per key. Bounded by the number of live notices
        # (tens), so a bulk upsert would be more code for no measurable gain.
        for key in sorted(keys):
            NoticeState.objects.update_or_create(
                user=request.user, key=key, defaults={field: now}
            )
        return Response(self._payload(request, notices))


class ImportView(APIView):
    """Import a broker's own tradebooks.

    One endpoint does the preview and the commit, because two endpoints could
    disagree: the same uploads are read, detected, parsed and reconciled the
    same way both times, and `confirm` is the only difference between showing
    what would happen and doing it. Nothing is stored between the two calls, so
    there is no half-finished import to clean up if the user walks away.

    Several files reconcile as **one batch** rather than one after another. A
    year's trading is exported a quarter at a time, and a sale in one file is
    routinely paid for by a purchase in another; planning them together is what
    lets that sale find its lot instead of being refused for a missing cost.
    """

    throttle_scope = "write"

    #: A tradebook is a few hundred kilobytes; anything past this is not one.
    MAX_BYTES = 5 * 1024 * 1024

    #: Enough for a few years exported a quarter at a time.
    MAX_FILES = 12

    #: One per blocked instrument, and a preview that lists more than this is
    #: not a file anybody is about to reconcile by hand.
    MAX_OPENINGS = 200

    def post(self, request):
        uploads = request.FILES.getlist("file")
        if not uploads:
            raise ValidationError({"file": ["Choose a tradebook file to import."]})
        if len(uploads) > self.MAX_FILES:
            raise ValidationError(
                {"file": [f"That is more than {self.MAX_FILES} files at once."]}
            )
        too_big = next((item for item in uploads if item.size > self.MAX_BYTES), None)
        if too_big is not None:
            raise ValidationError({"file": [f"{too_big.name} is larger than 5 MB."]})

        owner = self._owner(request)
        forced = (request.data.get("broker") or "").upper()

        readings = []
        for upload in uploads:
            try:
                sheets = brokers.read(upload)
            except brokers.ImportProblem as problem:
                raise ValidationError({"file": [f"{upload.name}: {problem}"]})
            readings.append((upload, sheets, brokers.detect(sheets, forced_broker=forced)))

        payload = {
            "detections": [
                self._detected(detection, sheets, upload.name)
                for upload, sheets, detection in readings
            ],
            "owner_id": owner.id,
        }

        # Not confident is not an error: the file is fine, we just will not
        # guess whose it is. The client asks, and sends `broker` next time. One
        # unreadable file holds up the batch rather than being quietly dropped
        # from a preview that would then read as "this is everything".
        if any(not detection.is_confident for _, _, detection in readings):
            return Response(payload)

        trades, row_problems = [], []
        for upload, sheets, detection in readings:
            parsed, problems = brokers.parse(sheets, detection, source=upload.name)
            trades.extend(parsed)
            row_problems.extend(problems)

        groups = importing.plan(
            trades,
            owner=owner,
            visible=reports.loaded(reports.visible_investments(request.user)),
            openings=self._openings(request),
            demergers=self._demergers(request),
        )
        payload["preview"] = importing.summarise(groups, row_problems)

        if str(request.data.get("confirm", "")).lower() in {"1", "true", "yes", "on"}:
            payload["applied"] = importing.apply(groups, owner=owner, user=request.user)
        return Response(payload)

    def _openings(self, request):
        """Opening positions the user has supplied for holdings the file cannot explain.

        Shares from a demerger or a merger reach a demat account without a trade,
        and a tradebook going back far enough may simply not exist any more. The
        cost of those units is a fact only the holder has; we take it from them
        and refuse to derive it, because a derived cost is a derived capital
        gain in a real tax year.
        """
        raw = request.data.get("openings")
        if not raw:
            return []
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError as exc:
                raise ValidationError({"openings": ["That is not a readable list."]}) from exc
        if not isinstance(raw, list):
            raise ValidationError({"openings": ["Expected a list of opening purchases."]})
        if len(raw) > self.MAX_OPENINGS:
            raise ValidationError(
                {"openings": [f"That is more than {self.MAX_OPENINGS} opening purchases."]}
            )

        serializer = OpeningPositionSerializer(data=raw, many=True)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def _demergers(self, request):
        """Demergers the user has told us about, for holdings the file cannot explain.

        The cost is not invented here either - it is divided. What the new
        shares carry comes out of the holding they were demerged from, so the
        two halves still add up to what was actually paid.
        """
        return self._json_list(
            request, "demergers", ImportDemergerSerializer, self.MAX_OPENINGS
        )

    def _json_list(self, request, field, serializer_class, cap):
        """One JSON list sent alongside the files, validated."""
        raw = request.data.get(field)
        if not raw:
            return []
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError as exc:
                raise ValidationError({field: ["That is not a readable list."]}) from exc
        if not isinstance(raw, list):
            raise ValidationError({field: ["Expected a list."]})
        if len(raw) > cap:
            raise ValidationError({field: [f"That is more than {cap} entries."]})
        serializer = serializer_class(data=raw, many=True)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def _owner(self, request):
        """Whose portfolio the trades land in.

        The caller's own, unless an admin nominates someone - and that name is
        resolved through the same scoped roster as investment create, so a
        family admin cannot import into another family.
        """
        owner_id = int_param(request.data, "owner")
        if not owner_id or not request.user.is_admin:
            return request.user
        owner = visible_users(request.user).filter(pk=owner_id, is_active=True).first()
        if owner is None:
            raise ValidationError({"owner": ["Unknown or inactive user."]})
        return owner

    def _detected(self, detection, sheets, filename=""):
        """What was recognised, in the file's own words.

        The columns are reported back by their real headings: the user is being
        asked to confirm a reading of their file, and "symbol -> Scrip Code" is
        the part worth checking.
        """
        headers = []
        if detection.spec is not None or detection.columns:
            row = sheets[detection.sheet].rows[detection.header_row]
            headers = [str(cell or "").strip() for cell in row]

        spec = detection.spec
        return {
            "file": filename,
            "broker": spec.broker if spec else None,
            "broker_label": spec.broker_label if spec else None,
            "report": spec.report if spec else None,
            "report_label": spec.report_label if spec else None,
            "confidence": round(detection.confidence, 2),
            "needs_choice": not detection.is_confident,
            "reason": detection.reason,
            "sheet": sheets[detection.sheet].name if sheets else "",
            "columns": {
                name: headers[index] if index < len(headers) else ""
                for name, index in sorted(detection.columns.items())
            },
            "unmatched_columns": list(detection.unmatched_headers),
            "choices": brokers.choices(),
        }


class IpoGmpView(APIView):
    """IPOs open for application today with GMP above `ipo.MIN_GMP_PCT`.

    Public market data, not anybody's portfolio, so there is nothing to scope.
    """

    def get(self, request):
        # `?date=` asks "what would have been open that day" - for checking the
        # filter on a day nothing is open, against the table as it reads now.
        today = date_param(request.query_params, "date") or date.today()
        try:
            ipos, rows = ipo.fetch(today)
        except prices.PriceUnavailable as exc:
            error = APIException(str(exc))
            error.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            raise error from exc
        return Response(
            {"as_of": today, "min_gmp_pct": ipo.MIN_GMP_PCT, "source": ipo.GMP_URL,
             "ipos": ipos, "rows": rows, "total": len(rows)}
        )
