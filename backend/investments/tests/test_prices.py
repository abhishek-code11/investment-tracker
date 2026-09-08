"""Live price provider tests.

The network is always mocked: the suite must not fail because Yahoo Finance is
slow, rate limiting, or blocked by a corporate proxy.
"""

import json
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

        def fake_urlopen(request, timeout=None):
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
