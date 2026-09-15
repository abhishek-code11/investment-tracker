"""Erasing holdings on purpose.

Deleting one investment refuses once money has been realised out of it - at
that point deleting is usually a slip and closing was meant. This is the other
intent, stated: the owner (or an admin who can already see the books) clearing
records out deliberately. The tests that matter are the ones about who can
reach whose data, and about the sweep needing to be spelled out.
"""

from django.urls import reverse
from rest_framework import status

from accounts.models import Family, Role, User
from investments.models import Investment, Transaction

from .test_api import PASSWORD, BaseAPITestCase, stock_payload

ERASE = "investment-erase"


class EraseTests(BaseAPITestCase):
    def setUp(self):
        self.infosys = self.create_investment(self.alice)
        self.tcs = self.create_investment(self.alice, stock_payload(name="TCS"))
        self.bob_holding = self.create_investment(self.bob, stock_payload(name="Wipro"))

    def erase(self, user, **body):
        self.login(user)
        return self.client.post(reverse(ERASE), body, format="json")

    def test_deletes_only_the_chosen_holdings(self):
        response = self.erase(self.alice, ids=[self.infosys["id"]])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["investments"], 1)
        self.assertEqual(response.json()["names"], ["Infosys"])
        self.assertEqual(
            sorted(Investment.objects.values_list("name", flat=True)), ["TCS", "Wipro"]
        )

    def test_the_trades_go_with_the_holding(self):
        self.erase(self.alice, ids=[self.infosys["id"]])
        self.assertFalse(Transaction.objects.filter(investment_id=self.infosys["id"]).exists())

    def test_an_id_outside_the_callers_scope_erases_nothing(self):
        response = self.erase(self.alice, ids=[self.bob_holding["id"]])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["investments"], 0)
        self.assertTrue(Investment.objects.filter(pk=self.bob_holding["id"]).exists())

    def test_choosing_nothing_is_a_field_error(self):
        response = self.erase(self.alice)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("ids", response.json()["errors"])
        self.assertEqual(Investment.objects.count(), 3)

    def test_ids_must_be_numbers(self):
        response = self.erase(self.alice, ids=["; drop table"])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Investment.objects.count(), 3)

    def test_everything_needs_the_word_typed_back(self):
        response = self.erase(self.alice, all=True)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("confirm", response.json()["errors"])
        self.assertEqual(Investment.objects.count(), 3)

    def test_everything_erases_the_callers_own_books_and_no_one_elses(self):
        response = self.erase(self.alice, all=True, confirm="DELETE")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["investments"], 2)
        self.assertEqual(
            list(Investment.objects.values_list("name", flat=True)), ["Wipro"]
        )

    def test_a_sold_position_is_erased_although_single_delete_refuses_it(self):
        """The rule that protects a slip is not the rule for a deliberate wipe."""
        self.login(self.alice)
        sale = self.client.post(
            reverse("investment-sell", args=[self.infosys["id"]]),
            {"txn_date": "2025-02-01", "price_per_unit": "1400"},
            format="json",
        )
        self.assertEqual(sale.status_code, status.HTTP_200_OK, sale.json())

        # Deleting that one on its own is still refused...
        refused = self.client.delete(reverse("investment-detail", args=[self.infosys["id"]]))
        self.assertEqual(refused.status_code, status.HTTP_400_BAD_REQUEST)

        # ...and the deliberate sweep still takes it, booked gain and all.
        response = self.erase(self.alice, all=True, confirm="delete")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertFalse(Investment.objects.filter(owner=self.alice).exists())
        self.assertFalse(Transaction.objects.filter(investment__owner=self.alice).exists())


class EraseScopeTests(BaseAPITestCase):
    """Whose books can be erased is the same question as whose can be read."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.family = Family.objects.create(name="Sharma")
        cls.other_family = Family.objects.create(name="Rao")
        cls.family_admin = User.objects.create_user(
            username="fadmin",
            email="fadmin@family.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
            family=cls.family,
        )
        cls.member = User.objects.create_user(
            username="member", email="member@family.test", password=PASSWORD, family=cls.family
        )
        cls.outsider = User.objects.create_user(
            username="outsider",
            email="outsider@family.test",
            password=PASSWORD,
            family=cls.other_family,
        )

    def setUp(self):
        self.members_own = self.create_investment(self.member)
        self.outsiders = self.create_investment(self.outsider, stock_payload(name="Wipro"))

    def erase(self, user, **body):
        self.login(user)
        return self.client.post(reverse(ERASE), body, format="json")

    def test_a_super_admin_can_clear_one_named_portfolio(self):
        response = self.erase(self.admin, owner=self.member.id, all=True, confirm="DELETE")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["investments"], 1)
        self.assertTrue(Investment.objects.filter(pk=self.outsiders["id"]).exists())

    def test_a_family_admin_may_clear_their_own_member(self):
        response = self.erase(self.family_admin, owner=self.member.id, all=True, confirm="DELETE")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertFalse(Investment.objects.filter(pk=self.members_own["id"]).exists())

    def test_a_family_admin_cannot_reach_another_family(self):
        response = self.erase(self.family_admin, owner=self.outsider.id, all=True, confirm="DELETE")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["investments"], 0)
        self.assertTrue(Investment.objects.filter(pk=self.outsiders["id"]).exists())

    def test_a_member_naming_someone_else_clears_only_their_own(self):
        # `owner` narrows the caller's scope; it never widens it.
        response = self.erase(self.member, owner=self.outsider.id, all=True, confirm="DELETE")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(response.json()["investments"], 0)
        self.assertTrue(Investment.objects.filter(pk=self.members_own["id"]).exists())
        self.assertTrue(Investment.objects.filter(pk=self.outsiders["id"]).exists())

    def test_anonymous_callers_are_turned_away(self):
        self.client.force_authenticate(user=None)
        response = self.client.post(reverse(ERASE), {"all": True, "confirm": "DELETE"}, format="json")
        self.assertIn(response.status_code, {401, 403})
        self.assertEqual(Investment.objects.count(), 2)
