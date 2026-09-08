"""The upgrade path from the single-household model.

An existing install has users whose role is the old `ADMIN` and whose family is
null. This exercises the data migration directly, because getting that wrong
would either lock the existing admin out or silently widen what a member sees.
"""

import importlib

from django.apps import apps as global_apps
from django.test import TestCase

from .models import Family, Role, User

migration = importlib.import_module("accounts.migrations.0002_family_and_roles")


class AdoptExistingUsersTests(TestCase):
    def run_migration(self):
        migration.adopt_existing_users(global_apps, None)

    def test_the_old_admin_becomes_a_super_admin(self):
        User.objects.create_user(
            username="old_admin", email="old.admin@example.test", password="x" * 14
        )
        # Written raw: "ADMIN" is no longer a valid choice for the field.
        User.objects.filter(username="old_admin").update(role="ADMIN", family=None)

        self.run_migration()

        upgraded = User.objects.get(username="old_admin")
        self.assertEqual(upgraded.role, Role.SUPER_ADMIN)
        self.assertTrue(upgraded.is_super_admin)
        # They saw every portfolio yesterday; they still do.
        self.assertTrue(upgraded.is_admin)

    def test_everyone_lands_in_one_family(self):
        for name in ("a", "b", "c"):
            User.objects.create_user(
                username=name, email="%s@example.test" % name, password="x" * 14
            )
        User.objects.update(family=None)

        self.run_migration()

        families = set(User.objects.values_list("family__name", flat=True))
        self.assertEqual(families, {migration.DEFAULT_FAMILY_NAME})
        self.assertEqual(Family.objects.count(), 1)

    def test_members_keep_their_role(self):
        User.objects.create_user(
            username="member", email="member@example.test", password="x" * 14
        )
        User.objects.update(family=None)

        self.run_migration()

        self.assertEqual(User.objects.get(username="member").role, Role.MEMBER)

    def test_it_is_idempotent(self):
        User.objects.create_user(username="solo", email="solo@example.test", password="x" * 14)
        User.objects.update(family=None, role="ADMIN")

        self.run_migration()
        self.run_migration()

        self.assertEqual(Family.objects.count(), 1)
        self.assertEqual(User.objects.get(username="solo").role, Role.SUPER_ADMIN)

    def test_an_empty_install_creates_no_family(self):
        self.assertFalse(User.objects.exists())
        self.run_migration()
        self.assertEqual(Family.objects.count(), 0)

    def test_users_already_in_a_family_are_left_alone(self):
        keepers = Family.objects.create(name="Keepers")
        User.objects.create_user(
            username="placed", email="placed@example.test", password="x" * 14, family=keepers
        )

        self.run_migration()

        self.assertEqual(User.objects.get(username="placed").family, keepers)
