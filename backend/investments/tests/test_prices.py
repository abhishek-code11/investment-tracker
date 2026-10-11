"""Live price provider tests.

The network is always mocked: the suite must not fail because Yahoo Finance is
slow, rate limiting, or blocked by a corporate proxy.
"""

import json
import ssl
import urllib.error
from datetime import date
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import Role, User
from investments import prices
from investments.models import (
    Category,
    GoldDetail,
    Metal,
    Investment,
    StockDetail,
    StockExchange,
    Transaction,
    TransactionKind,
    Valuation,
    ValuationSource,
)

PASSWORD = "correct-horse-battery"


def chart_response(price=1500.0, currency="INR", previous=None):
    body = {
        "chart": {
            "result": [
                {
                    "meta": {
                        "regularMarketPrice": price,
                        "chartPreviousClose": previous,
                        "currency": currency,
                        "exchangeName": "NSI",
                    }
                }
            ],
            "error": None,
        }
    }
    return BytesIO(json.dumps(body).encode())


class TickerTests(SimpleTestCase):
    def _stock(self, symbol, exchange=StockExchange.NSE):
        investment = Investment(category=Category.STOCK, name="X")
        investment.stock_detail = StockDetail(symbol=symbol, exchange=exchange)
        return investment

    def test_nse_and_bse_get_yahoo_suffixes(self):
        self.assertEqual(prices.ticker_for(self._stock("INFY")), "INFY.NS")
        self.assertEqual(prices.ticker_for(self._stock("INFY", StockExchange.BSE)), "INFY.BO")

    def test_symbol_is_normalised(self):
        self.assertEqual(prices.ticker_for(self._stock("  infy  ")), "INFY.NS")

    def test_an_already_qualified_symbol_is_left_alone(self):
        self.assertEqual(prices.ticker_for(self._stock("INFY.NS", StockExchange.BSE)), "INFY.NS")

    def test_unpriceable_investments_return_none(self):
        self.assertIsNone(prices.ticker_for(self._stock("")))

        gold = Investment(category=Category.GOLD, name="Gold")
        gold.gold_detail = GoldDetail(form="DIGITAL")
        self.assertIsNone(prices.ticker_for(gold))


class FetchQuoteTests(SimpleTestCase):
    def test_reads_the_regular_market_price(self):
        with patch("urllib.request.urlopen", return_value=chart_response(1234.5)):
            quote = prices.fetch_quote("INFY.NS")
        self.assertEqual(quote["price"], Decimal("1234.5"))
        self.assertEqual(quote["currency"], "INR")

    def test_price_avoids_binary_float_error(self):
        """0.1-style values must survive as exact decimals, not 0.1000000000000000055."""
        with patch("urllib.request.urlopen", return_value=chart_response(1130.1)):
            quote = prices.fetch_quote("INFY.NS")
        self.assertEqual(quote["price"], Decimal("1130.1"))

    def test_falls_back_to_previous_close_before_the_first_trade(self):
        with patch(
            "urllib.request.urlopen", return_value=chart_response(price=None, previous=980.25)
        ):
            self.assertEqual(prices.fetch_quote("INFY.NS")["price"], Decimal("980.25"))

    def test_unknown_symbol_is_reported_clearly(self):
        error = urllib.error.HTTPError("url", 404, "Not Found", {}, BytesIO(b"{}"))
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(prices.PriceUnavailable) as caught:
                prices.fetch_quote("NOPE.NS")
        self.assertIn("not found", str(caught.exception).lower())

    def test_rate_limiting_is_reported_clearly(self):
        error = urllib.error.HTTPError("url", 429, "Too Many", {}, BytesIO(b"{}"))
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(prices.PriceUnavailable) as caught:
                prices.fetch_quote("INFY.NS")
        self.assertIn("rate limit", str(caught.exception).lower())

    def test_network_failure_does_not_leak_a_stack_trace(self):
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("no route")):
            with self.assertRaises(prices.PriceUnavailable) as caught:
                prices.fetch_quote("INFY.NS")
        self.assertIn("Could not reach", str(caught.exception))

    def test_a_rejected_certificate_is_not_reported_as_a_dead_connection(self):
        """A proxy inspecting TLS is not a broken network, and saying so costs an hour."""
        reason = ssl.SSLCertVerificationError(
            1, "certificate verify failed: Missing Authority Key Identifier"
        )
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError(reason)):
            with self.assertRaises(prices.PriceUnavailable) as caught:
                prices.fetch_quote("INFY.NS")
        message = str(caught.exception)
        self.assertIn("certificate", message.lower())
        self.assertIn("PRICE_TLS_RELAXED", message)
        self.assertNotIn("Check the connection", message)

    def test_the_relaxed_context_still_verifies_the_certificate(self):
        """It drops conformance linting, not verification. That distinction is the point."""
        with self.settings(PRICE_TLS_RELAXED=True):
            relaxed = prices._tls()
        with self.settings(PRICE_TLS_RELAXED=False):
            strict = prices._tls()

        self.assertEqual(relaxed.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(relaxed.check_hostname)
        self.assertFalse(relaxed.verify_flags & ssl.VERIFY_X509_STRICT)
        self.assertTrue(strict.verify_flags & ssl.VERIFY_X509_STRICT)

    def test_zero_and_missing_prices_are_refused(self):
        for payload in (chart_response(0), chart_response(price=None, previous=None)):
            with patch("urllib.request.urlopen", return_value=payload):
                with self.assertRaises(prices.PriceUnavailable):
                    prices.fetch_quote("INFY.NS")


class RefreshPricesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="alice", email="alice@family.test", password=PASSWORD
        )

    def _stock(self, name="Infosys", symbol="INFY", quantity="10", price="1000"):
        investment = Investment.objects.create(
            owner=self.user, category=Category.STOCK, name=name, opened_on=date(2024, 1, 10)
        )
        StockDetail.objects.create(investment=investment, symbol=symbol)
        Transaction.objects.create(
            investment=investment,
            kind=TransactionKind.BUY,
            txn_date=date(2024, 1, 10),
            quantity=Decimal(quantity),
            price_per_unit=Decimal(price),
            amount=Decimal(quantity) * Decimal(price),
        )
        return investment

    def test_stores_the_price_as_an_api_valuation(self):
        investment = self._stock()
        with patch("urllib.request.urlopen", return_value=chart_response(1500)):
            report = prices.refresh_prices([investment], self.user)

        self.assertEqual(len(report["updated"]), 1)
        self.assertEqual(report["updated"][0]["ticker"], "INFY.NS")

        valuation = Valuation.objects.get(investment=investment)
        self.assertEqual(valuation.price_per_unit, Decimal("1500"))
        self.assertEqual(valuation.source, ValuationSource.API)
        self.assertEqual(valuation.as_of, date.today())
        self.assertEqual(valuation.created_by, self.user)

    def test_a_refresh_replaces_todays_manual_mark_rather_than_duplicating_it(self):
        investment = self._stock()
        Valuation.objects.create(
            investment=investment, as_of=date.today(), price_per_unit=Decimal("1"),
            source=ValuationSource.MANUAL,
        )
        with patch("urllib.request.urlopen", return_value=chart_response(1500)):
            prices.refresh_prices([investment], self.user)

        self.assertEqual(investment.valuations.count(), 1)
        self.assertEqual(investment.valuations.first().source, ValuationSource.API)

    def test_a_foreign_currency_quote_is_refused(self):
        """A USD price written into an INR holding would corrupt every total."""
        investment = self._stock()
        with patch("urllib.request.urlopen", return_value=chart_response(90, currency="USD")):
            report = prices.refresh_prices([investment], self.user)

        self.assertEqual(report["updated"], [])
        self.assertIn("USD", report["failed"][0]["reason"])
        self.assertFalse(Valuation.objects.exists())

    def test_one_bad_symbol_does_not_lose_the_other_prices(self):
        good = self._stock(name="Infosys", symbol="INFY")
        bad = self._stock(name="Delisted", symbol="NOPE")

        def fake_urlopen(request, timeout=None, **kwargs):
            if "NOPE" in request.full_url:
                raise urllib.error.HTTPError(request.full_url, 404, "NF", {}, BytesIO(b"{}"))
            return chart_response(1500)

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            report = prices.refresh_prices([good, bad], self.user)

        self.assertEqual([row["id"] for row in report["updated"]], [good.id])
        self.assertEqual([row["id"] for row in report["failed"]], [bad.id])


class RefreshEndpointTests(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(
            username="alice", email="alice@family.test", password=PASSWORD
        )
        cls.bob = User.objects.create_user(
            username="bob", email="bob@family.test", password=PASSWORD
        )
        cls.admin = User.objects.create_user(
            username="admin", email="admin@family.test", password=PASSWORD, role=Role.SUPER_ADMIN
        )

    def _stock(self, owner, name="Infosys", symbol="INFY"):
        investment = Investment.objects.create(
            owner=owner, category=Category.STOCK, name=name, opened_on=date(2024, 1, 10)
        )
        StockDetail.objects.create(investment=investment, symbol=symbol)
        Transaction.objects.create(
            investment=investment,
            kind=TransactionKind.BUY,
            txn_date=date(2024, 1, 10),
            quantity=Decimal("10"),
            price_per_unit=Decimal("1000"),
            amount=Decimal("10000"),
        )
        return investment

    def test_refresh_recalculates_the_whole_position(self):
        investment = self._stock(self.alice)
        self.client.force_authenticate(self.alice)

        with patch("urllib.request.urlopen", return_value=chart_response(1500)):
            response = self.client.post(reverse("investment-refresh-price", args=[investment.id]))

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        computed = response.json()["metrics"]
        self.assertEqual(computed["current_value"], "15000.00")   # 10 x 1500
        self.assertEqual(computed["unrealized_gain"], "5000.00")
        self.assertEqual(computed["return_pct"], "50.00")
        self.assertEqual(computed["valuation_source"], "API")
        self.assertFalse(computed["is_estimated"])

    def test_bulk_refresh_covers_only_the_callers_holdings(self):
        self._stock(self.alice, name="Infosys", symbol="INFY")
        bobs = self._stock(self.bob, name="TCS", symbol="TCS")
        self.client.force_authenticate(self.alice)

        with patch("urllib.request.urlopen", return_value=chart_response(1500)):
            response = self.client.post(reverse("investment-refresh-prices"))

        report = response.json()
        self.assertEqual(len(report["updated"]), 1)
        self.assertEqual(report["updated"][0]["name"], "Infosys")
        self.assertFalse(Valuation.objects.filter(investment=bobs).exists())

    def test_a_member_cannot_refresh_someone_elses_investment(self):
        investment = self._stock(self.alice)
        self.client.force_authenticate(self.bob)

        with patch("urllib.request.urlopen", return_value=chart_response(1500)) as fetched:
            response = self.client.post(reverse("investment-refresh-price", args=[investment.id]))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        fetched.assert_not_called()
        self.assertFalse(Valuation.objects.exists())

    def test_anonymous_callers_are_rejected(self):
        investment = self._stock(self.alice)
        self.assertEqual(
            self.client.post(reverse("investment-refresh-price", args=[investment.id])).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_a_closed_position_is_not_repriced(self):
        investment = self._stock(self.alice)
        investment.status = "SOLD"
        investment.save()
        self.client.force_authenticate(self.alice)

        response = self.client.post(reverse("investment-refresh-price", args=[investment.id]))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_provider_outage_reports_cleanly_instead_of_a_500(self):
        self._stock(self.alice)
        self.client.force_authenticate(self.alice)

        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            response = self.client.post(reverse("investment-refresh-prices"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["updated"], [])
        self.assertEqual(len(response.json()["failed"]), 1)


class IndianGoldPriceTests(SimpleTestCase):
    """The reference price has to be the Indian price, not the world price."""

    def test_fineness_reads_what_people_write_on_a_bill(self):
        for text, expected in [
            ("24K", "1"),
            ("22K", "0.9166666666666666666666666667"),
            ("22 kt", "0.9166666666666666666666666667"),
            ("18K", "0.75"),
            ("916", "0.916"),
            ("995", "0.995"),
            ("99.5%", "0.995"),
            ("22", "0.9166666666666666666666666667"),
        ]:
            with self.subTest(purity=text):
                self.assertEqual(prices.fineness(text), Decimal(expected))

    def test_unstated_or_unreadable_purity_assumes_pure(self):
        # Never mark a holding down because a note could not be parsed.
        for text in ["", None, "hallmarked", "yellow gold"]:
            with self.subTest(purity=text):
                self.assertEqual(prices.fineness(text), Decimal("1"))

    @patch("investments.prices.fetch_quote")
    def test_reference_price_lands_spot_in_india(self, fetch):
        # $2000/oz at Rs 83 = Rs 5337.06/gram of metal before it clears customs.
        fetch.side_effect = [
            {"price": Decimal("2000"), "currency": "USD", "exchange": "", "ticker": "GC=F"},
            {"price": Decimal("83"), "currency": "INR", "exchange": "", "ticker": "USDINR=X"},
        ]
        with self.settings(
            COMMODITY_IMPORT_DUTY_PCT="6", COMMODITY_GST_PCT="3", COMMODITY_LOCAL_PREMIUM_PCT="0"
        ):
            result = prices.fetch_spot_reference_per_gram()

        spot_per_gram = Decimal("2000") * Decimal("83") / prices.GRAMS_PER_TROY_OUNCE
        expected = (spot_per_gram * Decimal("1.06") * Decimal("1.03")).quantize(Decimal("0.0001"))
        self.assertEqual(result["price"], expected)
        # ~9% above bare spot: that gap was the whole bug.
        self.assertGreater(result["price"], result["spot_per_gram"])
        self.assertEqual(result["currency"], "INR")

    @patch("investments.prices.fetch_quote")
    def test_duty_and_gst_are_knobs(self, fetch):
        fetch.side_effect = [
            {"price": Decimal("2000"), "currency": "USD", "exchange": "", "ticker": "GC=F"},
            {"price": Decimal("83"), "currency": "INR", "exchange": "", "ticker": "USDINR=X"},
        ]
        with self.settings(
            COMMODITY_IMPORT_DUTY_PCT="0", COMMODITY_GST_PCT="0", COMMODITY_LOCAL_PREMIUM_PCT="0"
        ):
            result = prices.fetch_spot_reference_per_gram()
        self.assertEqual(result["price"], result["spot_per_gram"])

    def test_plan_carries_the_holdings_purity(self):
        gold = Investment(category=Category.GOLD, name="Chain")
        gold.gold_detail = GoldDetail(form="PHYSICAL", unit="GRAM", purity="22K")
        plan = prices.price_plan(gold)
        self.assertEqual(plan["via"], "SPOT_REFERENCE")
        self.assertEqual(plan["fineness"], Decimal("22") / Decimal("24"))


class GoldPurityRefreshTests(TestCase):
    """A 22K holding must not be marked at the 24K price."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="goldie", email="goldie@example.com", password=PASSWORD
        )

    def _holding(self, purity):
        investment = Investment.objects.create(
            owner=self.user, category=Category.GOLD, name="Bangles",
            opened_on=date(2024, 1, 1),
        )
        GoldDetail.objects.create(
            investment=investment, form="PHYSICAL", unit="GRAM", purity=purity
        )
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=Decimal("10"), price_per_unit=Decimal("6000"), amount=Decimal("60000"),
        )
        return investment

    @patch("investments.prices.fetch_spot_reference_per_gram")
    def test_22k_is_marked_below_24k(self, reference):
        reference.return_value = {"price": Decimal("7200.0000"), "currency": "INR"}

        pure = self._holding("24K")
        jewellery = self._holding("22K")
        prices.refresh_prices([pure, jewellery], self.user)

        self.assertEqual(
            Valuation.objects.get(investment=pure).price_per_unit, Decimal("7200.000000")
        )
        self.assertEqual(
            Valuation.objects.get(investment=jewellery).price_per_unit,
            (Decimal("7200") * Decimal("22") / Decimal("24")).quantize(Decimal("0.0001")),
        )

    @patch("investments.prices.fetch_spot_reference_per_gram")
    def test_reference_is_fetched_once_for_every_gold_holding(self, reference):
        reference.return_value = {"price": Decimal("7200.0000"), "currency": "INR"}
        prices.refresh_prices([self._holding("24K"), self._holding("22K")], self.user)
        self.assertEqual(reference.call_count, 1)


class PriceGroupTests(APITestCase):
    """One rate per market, applied across every holding priced off it.

    A gram of gold is worth a gram of gold. Marking one bar and leaving its
    twin at last month's rate reports a portfolio that does not exist, so the
    rate fans out - scaled by each holding's own purity, because 22K and 24K
    are not the same gram.
    """

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(
            username="alice", email="alice@g.test", password=PASSWORD
        )
        cls.stranger = User.objects.create_user(
            username="stranger", email="stranger@g.test", password=PASSWORD
        )

    def _metal(self, name, purity="24K", metal="GOLD", form="PHYSICAL",
               unit="GRAM", owner=None, symbol=""):
        investment = Investment.objects.create(
            owner=owner or self.alice, category=Category.GOLD, name=name,
            opened_on=date(2024, 1, 1),
        )
        GoldDetail.objects.create(
            investment=investment, metal=metal, form=form, unit=unit,
            purity=purity, symbol=symbol,
        )
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=Decimal("10"), price_per_unit=Decimal("6000"), amount=Decimal("60000"),
        )
        return investment

    def _stock(self, name, symbol, owner=None):
        investment = Investment.objects.create(
            owner=owner or self.alice, category=Category.STOCK, name=name,
            opened_on=date(2024, 1, 1),
        )
        StockDetail.objects.create(investment=investment, symbol=symbol)
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=Decimal("5"), price_per_unit=Decimal("100"), amount=Decimal("500"),
        )
        return investment

    def _mark(self, investment, price, as_of="2025-06-01"):
        return self.client.post(
            reverse("investment-valuations", kwargs={"pk": investment.pk}),
            {"as_of": as_of, "price_per_unit": str(price)},
            format="json",
        )

    def _price(self, investment):
        return Valuation.objects.get(investment=investment).price_per_unit

    # --- grouping ---------------------------------------------------------

    def test_all_physical_gold_shares_one_group(self):
        coin = self._metal("Coin", "24K")
        bar = self._metal("Bar", "24K")
        self.assertEqual(prices.plan_key(coin), "METAL:GOLD")
        self.assertEqual(prices.plan_key(coin), prices.plan_key(bar))

    def test_silver_is_its_own_group(self):
        gold = self._metal("Coin", "24K", metal="GOLD")
        silver = self._metal("Bowl", "925", metal="SILVER")
        self.assertEqual(prices.plan_key(silver), "METAL:SILVER")
        self.assertNotEqual(prices.plan_key(gold), prices.plan_key(silver))

    def test_an_etf_is_grouped_by_its_ticker_not_by_metal(self):
        etf = self._metal("GoldBeES", form="ETF", unit="UNIT", symbol="GOLDBEES")
        self.assertEqual(prices.plan_key(etf), "TICKER:GOLDBEES.NS")

    # --- marking one holding marks the group ------------------------------

    def test_marking_one_gold_holding_marks_them_all(self):
        coin = self._metal("Coin", "24K")
        bar = self._metal("Bar", "24K")
        digital = self._metal("SafeGold", "24K", form="DIGITAL")

        self.client.force_authenticate(self.alice)
        response = self._mark(coin, "14940")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["marked"]["count"], 3)

        for holding in [coin, bar, digital]:
            with self.subTest(holding=holding.name):
                self.assertEqual(self._price(holding), Decimal("14940.000000"))

    def test_each_holding_is_scaled_by_its_own_purity(self):
        coin = self._metal("24K coin", "24K")
        chain = self._metal("22K chain", "22K")

        self.client.force_authenticate(self.alice)
        # Entered against the pure coin: the chain must come out 22/24 of it.
        self._mark(coin, "14940")
        self.assertEqual(self._price(coin), Decimal("14940.000000"))
        self.assertEqual(
            self._price(chain),
            (Decimal("14940") * Decimal("22") / Decimal("24")).quantize(Decimal("0.000001")),
        )

    def test_a_rate_entered_on_a_22k_holding_still_lands_right_on_24k(self):
        coin = self._metal("24K coin", "24K")
        chain = self._metal("22K chain", "22K")

        self.client.force_authenticate(self.alice)
        # 13695 is what 22K is worth when pure gold is 14940.
        self._mark(chain, "13695")
        self.assertEqual(self._price(chain), Decimal("13695.000000"))
        self.assertEqual(self._price(coin), Decimal("14940.000000"))

    def test_marking_gold_leaves_silver_alone(self):
        gold = self._metal("Coin", "24K", metal="GOLD")
        silver = self._metal("Bowl", "999", metal="SILVER")

        self.client.force_authenticate(self.alice)
        self._mark(gold, "14940")
        self.assertEqual(self._price(gold), Decimal("14940.000000"))
        self.assertFalse(Valuation.objects.filter(investment=silver).exists())

    def test_two_holdings_of_one_share_move_together(self):
        first = self._stock("Infosys - demat", "INFY")
        second = self._stock("Infosys - old folio", "INFY")
        other = self._stock("ITC", "ITC")

        self.client.force_authenticate(self.alice)
        self._mark(first, "1650")
        self.assertEqual(self._price(second), Decimal("1650.000000"))
        self.assertFalse(Valuation.objects.filter(investment=other).exists())

    def test_a_closed_holding_is_not_re_marked(self):
        coin = self._metal("Coin", "24K")
        old = self._metal("Sold bar", "24K")
        old.status = "SOLD"
        old.closed_on = date(2025, 1, 1)
        old.save()

        self.client.force_authenticate(self.alice)
        self._mark(coin, "14940")
        self.assertFalse(Valuation.objects.filter(investment=old).exists())

    # --- the boundary -----------------------------------------------------

    def test_it_never_reaches_another_users_holdings(self):
        mine = self._metal("My coin", "24K")
        theirs = self._metal("Their coin", "24K", owner=self.stranger)

        self.client.force_authenticate(self.alice)
        response = self._mark(mine, "14940")
        self.assertEqual(response.json()["marked"]["count"], 1)
        self.assertFalse(Valuation.objects.filter(investment=theirs).exists())


class MarketPriceEndpointTests(APITestCase):
    """Setting a rate by market rather than by holding."""

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(
            username="alice", email="alice@m.test", password=PASSWORD
        )
        cls.stranger = User.objects.create_user(
            username="stranger", email="stranger@m.test", password=PASSWORD
        )

    def _metal(self, name, purity="24K", metal="GOLD", owner=None):
        investment = Investment.objects.create(
            owner=owner or self.alice, category=Category.GOLD, name=name,
            opened_on=date(2024, 1, 1),
        )
        GoldDetail.objects.create(
            investment=investment, metal=metal, form="PHYSICAL", unit="GRAM", purity=purity
        )
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=Decimal("10"), price_per_unit=Decimal("6000"), amount=Decimal("60000"),
        )
        return investment

    def test_it_lists_one_row_per_market(self):
        self._metal("Coin", "24K")
        self._metal("Chain", "22K")
        self._metal("Bowl", "999", metal="SILVER")

        self.client.force_authenticate(self.alice)
        response = self.client.get(reverse("market-prices"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        groups = {row["key"]: row for row in response.json()["groups"]}
        self.assertEqual(set(groups), {"METAL:GOLD", "METAL:SILVER"})
        self.assertEqual(groups["METAL:GOLD"]["holdings"], 2)
        self.assertEqual(groups["METAL:SILVER"]["holdings"], 1)
        self.assertIn("Gold", groups["METAL:GOLD"]["label"])

    def test_setting_a_group_rate_marks_every_holding_in_it(self):
        coin = self._metal("Coin", "24K")
        chain = self._metal("Chain", "22K")

        self.client.force_authenticate(self.alice)
        response = self.client.post(
            reverse("market-prices"),
            {"group": "METAL:GOLD", "price_per_unit": "14940", "as_of": "2025-06-01"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["count"], 2)

        self.assertEqual(
            Valuation.objects.get(investment=coin).price_per_unit, Decimal("14940.000000")
        )
        self.assertEqual(
            Valuation.objects.get(investment=chain).price_per_unit,
            (Decimal("14940") * Decimal("22") / Decimal("24")).quantize(Decimal("0.000001")),
        )

    def test_a_group_the_caller_holds_nothing_in_is_not_found(self):
        self._metal("Coin", "24K")
        self.client.force_authenticate(self.alice)
        response = self.client.post(
            reverse("market-prices"),
            {"group": "METAL:SILVER", "price_per_unit": "900"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_another_users_group_is_not_reachable_by_key(self):
        theirs = self._metal("Their coin", "24K", owner=self.stranger)
        self.client.force_authenticate(self.alice)
        response = self.client.post(
            reverse("market-prices"),
            {"group": "METAL:GOLD", "price_per_unit": "14940"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(Valuation.objects.filter(investment=theirs).exists())

    def test_a_future_dated_or_zero_rate_is_refused(self):
        self._metal("Coin", "24K")
        self.client.force_authenticate(self.alice)
        for payload in [
            {"group": "METAL:GOLD", "price_per_unit": "14940", "as_of": "2099-01-01"},
            {"group": "METAL:GOLD", "price_per_unit": "0"},
        ]:
            with self.subTest(payload=payload):
                response = self.client.post(reverse("market-prices"), payload, format="json")
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_it_needs_authentication(self):
        response = self.client.get(reverse("market-prices"))
        self.assertIn(response.status_code, {401, 403})
