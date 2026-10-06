"""The multi-family authorisation boundary.

Two households with holdings on both sides, then every interesting route probed
across the line between them. A family admin must be able to do everything
inside their own family and nothing at all outside it, and a super admin must be
able to see across families without that ever becoming a way in for anyone else.
"""

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Family, Role, User
from investments.models import Investment

from .test_api import PASSWORD, stock_payload


class FamilyBoundaryTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sharmas = Family.objects.create(name="Sharma")
        cls.iyers = Family.objects.create(name="Iyer")

        cls.root = User.objects.create_user(
            username="root",
            email="root@example.test",
            password=PASSWORD,
            role=Role.SUPER_ADMIN,
        )
        cls.sharma_admin = User.objects.create_user(
            username="sharma_admin",
            email="sharma.admin@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
            family=cls.sharmas,
        )
        cls.alice = User.objects.create_user(
            username="alice", email="alice@example.test", password=PASSWORD, family=cls.sharmas
        )
        cls.iyer_admin = User.objects.create_user(
            username="iyer_admin",
            email="iyer.admin@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
            family=cls.iyers,
        )
        cls.meera = User.objects.create_user(
            username="meera", email="meera@example.test", password=PASSWORD, family=cls.iyers
        )

        cls.alice_holding = Investment.objects.create(
            owner=cls.alice, category="STOCK", name="Alice Infosys", opened_on="2024-01-01"
        )
        cls.meera_holding = Investment.objects.create(
            owner=cls.meera, category="STOCK", name="Meera ITC", opened_on="2024-01-01"
        )

    def as_user(self, user):
        self.client.force_authenticate(user=user)

    def names(self, response):
        return {row["name"] for row in response.json()["results"]}

    # --- reading ----------------------------------------------------------

    def test_family_admin_sees_every_holding_in_their_own_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.get(reverse("investment-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.names(response), {"Alice Infosys"})

    def test_family_admin_never_sees_another_family(self):
        self.as_user(self.iyer_admin)
        self.assertEqual(self.names(self.client.get(reverse("investment-list"))), {"Meera ITC"})

    def test_super_admin_sees_every_family(self):
        self.as_user(self.root)
        self.assertEqual(
            self.names(self.client.get(reverse("investment-list"))),
            {"Alice Infosys", "Meera ITC"},
        )

    def test_super_admin_can_narrow_to_one_family(self):
        self.as_user(self.root)
        response = self.client.get(reverse("investment-list"), {"family": self.iyers.id})
        self.assertEqual(self.names(response), {"Meera ITC"})

    def test_member_still_sees_only_their_own_holdings(self):
        self.as_user(self.alice)
        self.assertEqual(self.names(self.client.get(reverse("investment-list"))), {"Alice Infosys"})

    # --- the family parameter is never a way out of your own family -------

    def test_family_admin_asking_for_another_family_is_ignored(self):
        """The parameter is dropped, not honoured - they stay in their own family."""
        self.as_user(self.sharma_admin)
        response = self.client.get(reverse("investment-list"), {"family": self.iyers.id})
        self.assertEqual(self.names(response), {"Alice Infosys"})

    def test_member_asking_for_a_family_is_ignored(self):
        self.as_user(self.alice)
        response = self.client.get(reverse("investment-list"), {"family": self.iyers.id})
        self.assertEqual(self.names(response), {"Alice Infosys"})

    def test_family_admin_cannot_use_owner_to_reach_across(self):
        self.as_user(self.sharma_admin)
        response = self.client.get(reverse("investment-list"), {"owner": self.meera.id})
        self.assertEqual(self.names(response), set())

    # --- detail and write routes -----------------------------------------

    def test_every_detail_route_404s_across_families(self):
        """404 rather than 403, so no holding's existence leaks across the line."""
        self.as_user(self.sharma_admin)
        target = self.meera_holding.id
        cases = [
            ("get", reverse("investment-detail", args=[target]), None),
            ("patch", reverse("investment-detail", args=[target]), {"name": "Renamed"}),
            ("post", reverse("investment-buy", args=[target]), {}),
            ("post", reverse("investment-sell", args=[target]), {}),
            ("post", reverse("investment-close", args=[target]), {}),
            ("get", reverse("investment-valuations", args=[target]), None),
            ("post", reverse("investment-refresh-price", args=[target]), {}),
        ]
        for method, url, body in cases:
            with self.subTest(url=url, method=method):
                call = getattr(self.client, method)
                response = call(url, body, format="json") if body is not None else call(url)
                self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, url)

    def test_family_admin_cannot_create_a_holding_for_another_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.post(
            reverse("investment-list"),
            stock_payload(owner_id=self.meera.id),
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("owner_id", response.json()["errors"])
        self.assertFalse(Investment.objects.filter(owner=self.meera, name="Infosys").exists())

    def test_family_admin_can_create_a_holding_for_their_own_member(self):
        self.as_user(self.sharma_admin)
        response = self.client.post(
            reverse("investment-list"), stock_payload(owner_id=self.alice.id), format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertTrue(Investment.objects.filter(owner=self.alice, name="Infosys").exists())

    def test_super_admin_can_create_across_families(self):
        self.as_user(self.root)
        response = self.client.post(
            reverse("investment-list"), stock_payload(owner_id=self.meera.id), format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())

    # --- reports ----------------------------------------------------------

    def test_user_report_lists_only_the_callers_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.get(reverse("report-users"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        usernames = {row["username"] for row in response.json()["users"]}
        self.assertEqual(usernames, {"sharma_admin", "alice"})

    def test_user_report_covers_everyone_for_a_super_admin(self):
        self.as_user(self.root)
        usernames = {row["username"] for row in self.client.get(reverse("report-users")).json()["users"]}
        self.assertEqual(
            usernames, {"root", "sharma_admin", "alice", "iyer_admin", "meera"}
        )

    def test_member_cannot_reach_the_user_report(self):
        self.as_user(self.alice)
        self.assertEqual(
            self.client.get(reverse("report-users")).status_code, status.HTTP_403_FORBIDDEN
        )

    def test_dashboard_reports_the_family_being_viewed(self):
        self.as_user(self.sharma_admin)
        scope = self.client.get(reverse("dashboard")).json()["scope"]
        self.assertEqual(scope["family_name"], "Sharma")
        self.assertTrue(scope["is_family_view"])

    def test_churn_and_performance_stay_inside_the_family(self):
        for name in ("report-churn", "report-performance", "report-categories"):
            with self.subTest(report=name):
                self.as_user(self.iyer_admin)
                self.assertEqual(
                    self.client.get(reverse(name)).status_code, status.HTTP_200_OK
                )


class UserManagementScopeTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sharmas = Family.objects.create(name="Sharma")
        cls.iyers = Family.objects.create(name="Iyer")
        cls.root = User.objects.create_user(
            username="root", email="root@example.test", password=PASSWORD, role=Role.SUPER_ADMIN
        )
        cls.sharma_admin = User.objects.create_user(
            username="sharma_admin",
            email="sharma.admin@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
            family=cls.sharmas,
        )
        cls.alice = User.objects.create_user(
            username="alice", email="alice@example.test", password=PASSWORD, family=cls.sharmas
        )
        cls.iyer_admin = User.objects.create_user(
            username="iyer_admin",
            email="iyer.admin@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
            family=cls.iyers,
        )
        cls.meera = User.objects.create_user(
            username="meera", email="meera@example.test", password=PASSWORD, family=cls.iyers
        )

    def as_user(self, user):
        self.client.force_authenticate(user=user)

    def test_family_admin_lists_only_their_own_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.get(reverse("user-list"))
        usernames = {row["username"] for row in response.json()["results"]}
        self.assertEqual(usernames, {"sharma_admin", "alice"})

    def test_family_admin_cannot_read_a_user_in_another_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.get(reverse("user-detail", args=[self.meera.id]))
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_family_admin_cannot_edit_a_user_in_another_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.patch(
            reverse("user-detail", args=[self.meera.id]), {"display_name": "Taken"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_family_admin_cannot_reset_a_password_in_another_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.post(
            reverse("user-reset-password", args=[self.meera.id]),
            {"new_password": "brand-new-password-1"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_new_account_defaults_to_the_creating_admins_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.post(
            reverse("user-list"),
            {
                "username": "newbie",
                "email": "newbie@example.test",
                "password": "a-long-enough-password",
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertEqual(User.objects.get(username="newbie").family, self.sharmas)

    def test_family_admin_cannot_plant_a_user_in_another_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.post(
            reverse("user-list"),
            {
                "username": "planted",
                "email": "planted@example.test",
                "password": "a-long-enough-password",
                "family": self.iyers.id,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username="planted").exists())

    def test_family_admin_cannot_mint_a_super_admin(self):
        self.as_user(self.sharma_admin)
        response = self.client.post(
            reverse("user-list"),
            {
                "username": "escalated",
                "email": "escalated@example.test",
                "password": "a-long-enough-password",
                "role": Role.SUPER_ADMIN,
            },
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("role", response.json()["errors"])

    def test_family_admin_cannot_promote_themselves(self):
        self.as_user(self.sharma_admin)
        response = self.client.patch(
            reverse("user-detail", args=[self.sharma_admin.id]),
            {"role": Role.SUPER_ADMIN},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.sharma_admin.refresh_from_db()
        self.assertEqual(self.sharma_admin.role, Role.FAMILY_ADMIN)

    def test_family_admin_cannot_move_their_own_account_out(self):
        self.as_user(self.sharma_admin)
        response = self.client.patch(
            reverse("user-detail", args=[self.sharma_admin.id]),
            {"family": self.iyers.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_cannot_drop_their_own_admin_role(self):
        self.as_user(self.sharma_admin)
        response = self.client.patch(
            reverse("user-detail", args=[self.sharma_admin.id]),
            {"role": Role.MEMBER},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_super_admin_can_move_a_member_between_families(self):
        self.as_user(self.root)
        response = self.client.patch(
            reverse("user-detail", args=[self.meera.id]),
            {"family": self.sharmas.id},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.meera.refresh_from_db()
        self.assertEqual(self.meera.family, self.sharmas)

    def test_super_admin_promoting_a_family_admin_needs_a_family(self):
        self.as_user(self.root)
        orphan = User.objects.create_user(
            username="orphan", email="orphan@example.test", password=PASSWORD
        )
        response = self.client.patch(
            reverse("user-detail", args=[orphan.id]), {"role": Role.FAMILY_ADMIN}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("family", response.json()["errors"])

    def test_member_cannot_reach_user_management(self):
        self.as_user(self.meera)
        self.assertEqual(self.client.get(reverse("user-list")).status_code, status.HTTP_403_FORBIDDEN)

    # --- searching --------------------------------------------------------

    def search(self, term):
        response = self.client.get(reverse("user-list"), {"search": term})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return {row["username"] for row in response.json()["results"]}

    def test_search_matches_username_and_email(self):
        self.as_user(self.root)
        self.assertEqual(self.search("sharma_admin"), {"sharma_admin"})
        self.assertEqual(self.search("meera@example.test"), {"meera"})

    def test_search_matches_a_display_name_fragment(self):
        self.sharma_admin.display_name = "Priya Sharma"
        self.sharma_admin.save(update_fields=["display_name"])
        self.as_user(self.root)
        self.assertEqual(self.search("priya"), {"sharma_admin"})

    def test_search_is_case_insensitive(self):
        self.as_user(self.root)
        self.assertEqual(self.search("MEERA"), {"meera"})

    def test_search_matches_a_family_name(self):
        self.as_user(self.root)
        self.assertEqual(self.search("Iyer"), {"iyer_admin", "meera"})

    def test_search_cannot_reach_across_families(self):
        """The narrowing runs *after* the scope, so it can never widen it."""
        self.as_user(self.sharma_admin)
        self.assertEqual(self.search("meera"), set())
        self.assertEqual(self.search("meera@example.test"), set())
        self.assertEqual(self.search("Iyer"), set())

    def test_search_still_finds_your_own_family(self):
        self.as_user(self.sharma_admin)
        self.assertEqual(self.search("alice"), {"alice"})

    def test_blank_search_returns_the_whole_scope(self):
        self.as_user(self.sharma_admin)
        self.assertEqual(self.search("   "), {"sharma_admin", "alice"})

    def test_search_combines_with_the_family_filter(self):
        self.as_user(self.root)
        response = self.client.get(
            reverse("user-list"), {"search": "admin", "family": self.iyers.id}
        )
        usernames = {row["username"] for row in response.json()["results"]}
        self.assertEqual(usernames, {"iyer_admin"})

    def test_search_that_matches_nothing_is_empty_not_an_error(self):
        self.as_user(self.root)
        self.assertEqual(self.search("nobody-by-that-name"), set())

    # --- deleting ---------------------------------------------------------

    def delete(self, user):
        return self.client.delete(reverse("user-detail", args=[user.id]))

    def test_family_admin_deletes_an_account_in_their_family(self):
        self.as_user(self.sharma_admin)
        self.assertEqual(self.delete(self.alice).status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(User.objects.filter(pk=self.alice.pk).exists())

    def test_super_admin_deletes_across_families(self):
        self.as_user(self.root)
        self.assertEqual(self.delete(self.meera).status_code, status.HTTP_204_NO_CONTENT)

    def test_family_admin_cannot_delete_in_another_family(self):
        self.as_user(self.sharma_admin)
        self.assertEqual(self.delete(self.meera).status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(User.objects.filter(pk=self.meera.pk).exists())

    def test_member_cannot_delete_anyone(self):
        self.as_user(self.alice)
        self.assertEqual(self.delete(self.sharma_admin).status_code, status.HTTP_403_FORBIDDEN)

    def test_nobody_can_delete_themselves(self):
        self.as_user(self.root)
        self.assertEqual(self.delete(self.root).status_code, status.HTTP_400_BAD_REQUEST)

    def test_family_admin_cannot_delete_a_super_admin_in_their_family(self):
        planted = User.objects.create_user(
            username="planted", email="planted@example.test", password=PASSWORD,
            role=Role.SUPER_ADMIN, family=self.sharmas,
        )
        self.as_user(self.sharma_admin)
        self.assertEqual(self.delete(planted).status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(User.objects.filter(pk=planted.pk).exists())

    def test_an_account_that_owns_holdings_is_kept(self):
        Investment.objects.create(
            owner=self.alice, category="STOCK", name="Alice ITC", opened_on="2024-01-01"
        )
        self.as_user(self.sharma_admin)
        response = self.delete(self.alice)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("1 investment", response.json()["detail"])
        self.assertTrue(User.objects.filter(pk=self.alice.pk).exists())


class FamilyAdminApiTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sharmas = Family.objects.create(name="Sharma")
        cls.iyers = Family.objects.create(name="Iyer")
        cls.root = User.objects.create_user(
            username="root", email="root@example.test", password=PASSWORD, role=Role.SUPER_ADMIN
        )
        cls.sharma_admin = User.objects.create_user(
            username="sharma_admin",
            email="sharma.admin@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
            family=cls.sharmas,
        )
        cls.alice = User.objects.create_user(
            username="alice", email="alice@example.test", password=PASSWORD, family=cls.sharmas
        )

    def as_user(self, user):
        self.client.force_authenticate(user=user)

    def test_super_admin_sees_all_families_with_member_counts(self):
        self.as_user(self.root)
        response = self.client.get(reverse("family-list"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = {row["name"]: row["member_count"] for row in response.json()["results"]}
        self.assertEqual(rows, {"Sharma": 2, "Iyer": 0})

    def test_family_admin_sees_only_their_own_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.get(reverse("family-list"))
        names = [row["name"] for row in response.json()["results"]]
        self.assertEqual(names, ["Sharma"])

    def test_family_admin_cannot_create_a_family(self):
        self.as_user(self.sharma_admin)
        response = self.client.post(reverse("family-list"), {"name": "Gupta"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Family.objects.filter(name="Gupta").exists())

    def test_super_admin_creates_a_family(self):
        self.as_user(self.root)
        response = self.client.post(reverse("family-list"), {"name": "  Gupta  "}, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertTrue(Family.objects.filter(name="Gupta").exists())

    def test_duplicate_family_names_are_refused_case_insensitively(self):
        self.as_user(self.root)
        response = self.client.post(reverse("family-list"), {"name": "sharma"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_family_with_members_cannot_be_deleted(self):
        self.as_user(self.root)
        response = self.client.delete(reverse("family-detail", args=[self.sharmas.id]))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("2 members", response.json()["detail"])
        self.assertTrue(Family.objects.filter(pk=self.sharmas.id).exists())

    def test_an_empty_family_can_be_deleted(self):
        self.as_user(self.root)
        response = self.client.delete(reverse("family-detail", args=[self.iyers.id]))
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Family.objects.filter(pk=self.iyers.id).exists())

    def test_member_cannot_list_families(self):
        self.as_user(self.alice)
        self.assertEqual(
            self.client.get(reverse("family-list")).status_code, status.HTTP_403_FORBIDDEN
        )


class RoleSemanticsTests(APITestCase):
    """The properties the querysets are built on."""

    def test_family_admin_without_a_family_administers_nobody(self):
        user = User.objects.create_user(
            username="stray",
            email="stray@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
        )
        self.assertFalse(user.is_admin)
        self.assertIsNone(user.administers_family_id)

    def test_super_admin_is_not_a_family_admin(self):
        user = User.objects.create_user(
            username="root2",
            email="root2@example.test",
            password=PASSWORD,
            role=Role.SUPER_ADMIN,
        )
        self.assertTrue(user.is_super_admin)
        self.assertFalse(user.is_family_admin)
        self.assertIsNone(user.administers_family_id)

    def test_django_superuser_ranks_as_super_admin(self):
        user = User.objects.create_superuser(
            username="django_root", email="dj@example.test", password=PASSWORD
        )
        self.assertTrue(user.is_super_admin)

    def test_a_stray_family_admin_sees_only_their_own_holdings(self):
        family = Family.objects.create(name="Solo")
        stray = User.objects.create_user(
            username="stray2",
            email="stray2@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
        )
        other = User.objects.create_user(
            username="other", email="other@example.test", password=PASSWORD, family=family
        )
        mine = Investment.objects.create(
            owner=stray, category="STOCK", name="Mine", opened_on="2024-01-01"
        )
        Investment.objects.create(
            owner=other, category="STOCK", name="Theirs", opened_on="2024-01-01"
        )

        from investments.reports import visible_investments

        self.assertEqual(list(visible_investments(stray)), [mine])


class SuperAdminInsideAFamilyTests(APITestCase):
    """A super admin who belongs to a family is still inside it.

    They therefore appear in a family admin's roster, which is right for
    reading. It was not right for `reset-password`: setting a super admin's
    credential is a way to sign in as one, and that was the one privileged
    route with no check on the *target*. Changing their role was already
    refused in `check_assignment`; this is the same rule for the password.
    """

    @classmethod
    def setUpTestData(cls):
        cls.family = Family.objects.create(name="Desai")
        cls.admin = User.objects.create_user(
            username="desai_admin",
            email="desai.admin@example.test",
            password=PASSWORD,
            role=Role.FAMILY_ADMIN,
            family=cls.family,
        )
        # A super admin who happens to live in the household.
        cls.root = User.objects.create_user(
            username="resident_root",
            email="resident.root@example.test",
            password=PASSWORD,
            role=Role.SUPER_ADMIN,
            family=cls.family,
        )
        cls.member = User.objects.create_user(
            username="ravi", email="ravi@example.test", password=PASSWORD, family=cls.family
        )

    def _reset(self, target):
        return self.client.post(
            reverse("user-reset-password", kwargs={"pk": target.pk}),
            {"new_password": "a-brand-new-passphrase"},
            format="json",
        )

    def test_family_admin_cannot_reset_a_super_admins_password(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self._reset(self.root).status_code, status.HTTP_400_BAD_REQUEST)

        self.root.refresh_from_db()
        self.assertFalse(self.root.check_password("a-brand-new-passphrase"))
        self.assertTrue(self.root.check_password(PASSWORD))

    def test_family_admin_can_still_reset_an_ordinary_member(self):
        self.client.force_authenticate(self.admin)
        self.assertEqual(self._reset(self.member).status_code, status.HTTP_204_NO_CONTENT)
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password("a-brand-new-passphrase"))

    def test_a_super_admin_can_reset_another_super_admin(self):
        self.client.force_authenticate(self.root)
        other = User.objects.create_user(
            username="other_root",
            email="other.root@example.test",
            password=PASSWORD,
            role=Role.SUPER_ADMIN,
        )
        self.assertEqual(self._reset(other).status_code, status.HTTP_204_NO_CONTENT)

    def test_family_admin_still_cannot_edit_a_super_admins_account(self):
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            reverse("user-detail", kwargs={"pk": self.root.pk}),
            {"is_active": False},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.root.refresh_from_db()
        self.assertTrue(self.root.is_active)
