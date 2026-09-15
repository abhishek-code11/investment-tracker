"""Notices, and what the reader has done with them.

The notices are derived, so the tests that matter are about the rules firing on
the right facts and staying quiet on the wrong ones - and about the one piece
that *is* stored: seen and dismissed, per reader.
"""

from datetime import date, timedelta

from django.urls import reverse
from rest_framework import status

from investments.models import NoticeState

from .test_api import BaseAPITestCase, fd_payload, stock_payload

URL = "notifications"


def days_ago(count):
    return (date.today() - timedelta(days=count)).isoformat()


def days_ahead(count):
    return (date.today() + timedelta(days=count)).isoformat()


def bought(when, quantity="10", price="1000"):
    return {"txn_date": when, "quantity": quantity, "price_per_unit": price, "charges": "0"}


class RuleTests(BaseAPITestCase):
    def notices(self, user=None):
        self.login(user or self.alice)
        response = self.client.get(reverse(URL))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()

    def kinds_for(self, body, name):
        return [notice for notice in body["notices"] if notice["kind"] == name]

    def test_a_holding_up_sharply_and_recently_is_announced(self):
        self.create_investment(
            self.alice,
            stock_payload(purchase=bought(days_ago(40)), current_price="1400"),
        )
        found = self.kinds_for(self.notices(), "QUICK_GAIN")
        self.assertEqual(len(found), 1)
        self.assertIn("Infosys", found[0]["title"])
        self.assertIn("40.00%", found[0]["title"])
        self.assertEqual(found[0]["tone"], "positive")

    def test_the_same_gain_held_for_years_is_not_a_quick_gain(self):
        self.create_investment(
            self.alice,
            stock_payload(purchase=bought(days_ago(800)), current_price="1400"),
        )
        self.assertEqual(self.kinds_for(self.notices(), "QUICK_GAIN"), [])

    def test_a_holding_with_no_price_is_never_announced_as_a_gain(self):
        # A value standing in at cost is not a gain, and must not be reported
        # as one - it earns a "needs a price" notice instead.
        payload = stock_payload(purchase=bought(days_ago(30)))
        payload.pop("current_price")
        self.create_investment(self.alice, payload)

        body = self.notices()
        self.assertEqual(self.kinds_for(body, "QUICK_GAIN"), [])
        self.assertEqual(len(self.kinds_for(body, "STALE_PRICE")), 1)

    def test_a_sharp_drop_is_announced(self):
        self.create_investment(
            self.alice,
            stock_payload(purchase=bought(days_ago(30)), current_price="700"),
        )
        found = self.kinds_for(self.notices(), "SHARP_DROP")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["tone"], "warning")

    def test_a_deposit_near_maturity_is_announced(self):
        self.create_investment(
            self.alice,
            fd_payload(
                detail={
                    "institution": "HDFC Bank",
                    "interest_rate": "7.1",
                    "start_date": days_ago(400),
                    "maturity_date": days_ahead(12),
                    "payout_frequency": "CUMULATIVE",
                    "compounding_per_year": 4,
                },
                purchase={"txn_date": days_ago(400), "price_per_unit": "200000"},
            ),
        )
        found = self.kinds_for(self.notices(), "MATURING")
        self.assertEqual(len(found), 1)
        self.assertIn("12 days", found[0]["title"])

    def test_a_deposit_maturing_next_year_is_left_alone(self):
        self.create_investment(self.alice, fd_payload())
        self.assertEqual(self.kinds_for(self.notices(), "MATURING"), [])

    def test_a_lot_close_to_long_term_is_flagged_for_tax_timing(self):
        self.create_investment(
            self.alice,
            stock_payload(purchase=bought(days_ago(340)), current_price="1400"),
        )
        found = self.kinds_for(self.notices(), "TAX_TIMING")
        self.assertEqual(len(found), 1)
        self.assertIn("days to long-term", found[0]["title"])

    def test_money_at_stake_sorts_above_good_news(self):
        self.create_investment(
            self.alice,
            stock_payload(purchase=bought(days_ago(340)), current_price="1400"),
        )
        self.create_investment(
            self.alice,
            stock_payload(name="TCS", purchase=bought(days_ago(40)), current_price="1400"),
        )
        kinds = [notice["kind"] for notice in self.notices()["notices"]]
        self.assertLess(kinds.index("TAX_TIMING"), kinds.index("QUICK_GAIN"))

    def test_an_empty_portfolio_has_nothing_to_say(self):
        body = self.notices()
        self.assertEqual(body["notices"], [])
        self.assertEqual(body["unread"], 0)
        # The filter list is still offered, so the UI can render its chips.
        self.assertTrue(body["kinds"])


class StateTests(BaseAPITestCase):
    def setUp(self):
        self.create_investment(
            self.alice,
            stock_payload(purchase=bought(days_ago(40)), current_price="1400"),
        )
        self.login(self.alice)

    def get(self):
        return self.client.get(reverse(URL)).json()

    def mark(self, **body):
        return self.client.post(reverse(URL), body, format="json")

    def test_everything_starts_unread(self):
        body = self.get()
        self.assertEqual(body["unread"], len(body["notices"]))
        self.assertTrue(all(not notice["seen"] for notice in body["notices"]))

    def test_marking_all_seen_clears_the_count_without_hiding_anything(self):
        before = self.get()
        response = self.mark(action="seen", all=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())

        body = response.json()
        self.assertEqual(body["unread"], 0)
        self.assertEqual(len(body["notices"]), len(before["notices"]))
        self.assertTrue(all(notice["seen"] for notice in body["notices"]))

    def test_dismissing_takes_it_off_the_list_and_keeps_it_off(self):
        key = next(n["key"] for n in self.get()["notices"] if n["kind"] == "QUICK_GAIN")
        body = self.mark(action="dismiss", keys=[key]).json()

        self.assertNotIn(key, [notice["key"] for notice in body["notices"]])
        # Still gone on a fresh read - the state is stored, the notice is not.
        self.assertNotIn(key, [notice["key"] for notice in self.get()["notices"]])

    def test_a_key_nobody_generated_is_ignored(self):
        response = self.mark(action="dismiss", keys=["QUICK_GAIN:9999", "nonsense"])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertFalse(NoticeState.objects.filter(key="nonsense").exists())
        self.assertFalse(NoticeState.objects.filter(key="QUICK_GAIN:9999").exists())

    def test_an_unknown_action_is_a_field_error(self):
        response = self.mark(action="explode", all=True)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("action", response.json()["errors"])

    def test_keys_must_be_a_list(self):
        response = self.mark(action="seen", keys="QUICK_GAIN:1")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ScopeTests(BaseAPITestCase):
    """A bell carries what its reader may already see, and nothing more."""

    def setUp(self):
        self.create_investment(
            self.alice,
            stock_payload(purchase=bought(days_ago(40)), current_price="1400"),
        )
        self.create_investment(
            self.bob,
            stock_payload(name="TCS", purchase=bought(days_ago(40)), current_price="1400"),
        )

    def notices_for(self, user):
        self.login(user)
        return self.client.get(reverse(URL)).json()["notices"]

    def test_a_member_is_told_only_about_their_own_holdings(self):
        titles = [notice["title"] for notice in self.notices_for(self.bob)]
        self.assertTrue(any("TCS" in title for title in titles))
        self.assertFalse(any("Infosys" in title for title in titles))

    def test_seen_state_is_each_readers_own(self):
        self.login(self.bob)
        self.client.post(reverse(URL), {"action": "seen", "all": True}, format="json")

        self.login(self.alice)
        self.assertGreater(self.client.get(reverse(URL)).json()["unread"], 0)

    def test_a_super_admin_is_told_whose_holding_it_is(self):
        notices = self.notices_for(self.admin)
        self.assertGreaterEqual(len(notices), 2)
        self.assertTrue(any("alice" in (notice["detail"] or "") for notice in notices))

    def test_anonymous_callers_are_turned_away(self):
        self.client.force_authenticate(user=None)
        self.assertIn(self.client.get(reverse(URL)).status_code, {401, 403})
