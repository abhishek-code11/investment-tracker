"""Authentication API tests.

These live with the app that owns the endpoints; ownership and admin tests stay
next to the investment API they protect.
"""

from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .models import User

PASSWORD = "correct-horse-battery"


class AuthenticationTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="alice", email="Alice@Family.test", password=PASSWORD
        )

    def test_login_with_username(self):
        response = self.client.post(
            reverse("login"), {"identifier": "alice", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["username"], "alice")
        self.assertNotIn("password", response.json())

    def test_login_with_email_is_case_insensitive(self):
        response = self.client.post(
            reverse("login"), {"identifier": "alice@family.test", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_invalid_password_is_rejected_without_revealing_the_account(self):
        response = self.client.post(
            reverse("login"), {"identifier": "alice", "password": "wrong-password"}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()["detail"], "Invalid credentials.")

    def test_unknown_user_gets_the_same_message(self):
        response = self.client.post(
            reverse("login"), {"identifier": "nobody", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.json()["detail"], "Invalid credentials.")

    def test_disabled_account_cannot_log_in(self):
        self.user.is_active = False
        self.user.save()
        response = self.client.post(
            reverse("login"), {"identifier": "alice", "password": PASSWORD}, format="json"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_password_is_hashed(self):
        self.assertNotEqual(self.user.password, PASSWORD)
        self.assertTrue(self.user.password.startswith("pbkdf2_"))

    def test_anonymous_requests_are_rejected(self):
        for url in [reverse("investment-list"), reverse("dashboard"), reverse("me")]:
            self.assertEqual(self.client.get(url).status_code, status.HTTP_403_FORBIDDEN, url)

    def test_logout_ends_the_session(self):
        self.client.post(reverse("login"), {"identifier": "alice", "password": PASSWORD}, format="json")
        self.assertEqual(self.client.get(reverse("me")).status_code, status.HTTP_200_OK)
        self.client.post(reverse("logout"))
        self.assertEqual(self.client.get(reverse("me")).status_code, status.HTTP_403_FORBIDDEN)
