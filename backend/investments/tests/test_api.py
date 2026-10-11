from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Role, User
from investments.models import Category, Investment, Status, TransactionKind

PASSWORD = "correct-horse-battery"


def stock_payload(**overrides):
    payload = {
        "category": Category.STOCK,
        "name": "Infosys",
        "detail": {"symbol": "infy", "exchange": "NSE"},
        "purchase": {
            "txn_date": "2024-01-10",
            "quantity": "10",
            "price_per_unit": "1000",
            "charges": "50",
        },
        "current_price": "1200",
    }
    payload.update(overrides)
    return payload


def fd_payload(**overrides):
    payload = {
        "category": Category.FIXED_DEPOSIT,
        "name": "HDFC 5 year FD",
        "detail": {
            "institution": "HDFC Bank",
            "interest_rate": "7.1",
            "start_date": "2024-01-01",
            "maturity_date": "2029-01-01",
            "payout_frequency": "CUMULATIVE",
            "compounding_per_year": 4,
        },
        "purchase": {"txn_date": "2024-01-01", "price_per_unit": "200000"},
    }
    payload.update(overrides)
    return payload


class BaseAPITestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="admin", email="admin@family.test", password=PASSWORD, role=Role.SUPER_ADMIN
        )
        cls.alice = User.objects.create_user(
            username="alice", email="alice@family.test", password=PASSWORD
        )
        cls.bob = User.objects.create_user(
            username="bob", email="bob@family.test", password=PASSWORD
        )

    def login(self, user):
        self.client.force_authenticate(user=user)
        return user

    def create_investment(self, user, payload=None):
        self.login(user)
        response = self.client.post(reverse("investment-list"), payload or stock_payload(), format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        return response.json()


class OwnershipTests(BaseAPITestCase):
    """Horizontal privilege escalation must be impossible, id-guessing included."""

    def setUp(self):
        self.alice_investment = self.create_investment(self.alice)
        self.client.force_authenticate(user=None)

    def test_member_sees_only_their_own_investments(self):
        self.create_investment(self.bob, stock_payload(name="TCS"))
        self.login(self.bob)
        response = self.client.get(reverse("investment-list"))
        names = [row["name"] for row in response.json()["results"]]
        self.assertEqual(names, ["TCS"])

    def test_member_cannot_read_another_users_investment_by_id(self):
        self.login(self.bob)
        url = reverse("investment-detail", args=[self.alice_investment["id"]])
        self.assertEqual(self.client.get(url).status_code, status.HTTP_404_NOT_FOUND)

    def test_member_cannot_modify_another_users_investment(self):
        self.login(self.bob)
        investment_id = self.alice_investment["id"]
        cases = [
            ("patch", reverse("investment-detail", args=[investment_id]), {"name": "hacked"}),
            ("delete", reverse("investment-detail", args=[investment_id]), None),
            ("post", reverse("investment-sell", args=[investment_id]),
             {"txn_date": "2025-01-01", "price_per_unit": "1"}),
            ("post", reverse("investment-buy", args=[investment_id]),
             {"txn_date": "2025-01-01", "quantity": "1", "price_per_unit": "1"}),
            ("post", reverse("investment-valuations", args=[investment_id]),
             {"as_of": "2025-01-01", "price_per_unit": "1"}),
        ]
        for method, url, payload in cases:
            with self.subTest(method=method, url=url):
                call = getattr(self.client, method)
                response = call(url, payload, format="json") if payload else call(url)
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(Investment.objects.get(pk=investment_id).name, "Infosys")

    def test_owner_query_parameter_does_not_grant_access(self):
        """?owner= is a filter for admins, never a grant for members."""
        self.login(self.bob)
        response = self.client.get(reverse("investment-list"), {"owner": self.alice.id})
        self.assertEqual(response.json()["results"], [])

        dashboard = self.client.get(reverse("dashboard"), {"owner": self.alice.id})
        self.assertEqual(dashboard.json()["totals"]["current_value"], "0.00")

    def test_owner_id_in_create_payload_is_ignored_for_members(self):
        self.login(self.bob)
        response = self.client.post(
            reverse("investment-list"), stock_payload(owner_id=self.alice.id), format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Investment.objects.get(pk=response.json()["id"]).owner, self.bob)

    def test_admin_can_read_any_investment(self):
        self.login(self.admin)
        url = reverse("investment-detail", args=[self.alice_investment["id"]])
        self.assertEqual(self.client.get(url).status_code, status.HTTP_200_OK)

    def test_admin_can_filter_the_list_by_owner(self):
        self.create_investment(self.bob, stock_payload(name="TCS"))
        self.login(self.admin)
        response = self.client.get(reverse("investment-list"), {"owner": self.alice.id})
        self.assertEqual([row["name"] for row in response.json()["results"]], ["Infosys"])

    def test_admin_can_create_on_behalf_of_a_member(self):
        self.login(self.admin)
        response = self.client.post(
            reverse("investment-list"), stock_payload(owner_id=self.alice.id), format="json"
        )
        self.assertEqual(Investment.objects.get(pk=response.json()["id"]).owner, self.alice)


class AdminEndpointTests(BaseAPITestCase):
    def test_members_cannot_reach_admin_endpoints(self):
        self.login(self.alice)
        for url in [reverse("user-list"), reverse("report-users")]:
            self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN, url)
        response = self.client.post(
            reverse("user-list"),
            {"username": "mallory", "email": "m@family.test", "password": PASSWORD},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(User.objects.filter(username="mallory").exists())

    def test_admin_creates_a_family_member(self):
        self.login(self.admin)
        response = self.client.post(
            reverse("user-list"),
            {
                "username": "carol",
                "email": "Carol@Family.test",
                "password": PASSWORD,
                "display_name": "Carol",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        carol = User.objects.get(username="carol")
        self.assertEqual(carol.email, "carol@family.test")
        self.assertEqual(carol.role, Role.MEMBER)
        self.assertTrue(carol.check_password(PASSWORD))

    def test_weak_passwords_are_rejected(self):
        self.login(self.admin)
        response = self.client.post(
            reverse("user-list"),
            {"username": "carol", "email": "c@family.test", "password": "12345678"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("password", response.json()["errors"])

    def test_admin_can_disable_an_account(self):
        self.login(self.admin)
        response = self.client.patch(
            reverse("user-detail", args=[self.bob.id]), {"is_active": False}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.bob.refresh_from_db()
        self.assertFalse(self.bob.is_active)

    def test_admin_cannot_lock_themselves_out(self):
        self.login(self.admin)
        response = self.client.patch(
            reverse("user-detail", args=[self.admin.id]), {"is_active": False}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_account_without_holdings_can_be_deleted(self):
        # The holdings-kept case and the scope rules live in test_families.
        self.login(self.admin)
        response = self.client.delete(reverse("user-detail", args=[self.bob.id]))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_user_report_lists_every_member(self):
        self.create_investment(self.alice)
        self.login(self.admin)
        response = self.client.get(reverse("report-users"))
        rows = {row["username"]: row for row in response.json()["users"]}
        self.assertEqual(rows["alice"]["investment_count"], 1)
        self.assertEqual(rows["bob"]["investment_count"], 0)


class InvestmentLifecycleTests(BaseAPITestCase):
    def test_create_stock_computes_invested_and_current_value(self):
        data = self.create_investment(self.alice)
        computed = data["metrics"]
        self.assertEqual(computed["invested"], "10050.00")  # 10 x 1000 + 50 charges
        self.assertEqual(computed["current_value"], "12000.00")
        self.assertEqual(computed["unrealized_gain"], "1950.00")
        self.assertEqual(computed["return_pct"], "19.40")
        self.assertEqual(computed["valuation_source"], "MANUAL")
        self.assertEqual(data["detail"]["symbol"], "INFY")

    def test_value_falls_back_to_cost_when_no_price_mark_exists(self):
        payload = stock_payload()
        payload.pop("current_price")
        data = self.create_investment(self.alice, payload)
        self.assertEqual(data["metrics"]["valuation_source"], "COST")
        self.assertTrue(data["metrics"]["is_estimated"])
        self.assertEqual(data["metrics"]["total_gain"], "0.00")

    def test_future_dated_purchase_is_rejected(self):
        self.login(self.alice)
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        payload = stock_payload()
        payload["purchase"]["txn_date"] = tomorrow
        response = self.client.post(reverse("investment-list"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_negative_quantity_is_rejected(self):
        self.login(self.alice)
        payload = stock_payload()
        payload["purchase"]["quantity"] = "-5"
        response = self.client.post(reverse("investment-list"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fd_maturity_before_start_is_rejected(self):
        self.login(self.alice)
        payload = fd_payload()
        payload["detail"]["maturity_date"] = "2023-01-01"
        response = self.client.post(reverse("investment-list"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_editing_does_not_touch_money(self):
        data = self.create_investment(self.alice)
        url = reverse("investment-detail", args=[data["id"]])
        response = self.client.patch(
            url,
            {"name": "Infosys Ltd", "notes": "long term", "detail": {"sector": "IT"}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["name"], "Infosys Ltd")
        self.assertEqual(response.json()["detail"]["sector"], "IT")
        self.assertEqual(response.json()["metrics"]["invested"], data["metrics"]["invested"])

    def test_status_and_owner_cannot_be_patched(self):
        data = self.create_investment(self.alice)
        url = reverse("investment-detail", args=[data["id"]])
        self.client.patch(url, {"status": "SOLD", "owner": self.bob.id}, format="json")
        investment = Investment.objects.get(pk=data["id"])
        self.assertEqual(investment.status, Status.ACTIVE)
        self.assertEqual(investment.owner, self.alice)

    def test_adding_units_updates_the_average_cost(self):
        data = self.create_investment(self.alice)
        response = self.client.post(
            reverse("investment-buy", args=[data["id"]]),
            {"txn_date": "2024-06-01", "quantity": "10", "price_per_unit": "1500"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["metrics"]["units_held"], "20.000000")
        self.assertEqual(response.json()["metrics"]["invested"], "25050.00")
        self.assertEqual(response.json()["metrics"]["average_cost"], "1252.50")

    def test_full_sale_closes_the_position_and_preserves_history(self):
        data = self.create_investment(self.alice)
        response = self.client.post(
            reverse("investment-sell", args=[data["id"]]),
            {"txn_date": "2025-02-01", "price_per_unit": "1400", "charges": "100"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        computed = response.json()["metrics"]
        self.assertEqual(response.json()["status"], Status.SOLD)
        self.assertEqual(response.json()["closed_on"], "2025-02-01")
        self.assertEqual(computed["units_held"], "0.000000")
        self.assertEqual(computed["current_value"], "0.00")
        self.assertEqual(computed["realized_gain"], "3850.00")  # 13900 - 10050
        self.assertEqual(computed["total_invested"], "10050.00")

        # The opening purchase is still on file, untouched.
        opening = [t for t in response.json()["transactions"] if t["kind"] == TransactionKind.BUY][0]
        self.assertEqual(opening["quantity"], "10.000000")
        self.assertEqual(opening["price_per_unit"], "1000.000000")
        self.assertEqual(opening["amount"], "10050.00")

    def test_partial_sale_keeps_the_position_open(self):
        data = self.create_investment(self.alice)
        response = self.client.post(
            reverse("investment-sell", args=[data["id"]]),
            {"txn_date": "2025-02-01", "quantity": "4", "price_per_unit": "1400"},
            format="json",
        )
        computed = response.json()["metrics"]
        self.assertEqual(response.json()["status"], Status.ACTIVE)
        self.assertEqual(computed["units_held"], "6.000000")
        self.assertEqual(computed["realized_gain"], "1580.00")  # 5600 - (4 x 1005)
        self.assertEqual(computed["invested"], "6030.00")

    def test_sales_lists_partial_sales_of_a_held_position(self):
        held = self.create_investment(self.alice)
        self.create_investment(self.alice)  # never sold: not in the list
        sell = lambda when, qty: self.client.post(
            reverse("investment-sell", args=[held["id"]]),
            {"txn_date": when, "quantity": qty, "price_per_unit": "1400"},
            format="json",
        )
        sell("2025-02-01", "4")
        sell("2025-03-01", "2")

        body = self.client.get(reverse("investment-sales")).json()
        self.assertEqual([row["txn_date"] for row in body["results"]], ["2025-03-01", "2025-02-01"])
        self.assertEqual(body["results"][1]["realized_gain"], "1580.00")  # 5600 - (4 x 1005)
        self.assertEqual(body["results"][1]["holding_status"], Status.ACTIVE)
        self.assertEqual(body["totals"]["count"], 2)
        self.assertEqual(body["totals"]["proceeds"], "8400.00")

        # sale dates filter, not the holding's opening date
        dated = self.client.get(reverse("investment-sales"), {"date_from": "2025-02-15"}).json()
        self.assertEqual(dated["count"], 1)

        # another user's sales stay invisible
        self.login(self.bob)
        self.assertEqual(self.client.get(reverse("investment-sales")).json()["count"], 0)

    def test_cannot_sell_more_than_held(self):
        data = self.create_investment(self.alice)
        response = self.client.post(
            reverse("investment-sell", args=[data["id"]]),
            {"txn_date": "2025-02-01", "quantity": "99", "price_per_unit": "1400"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_sell_before_the_purchase(self):
        data = self.create_investment(self.alice)
        response = self.client.post(
            reverse("investment-sell", args=[data["id"]]),
            {"txn_date": "2023-01-01", "price_per_unit": "1400"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_sold_investment_cannot_be_deleted(self):
        data = self.create_investment(self.alice)
        self.client.post(
            reverse("investment-sell", args=[data["id"]]),
            {"txn_date": "2025-02-01", "price_per_unit": "1400"},
            format="json",
        )
        response = self.client.delete(reverse("investment-detail", args=[data["id"]]))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(Investment.objects.filter(pk=data["id"]).exists())

    def test_untouched_investment_can_be_deleted(self):
        data = self.create_investment(self.alice)
        response = self.client.delete(reverse("investment-detail", args=[data["id"]]))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Investment.objects.filter(pk=data["id"]).exists())

    def test_remarking_the_same_day_replaces_the_valuation(self):
        payload = stock_payload()
        payload.pop("current_price")
        data = self.create_investment(self.alice, payload)
        url = reverse("investment-valuations", args=[data["id"]])
        today = date.today().isoformat()

        self.client.post(url, {"as_of": "2025-03-01", "price_per_unit": "1100"}, format="json")
        self.client.post(url, {"as_of": today, "price_per_unit": "1300"}, format="json")
        response = self.client.post(url, {"as_of": today, "price_per_unit": "1350"}, format="json")

        self.assertEqual(len(response.json()["valuations"]), 2)  # the old mark plus one for today
        self.assertEqual(response.json()["metrics"]["current_value"], "13500.00")
        self.assertEqual(response.json()["metrics"]["valuation_date"], today)

    def test_future_valuation_is_rejected(self):
        data = self.create_investment(self.alice)
        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        response = self.client.post(
            reverse("investment-valuations", args=[data["id"]]),
            {"as_of": tomorrow, "price_per_unit": "1300"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fixed_deposit_reports_an_estimate_not_a_market_value(self):
        data = self.create_investment(self.alice, fd_payload())
        computed = data["metrics"]
        self.assertEqual(computed["valuation_source"], "ESTIMATED")
        self.assertTrue(computed["is_estimated"])
        self.assertEqual(computed["invested"], "200000.00")
        self.assertGreater(Decimal(computed["current_value"]), Decimal("200000"))
        self.assertIsNotNone(computed["fixed_deposit"]["maturity_amount"])

        # A price mark makes no sense for an FD and must be refused.
        response = self.client.post(
            reverse("investment-valuations", args=[data["id"]]),
            {"as_of": "2025-01-01", "price_per_unit": "1"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DashboardAndReportTests(BaseAPITestCase):
    def setUp(self):
        self.create_investment(self.alice)  # stock, invested 10050, value 12000
        self.create_investment(self.alice, fd_payload())
        self.create_investment(self.bob, stock_payload(name="TCS"))

    def test_dashboard_scopes_to_the_caller(self):
        self.login(self.alice)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.json()["totals"]["investment_count"], 2)
        self.assertEqual(response.json()["totals"]["active_count"], 2)
        categories = {row["category"]: row for row in response.json()["categories"]}
        self.assertEqual(categories[Category.STOCK]["count"], 1)
        self.assertEqual(categories[Category.GOLD]["count"], 0)
        self.assertEqual(categories[Category.STOCK]["current_value"], "12000.00")

    def test_admin_dashboard_covers_the_whole_family(self):
        self.login(self.admin)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.json()["totals"]["investment_count"], 3)
        self.assertTrue(response.json()["scope"]["is_family_view"])

    def test_admin_dashboard_can_focus_one_member(self):
        self.login(self.admin)
        response = self.client.get(reverse("dashboard"), {"owner": self.bob.id})
        self.assertEqual(response.json()["totals"]["investment_count"], 1)
        self.assertEqual(response.json()["scope"]["user_name"], "bob")

    def test_dashboard_timeline_range_comes_from_the_query(self):
        self.login(self.alice)
        for months in (1, 6, 12):
            timeline = self.client.get(reverse("dashboard"), {"months": months}).json()["timeline"]
            self.assertEqual(len(timeline), months)
        # Asking for longer than the portfolio has existed is fine: the months
        # before the first holding are dropped rather than plotted as zero.
        long_view = self.client.get(reverse("dashboard"), {"months": 36}).json()["timeline"]
        self.assertGreater(len(long_view), 12)
        self.assertLess(len(long_view), 36)

    def test_dashboard_timeline_range_is_clamped_not_trusted(self):
        self.login(self.alice)
        asked_for_centuries = self.client.get(reverse("dashboard"), {"months": 9999}).json()["timeline"]
        ten_years = self.client.get(reverse("dashboard"), {"months": 120}).json()["timeline"]
        self.assertEqual(asked_for_centuries, ten_years)
        self.assertLessEqual(len(ten_years), 120)
        # Junk falls back to a year rather than erroring.
        junk = self.client.get(reverse("dashboard"), {"months": "all"}).json()["timeline"]
        self.assertEqual(len(junk), 12)

    def test_category_report_ranks_best_and_worst(self):
        self.login(self.alice)
        self.create_investment(self.alice, stock_payload(name="Loser", current_price="500"))
        response = self.client.get(reverse("report-categories"))
        stocks = next(row for row in response.json()["categories"] if row["category"] == Category.STOCK)
        self.assertEqual(stocks["count"], 2)
        self.assertEqual(stocks["best"]["name"], "Infosys")
        self.assertEqual(stocks["worst"]["name"], "Loser")

    def test_history_report_records_sales(self):
        self.login(self.alice)
        investment = Investment.objects.filter(owner=self.alice, category=Category.STOCK).first()
        self.client.post(
            reverse("investment-sell", args=[investment.id]),
            {"txn_date": "2025-02-01", "price_per_unit": "1400"},
            format="json",
        )
        response = self.client.get(reverse("report-history"))
        self.assertEqual(len(response.json()["closed"]), 1)
        self.assertEqual(response.json()["closed"][0]["realized_gain"], "3950.00")
        self.assertTrue(any(event["kind"] == "SELL" for event in response.json()["events"]))

    def test_reports_never_leak_across_users(self):
        self.login(self.bob)
        response = self.client.get(reverse("report-history"))
        names = {event["investment_name"] for event in response.json()["events"]}
        self.assertEqual(names, {"TCS"})


class QueryEfficiencyTests(BaseAPITestCase):
    def test_investment_list_does_not_scale_queries_with_rows(self):
        self.login(self.alice)
        for index in range(3):
            self.create_investment(self.alice, stock_payload(name=f"Stock {index}"))
        # count + page + 2 prefetches, then the totals: every filtered row + 2 prefetches
        with self.assertNumQueries(7) as baseline:
            self.client.get(reverse("investment-list"))
        baseline_count = len(baseline.captured_queries)

        for index in range(3, 12):
            self.create_investment(self.alice, stock_payload(name=f"Stock {index}"))
        with self.assertNumQueries(baseline_count):
            self.client.get(reverse("investment-list"))


class EditImmutabilityTests(BaseAPITestCase):
    """An edit must never move money or shift the dates other records hang off."""

    def test_fd_start_date_cannot_be_changed_after_creation(self):
        data = self.create_investment(self.alice, fd_payload())
        url = reverse("investment-detail", args=[data["id"]])

        response = self.client.patch(
            url, {"detail": {"start_date": "2020-01-01"}}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        investment = Investment.objects.get(pk=data["id"])
        self.assertEqual(str(investment.fixed_deposit_detail.start_date), "2024-01-01")
        self.assertEqual(str(investment.opened_on), "2024-01-01")

    def test_resending_the_same_start_date_is_accepted(self):
        data = self.create_investment(self.alice, fd_payload())
        url = reverse("investment-detail", args=[data["id"]])
        response = self.client.patch(
            url,
            {"name": "HDFC FD renamed", "detail": {"start_date": "2024-01-01", "institution": "HDFC"}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["name"], "HDFC FD renamed")

    def test_other_fd_fields_remain_editable(self):
        data = self.create_investment(self.alice, fd_payload())
        response = self.client.patch(
            reverse("investment-detail", args=[data["id"]]),
            {"detail": {"institution": "HDFC Bank Ltd", "maturity_date": "2030-01-01"}},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["detail"]["institution"], "HDFC Bank Ltd")
        self.assertEqual(response.json()["detail"]["maturity_date"], "2030-01-01")

    def test_transactions_are_not_writable_through_the_api(self):
        data = self.create_investment(self.alice)
        response = self.client.patch(
            reverse("investment-detail", args=[data["id"]]),
            {"transactions": [{"quantity": "999"}]},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["metrics"]["units_held"], "10.000000")


class MaturityReportTests(BaseAPITestCase):
    def deposit(self, user, name, matures, payout="CUMULATIVE"):
        start = date.today() - timedelta(days=400)
        detail = dict(
            fd_payload()["detail"],
            start_date=str(start),
            maturity_date=str(matures),
            payout_frequency=payout,
        )
        purchase = {"txn_date": str(start), "price_per_unit": "100000"}
        return self.create_investment(
            user, fd_payload(name=name, detail=detail, purchase=purchase)
        )

    def setUp(self):
        today = date.today()
        self.deposit(self.alice, "Due now", today)
        self.deposit(self.alice, "Payout FD", today + timedelta(days=70), payout="QUARTERLY")
        self.deposit(self.alice, "Far off", today + timedelta(days=800))
        self.deposit(self.alice, "Lapsed", today - timedelta(days=5))
        self.deposit(self.bob, "Bob's FD", today)
        self.create_investment(self.alice)  # a stock never appears

    def test_window_overdue_and_payout_amounts(self):
        self.login(self.alice)
        body = self.client.get(reverse("report-maturities"), {"months": 4}).json()

        names = [d["name"] for m in body["by_month"] for d in m["deposits"]]
        self.assertEqual(names, ["Due now", "Payout FD"])  # not far off, not bob's
        self.assertEqual([d["name"] for d in body["overdue"]], ["Lapsed"])

        rows = {d["name"]: d for m in body["by_month"] for d in m["deposits"]}
        # Cumulative pays out the grown amount; a payout FD returns its principal.
        self.assertGreater(Decimal(rows["Due now"]["amount_due"]), Decimal("100000"))
        self.assertEqual(rows["Payout FD"]["amount_due"], "100000.00")
        self.assertEqual(
            Decimal(body["amount_due"]),
            Decimal(rows["Due now"]["amount_due"]) + Decimal("100000"),
        )

        everything = self.client.get(reverse("report-maturities")).json()
        self.assertEqual(everything["count"], 3)

    def test_months_is_validated(self):
        self.login(self.alice)
        self.assertEqual(
            self.client.get(reverse("report-maturities"), {"months": 0}).status_code,
            status.HTTP_400_BAD_REQUEST,
        )


class InvestmentListTotalsTests(BaseAPITestCase):
    def setUp(self):
        for index in range(3):
            self.create_investment(self.alice, stock_payload(name=f"Stock {index}"))  # 10050 in, 12000 now
        self.create_investment(self.alice, fd_payload())
        self.create_investment(self.bob, stock_payload(name="TCS"))

    def test_totals_cover_every_filtered_row_not_just_the_page(self):
        self.login(self.alice)
        body = self.client.get(
            reverse("investment-list"), {"category": Category.STOCK, "page_size": 2}
        ).json()
        self.assertEqual(len(body["results"]), 2)
        self.assertEqual(body["count"], 3)
        self.assertEqual(body["totals"]["total_invested"], "30150.00")
        self.assertEqual(body["totals"]["current_value"], "36000.00")
        self.assertEqual(body["totals"]["total_gain"], "5850.00")
        # What the Invested and value columns add up to across every page.
        self.assertEqual(body["totals"]["invested_shown"], "30150.00")
        self.assertEqual(body["totals"]["value_shown"], "36000.00")
        # And for just the two rows on this page.
        self.assertEqual(body["page_totals"]["count"], 2)
        self.assertEqual(body["page_totals"]["invested_shown"], "20100.00")
        self.assertEqual(body["page_totals"]["value_shown"], "24000.00")
        self.assertEqual(body["page_totals"]["total_gain"], "3900.00")

    def test_shown_totals_match_the_columns_after_a_partial_sale(self):
        self.login(self.alice)
        stock = self.client.get(reverse("investment-list"), {"category": Category.STOCK}).json()["results"][0]
        sold = self.client.post(
            reverse("investment-sell", args=[stock["id"]]),
            {"txn_date": "2024-06-01", "quantity": "4", "price_per_unit": "1100"},
            format="json",
        )
        self.assertEqual(sold.status_code, status.HTTP_200_OK, sold.json())
        body =self.client.get(reverse("investment-list"), {"category": Category.STOCK, "status": "OPEN"}).json()
        rows = body["results"]
        self.assertEqual(
            Decimal(body["totals"]["invested_shown"]),
            sum(Decimal(row["metrics"]["invested"]) for row in rows),
        )
        self.assertEqual(
            Decimal(body["totals"]["value_shown"]),
            sum(Decimal(row["metrics"]["current_value"]) for row in rows),
        )
        totals = body["totals"]
        # the gain tile is value - invested as shown; the part-sale profit is apart
        self.assertEqual(
            Decimal(totals["gain_shown"]),
            Decimal(totals["value_shown"]) - Decimal(totals["invested_shown"]),
        )
        self.assertEqual(
            totals["booked_on_held"],
            self.client.get(reverse("investment-sales")).json()["totals"]["realized_gain"],
        )
        self.assertNotEqual(totals["booked_on_held"], "0.00")

    def test_page_size_is_capped(self):
        self.login(self.alice)
        body = self.client.get(reverse("investment-list"), {"page_size": 100000}).json()
        self.assertEqual(len(body["results"]), 4)  # alice's four, never bob's
