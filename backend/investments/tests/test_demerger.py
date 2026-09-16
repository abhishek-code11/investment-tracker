"""Demergers: dividing cost that was already paid.

The test that matters is the one asserting a sale booked *before* the demerger
does not move. Reducing the parent's purchases instead - the obvious manual
fix - rewrites a gain in a quarter that is already filed.
"""

from datetime import date
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from investments import ledger, metrics
from investments.models import Category, Investment, StockDetail, Transaction

from .test_api import BaseAPITestCase


class DemergerLedgerTests(BaseAPITestCase):
    """The real Jasch shape, from the user's own tradebooks."""

    def setUp(self):
        super().setUp()
        self.parent = Investment.objects.create(
            owner=self.alice,
            category=Category.STOCK,
            name="JASCH INDUSR",
            opened_on="2023-09-08",
        )
        StockDetail.objects.create(investment=self.parent, symbol="JASCH", exchange="BSE")
        for units, price in (("20", "240"), ("20", "238.5"), ("19", "238")):
            ledger.record_buy(
                self.parent, txn_date=date(2023, 9, 8), quantity=Decimal(units),
                price_per_unit=Decimal(price),
            )
        # 15 units sold six months before the demerger - already booked.
        ledger.record_sell(self.parent, txn_date=date(2023, 9, 22), quantity=Decimal("10"),
                           price_per_unit=Decimal("316"))
        ledger.record_sell(self.parent, txn_date=date(2023, 9, 22), quantity=Decimal("5"),
                           price_per_unit=Decimal("317.4"))

        self.child = Investment.objects.create(
            owner=self.alice,
            category=Category.STOCK,
            name="JASCH GAUGING TECHNOLOGIES",
            opened_on="2024-02-15",
        )
        StockDetail.objects.create(investment=self.child, symbol="JASCHGT", exchange="BSE")

    def demerge(self, percent="20", units="44", on=date(2024, 2, 15)):
        return ledger.record_demerger(
            self.parent, txn_date=on, child=self.child,
            units=Decimal(units), cost_percent=Decimal(percent),
        )

    def gains(self, investment):
        return [t.realized_gain for t in investment.transactions.filter(kind="SELL").order_by("id")]

    def test_a_gain_booked_before_the_demerger_does_not_move(self):
        before = self.gains(self.parent)
        self.assertEqual(before, [Decimal("760.00"), Decimal("387.00")])
        self.demerge()
        self.assertEqual(self.gains(self.parent), before)

    def test_the_parent_keeps_the_rest_of_its_cost(self):
        held = metrics.walk_ledger(ledger.ledger_of(self.parent))
        self.assertEqual(held["cost_basis_held"], Decimal("10492.00"))  # 44 units
        self.demerge()
        after = metrics.walk_ledger(ledger.ledger_of(self.parent))
        self.assertEqual(after["cost_basis_held"], Decimal("8393.60"))  # 80% of it
        self.assertEqual(after["units_held"], Decimal("44"))  # units untouched

    def test_cost_is_divided_not_created(self):
        self.demerge()
        parent = metrics.walk_ledger(ledger.ledger_of(self.parent))["cost_basis_held"]
        child = metrics.walk_ledger(ledger.ledger_of(self.child))["cost_basis_held"]
        self.assertEqual(metrics.money(parent + child), Decimal("10492.00"))

    def test_the_child_inherits_the_purchase_dates_not_the_demerger_date(self):
        self.demerge()
        lots = metrics.build_lots(ledger.ledger_of(self.child))["lots"]
        self.assertEqual({lot["txn"].txn_date.isoformat() for lot in lots}, {"2023-09-08"})
        # One parcel per parent lot still holding units.
        self.assertEqual(len(lots), 3)
        self.child.refresh_from_db()
        self.assertEqual(self.child.opened_on.isoformat(), "2023-09-08")

    def test_a_sale_after_the_demerger_is_priced_on_the_reduced_cost(self):
        self.demerge()
        ledger.record_sell(self.parent, txn_date=date(2024, 2, 27), quantity=Decimal("26"),
                           price_per_unit=Decimal("231.25"))
        sale = self.parent.transactions.filter(kind="SELL").order_by("id").last()
        self.assertEqual(sale.cost_basis, Decimal("4966.40"))
        self.assertEqual(sale.realized_gain, Decimal("1046.10"))

    def test_a_sale_already_booked_after_the_demerger_date_is_rebooked(self):
        # Sold first, demerger recorded afterwards - the cost has to come back down.
        ledger.record_sell(self.parent, txn_date=date(2024, 2, 27), quantity=Decimal("26"),
                           price_per_unit=Decimal("231.25"))
        sale = self.parent.transactions.filter(kind="SELL").order_by("id").last()
        self.assertEqual(sale.cost_basis, Decimal("6208.00"))
        self.demerge()
        sale.refresh_from_db()
        self.assertEqual(sale.cost_basis, Decimal("4966.40"))

    def test_selling_the_child_books_the_apportioned_cost(self):
        self.demerge()
        ledger.record_sell(self.child, txn_date=date(2024, 2, 19), quantity=Decimal("17"),
                           price_per_unit=Decimal("507.85"))
        sale = self.child.transactions.get(kind="SELL")
        self.assertGreater(sale.cost_basis, Decimal("0"))
        # 17 of 44 units carrying 2,098.40 between them.
        # FIFO across the inherited parcels: 5 at 48.00, then 12 at 47.70.
        self.assertEqual(sale.cost_basis, Decimal("812.40"))

    def test_it_refuses_what_it_cannot_divide(self):
        with self.assertRaises(ValueError):
            self.demerge(percent="0")
        with self.assertRaises(ValueError):
            self.demerge(percent="100")
        with self.assertRaises(ValueError):
            self.demerge(units="0")
        with self.assertRaises(ValueError):
            # Nothing was held in 2020.
            self.demerge(on=date(2020, 1, 1))

    def test_a_demerge_row_moves_no_money(self):
        row = self.demerge()
        self.assertEqual(row.amount, Decimal("0"))
        self.assertEqual(row.ratio, Decimal("0.800000"))
        state = metrics.walk_ledger(ledger.ledger_of(self.parent))
        self.assertEqual(state["total_proceeds"], Decimal("4747.00"))  # the 2023 sales only


class DemergerApiTests(BaseAPITestCase):
    """The endpoint, and the boundary it sits behind."""

    def setUp(self):
        super().setUp()
        self.parent = Investment.objects.create(
            owner=self.alice, category=Category.STOCK, name="VEDANTA LTD",
            opened_on=date(2026, 2, 5),
        )
        StockDetail.objects.create(investment=self.parent, symbol="VEDL", exchange="NSE")
        ledger.record_buy(self.parent, txn_date=date(2026, 2, 5), quantity=Decimal("10"),
                          price_per_unit=Decimal("652.60"))

    def demerge(self, user=None, **payload):
        self.login(user or self.alice)
        body = {"txn_date": "2026-06-01", "cost_percent": "18", "units": "10",
                "name": "Vedanta Aluminium", "symbol": "VEDALUM", **payload}
        return self.client.post(
            reverse("investment-demerge", args=[self.parent.id]), body, format="json"
        )

    def test_it_creates_the_new_holding_and_divides_the_cost(self):
        response = self.demerge()
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())

        child = Investment.objects.get(name="Vedanta Aluminium")
        self.assertEqual(child.owner, self.alice)
        self.assertEqual(child.stock_detail.symbol, "VEDALUM")

        parent_cost = metrics.walk_ledger(ledger.ledger_of(self.parent))["cost_basis_held"]
        child_cost = metrics.walk_ledger(ledger.ledger_of(child))["cost_basis_held"]
        self.assertEqual(metrics.money(parent_cost + child_cost), Decimal("6526.00"))
        self.assertEqual(child_cost, Decimal("1174.68"))  # 18%
        # Bought with the parent, not on the demerger date.
        self.assertEqual(child.opened_on.isoformat(), "2026-02-05")

    def test_a_demerger_can_run_again_for_each_company_split_off(self):
        # Vedanta splits into several; each is this action with its own share.
        self.assertEqual(self.demerge(cost_percent="18", name="Vedanta Aluminium",
                                      symbol="VEDALUM").status_code, status.HTTP_200_OK)
        self.assertEqual(self.demerge(cost_percent="12", name="Vedanta Power",
                                      symbol="VEDPOWER").status_code, status.HTTP_200_OK)
        total = sum(
            metrics.walk_ledger(ledger.ledger_of(item))["cost_basis_held"]
            for item in Investment.objects.all()
        )
        self.assertEqual(metrics.money(total), Decimal("6526.00"))

    def test_it_refuses_a_share_of_cost_that_is_not_a_share(self):
        for percent in ("0", "100", "-5"):
            self.assertEqual(
                self.demerge(cost_percent=percent).status_code,
                status.HTTP_400_BAD_REQUEST,
                percent,
            )

    def test_it_will_not_demerge_into_another_family(self):
        outsider = Investment.objects.create(
            owner=self.bob, category=Category.STOCK, name="Someone else's",
            opened_on=date(2026, 1, 1),
        )
        StockDetail.objects.create(investment=outsider, symbol="OTHER")
        response = self.demerge(child_investment=outsider.id)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(outsider.transactions.count(), 0)

    def test_somebody_elses_holding_cannot_be_demerged_at_all(self):
        self.login(self.bob)
        response = self.client.post(
            reverse("investment-demerge", args=[self.parent.id]),
            {"txn_date": "2026-06-01", "cost_percent": "18", "units": "10", "name": "X"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
