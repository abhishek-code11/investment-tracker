"""Regressions for bugs that got past the rest of the suite.

Each test here failed before its fix. Grouped by what actually went wrong
rather than by module, because that is how they will be read next time.
"""

from datetime import date
from decimal import Decimal

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Family, Role, User
from investments import metrics
from investments.models import (
    Category,
    GoldDetail,
    Investment,
    StockDetail,
    Transaction,
    TransactionKind,
    Valuation,
    ValuationSource,
)

from .test_api import PASSWORD


class MalformedQueryParamTests(APITestCase):
    """A typo in a query string was reaching the database as a filter value.

    `?owner=abc` became `filter(owner_id="abc")`, which Django raises
    `ValueError` for - a 500 that told the caller nothing and logged a
    traceback on every occurrence.
    """

    @classmethod
    def setUpTestData(cls):
        cls.family = Family.objects.create(name="Patel")
        cls.root = User.objects.create_user(
            username="root", email="root@r.test", password=PASSWORD, role=Role.SUPER_ADMIN
        )
        cls.alice = User.objects.create_user(
            username="alice", email="alice@r.test", password=PASSWORD, family=cls.family
        )

    def test_non_numeric_owner_is_a_bad_request(self):
        self.client.force_authenticate(self.root)
        response = self.client.get(reverse("investment-list"), {"owner": "abc"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("owner", response.json()["errors"])

    def test_non_numeric_family_is_a_bad_request(self):
        self.client.force_authenticate(self.root)
        for name in ["dashboard", "report-churn", "report-performance", "report-users"]:
            with self.subTest(route=name):
                response = self.client.get(reverse(name), {"family": "abc"})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_non_numeric_family_on_the_user_roster_is_a_bad_request(self):
        self.client.force_authenticate(self.root)
        response = self.client.get(reverse("user-list"), {"family": "../etc"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unparseable_date_filter_is_a_bad_request(self):
        self.client.force_authenticate(self.alice)
        for param in ["date_from", "date_to"]:
            with self.subTest(param=param):
                response = self.client.get(reverse("investment-list"), {param: "notadate"})
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_real_id_still_filters(self):
        self.client.force_authenticate(self.root)
        response = self.client.get(reverse("investment-list"), {"owner": str(self.alice.id)})
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class LedgerDateOrderTests(APITestCase):
    """A sale could draw on a purchase that had not happened yet.

    `build_lots` consumed lots oldest-first without checking they pre-dated the
    sale, so `ledger_problem` waved through an edit that moved a purchase past
    the sale depending on it. The sale then kept a gain the ledger no longer
    supported, and the position ended up with `closed_on` before `opened_on` -
    a check-constraint violation surfacing as a 409.
    """

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(
            username="alice", email="alice@l.test", password=PASSWORD
        )

    def setUp(self):
        self.client.force_authenticate(self.alice)
        self.investment = Investment.objects.create(
            owner=self.alice, category=Category.STOCK, name="Infosys",
            opened_on=date(2024, 1, 1),
        )
        StockDetail.objects.create(investment=self.investment, symbol="INFY")
        self.buy = Transaction.objects.create(
            investment=self.investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=Decimal("10"), price_per_unit=Decimal("100"), amount=Decimal("1000"),
        )
        self.sale = Transaction.objects.create(
            investment=self.investment, kind=TransactionKind.SELL, txn_date=date(2024, 6, 1),
            quantity=Decimal("10"), price_per_unit=Decimal("150"), amount=Decimal("1500"),
            cost_basis=Decimal("1000"), realized_gain=Decimal("500"),
        )
        self.investment.status = "SOLD"
        self.investment.closed_on = date(2024, 6, 1)
        self.investment.save()

    def _txn_url(self, txn):
        return reverse(
            "investment-transaction", kwargs={"pk": self.investment.pk, "txn_id": txn.pk}
        )

    def test_a_sale_cannot_consume_a_later_purchase(self):
        state = metrics.build_lots(
            [
                Transaction(kind="SELL", txn_date=date(2024, 1, 1), quantity=Decimal("5"),
                            price_per_unit=Decimal("10"), amount=Decimal("50"), charges=Decimal("0")),
                Transaction(kind="BUY", txn_date=date(2024, 6, 1), quantity=Decimal("5"),
                            price_per_unit=Decimal("10"), amount=Decimal("50"), charges=Decimal("0")),
            ]
        )
        self.assertEqual(state["oversold"], Decimal("5"))

    def test_moving_a_purchase_past_its_sale_is_refused(self):
        response = self.client.patch(
            self._txn_url(self.buy), {"txn_date": "2024-12-01"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("never bought", response.json()["detail"])

        # Nothing moved: the refusal happens before anything is written.
        self.buy.refresh_from_db()
        self.sale.refresh_from_db()
        self.investment.refresh_from_db()
        self.assertEqual(self.buy.txn_date, date(2024, 1, 1))
        self.assertEqual(self.sale.realized_gain, Decimal("500"))
        self.assertGreaterEqual(self.investment.closed_on, self.investment.opened_on)

    def test_the_message_says_ten_not_1e_plus_1(self):
        response = self.client.patch(
            self._txn_url(self.buy), {"txn_date": "2024-12-01"}, format="json"
        )
        self.assertIn("10 units", response.json()["detail"])

    def test_a_legitimate_correction_still_goes_through(self):
        response = self.client.patch(
            self._txn_url(self.buy), {"price_per_unit": "90"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.sale.refresh_from_db()
        # Cost basis fell, so the booked gain has to rise with it.
        self.assertEqual(self.sale.cost_basis, Decimal("900.00"))
        self.assertEqual(self.sale.realized_gain, Decimal("600.00"))


class ClosedPositionTests(APITestCase):
    """A position closed without a sale kept reporting a current value.

    `close/` (lapsed, transferred, written off) leaves the units in the ledger,
    and `summarise` only zeroed a position when the ledger was empty - so a
    closed holding went on contributing its cost to the portfolio total, and
    could still be sold out of.
    """

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(
            username="alice", email="alice@c.test", password=PASSWORD
        )

    def setUp(self):
        self.client.force_authenticate(self.alice)
        self.investment = Investment.objects.create(
            owner=self.alice, category=Category.GOLD, name="Bangles",
            opened_on=date(2024, 1, 1),
        )
        GoldDetail.objects.create(
            investment=self.investment, form="PHYSICAL", unit="GRAM", purity="22K"
        )
        Transaction.objects.create(
            investment=self.investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=Decimal("10"), price_per_unit=Decimal("6000"), amount=Decimal("60000"),
        )
        Valuation.objects.create(
            investment=self.investment, as_of=date(2024, 2, 1),
            price_per_unit=Decimal("7000"), source=ValuationSource.REFERENCE,
        )

    def _close(self):
        return self.client.post(
            reverse("investment-close", kwargs={"pk": self.investment.pk}),
            {"closed_on": "2024-05-01", "status": "CLOSED"},
            format="json",
        )

    def test_closing_removes_it_from_the_portfolio_value(self):
        before = self.client.get(reverse("dashboard")).json()["totals"]["current_value"]
        self.assertEqual(Decimal(before), Decimal("70000.00"))

        self.assertEqual(self._close().status_code, status.HTTP_200_OK)

        after = self.client.get(reverse("dashboard")).json()["totals"]
        self.assertEqual(Decimal(after["current_value"]), Decimal("0.00"))
        # No phantom loss either: the cost goes out with the value.
        self.assertEqual(Decimal(after["unrealized_gain"]), Decimal("0.00"))

    def test_an_earlier_snapshot_still_values_it(self):
        self._close()
        # The value-over-time chart must not rewrite the months it was open.
        self.investment.refresh_from_db()
        summary = metrics.summarise(self.investment, as_of=date(2024, 3, 1))
        self.assertEqual(summary["current_value"], Decimal("70000.00"))

    def test_a_closed_position_cannot_be_sold_out_of(self):
        self._close()
        response = self.client.post(
            reverse("investment-sell", kwargs={"pk": self.investment.pk}),
            {"txn_date": "2024-06-01", "quantity": "10", "price_per_unit": "7500"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.investment.refresh_from_db()
        self.assertEqual(self.investment.status, "CLOSED")
