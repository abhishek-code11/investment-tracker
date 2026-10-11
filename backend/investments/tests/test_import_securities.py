"""The security master: identified by ISIN, across NSE and BSE, and holdings follow it."""

import tempfile
from datetime import date
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from accounts.models import User
from investments.models import (
    Category,
    Investment,
    Security,
    SecurityKind,
    StockDetail,
    StockExchange,
)

NSE_HEADER = "SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE\n"
BSE_HEADER = "TradDt,Sgmt,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,FinInstrmNm\n"


class SecurityMasterTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.owner = User.objects.create_user(username="owner", password="x")

    def run_source(self, source, text):
        path = self.tmp / f"{source}.csv"
        path.write_text(text, encoding="utf-8")
        call_command("import_securities", only=source, file=str(path), stdout=StringIO(), stderr=StringIO())

    def nse(self, *rows):
        self.run_source(
            "equity",
            NSE_HEADER + "".join(f"{s},{n},EQ,01-Jan-2020,10,1,{i},10\n" for s, n, i in rows),
        )

    def bse(self, *rows):
        self.run_source(
            "bse",
            BSE_HEADER + "".join(f"2026-10-09,CM,STK,{c},{i},{s},A,{n}\n" for c, i, s, n in rows),
        )

    def holding(self, symbol, exchange=StockExchange.NSE, isin="", name="My shares"):
        investment = Investment.objects.create(
            owner=self.owner, category=Category.STOCK, name=name, opened_on=date(2024, 1, 1)
        )
        StockDetail.objects.create(investment=investment, symbol=symbol, exchange=exchange, isin=isin)
        return investment

    def test_a_ticker_change_updates_the_row_and_the_holding_follows(self):
        self.nse(("OLDCO", "Old Co Ltd", "INE001A01010"))
        row = Security.objects.get(symbol="OLDCO")
        investment = self.holding("OLDCO", isin="INE001A01010", name="Old Co")

        self.nse(("NEWCO", "New Co Ltd", "INE001A01010"))

        row.refresh_from_db()
        self.assertEqual((row.symbol, row.name, row.is_active), ("NEWCO", "New Co Ltd", True))
        self.assertEqual(Security.objects.filter(isin="INE001A01010").count(), 1)
        investment.refresh_from_db()
        self.assertEqual(investment.stock_detail.symbol, "NEWCO")
        self.assertEqual(investment.name, "Old Co")  # the holding's own name is kept

    def test_bse_codes_go_on_nse_rows_and_bse_only_shares_get_their_own(self):
        self.nse(("BOTH", "Both Ltd", "INE002A01010"))
        self.bse(
            ("500001", "INE002A01010", "BOTH", "BOTH LTD"),
            ("500002", "INE003A01010", "ONLY", "ONLY BSE LTD"),
            ("978115", "INE06WU07098", "1050LIF29A", "A DEBENTURE"),  # not a share
        )
        self.assertFalse(Security.objects.filter(symbol="1050LIF29A").exists())

        self.assertEqual(Security.objects.get(symbol="BOTH", exchange=StockExchange.NSE).bse_code, "500001")
        self.assertFalse(Security.objects.filter(isin="INE002A01010", exchange=StockExchange.BSE).exists())
        only = Security.objects.get(isin="INE003A01010")
        self.assertEqual((only.exchange, only.symbol, only.bse_code), (StockExchange.BSE, "ONLY", "500002"))

        # A day ONLY did not trade retires nothing, and an NSE run leaves BSE alone.
        self.bse(("500001", "INE002A01010", "BOTH", "BOTH LTD"))
        self.nse(("BOTH", "Both Ltd", "INE002A01010"))
        only.refresh_from_db()
        self.assertTrue(only.is_active)

    def test_a_scrip_code_holding_is_identified_from_the_bhavcopy(self):
        investment = self.holding("500002", exchange=StockExchange.BSE)
        self.bse(("500002", "INE003A01010", "ONLY", "ONLY BSE LTD"))
        detail = StockDetail.objects.get(pk=investment.pk)
        self.assertEqual((detail.symbol, detail.exchange, detail.isin), ("ONLY", StockExchange.BSE, "INE003A01010"))

    def test_a_ticker_is_only_matched_on_its_own_exchange(self):
        # The same ticker can be two different companies on the two exchanges.
        self.nse(("SAME", "Nse Same Ltd", "INE004A01010"))
        self.bse(("500005", "INE005A01010", "SAME", "BSE SAME LTD"))
        investment = self.holding("SAME", exchange=StockExchange.BSE)
        self.bse(("500005", "INE005A01010", "SAME", "BSE SAME LTD"))
        self.assertEqual(StockDetail.objects.get(pk=investment.pk).isin, "INE005A01010")

    def test_the_detail_view_reports_the_current_listed_name(self):
        self.nse(("NEWCO", "New Co Ltd", "INE001A01010"))
        investment = self.holding("NEWCO", isin="INE001A01010", name="Old Co")
        self.client.force_login(self.owner)
        body = self.client.get(f"/api/investments/{investment.pk}/").json()
        self.assertEqual(body["listed_name"], "New Co Ltd")
        self.assertEqual(Security.objects.filter(kind=SecurityKind.EQUITY).count(), 1)

    def test_a_broker_code_recorded_on_a_listing_is_translated_on_import(self):
        from types import SimpleNamespace

        from investments.importing import _fill_missing_isins

        Security.objects.create(
            symbol="SILVER1", kind=SecurityKind.ETF, exchange=StockExchange.NSE,
            isin="INF174KA1ZD3", bse_code="N1466", name="Kotak Silver ETF",
        )
        trades = [SimpleNamespace(symbol="N1466", isin=""), SimpleNamespace(symbol="UNKNOWN", isin="")]
        _fill_missing_isins(trades)
        self.assertEqual((trades[0].symbol, trades[0].isin), ("SILVER1", "INF174KA1ZD3"))
        self.assertEqual((trades[1].symbol, trades[1].isin), ("UNKNOWN", ""))


class RefreshFollowsTheMasterTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.owner = User.objects.create_user(username="owner", password="x")
        self.other = User.objects.create_user(username="other", email="other@x.test", password="x")
        Security.objects.create(
            symbol="NEWCO", kind=SecurityKind.EQUITY, exchange=StockExchange.NSE,
            isin="INE001A01010", name="New Co Ltd",
        )

    def holding(self, owner):
        investment = Investment.objects.create(
            owner=owner, category=Category.STOCK, name="Old Co", opened_on=date(2024, 1, 1)
        )
        StockDetail.objects.create(investment=investment, symbol="OLDCO", isin="INE001A01010")
        return investment

    def test_refresh_moves_the_callers_holdings_to_the_new_ticker_first(self):
        from unittest import mock

        from decimal import Decimal

        mine, theirs = self.holding(self.owner), self.holding(self.other)
        quote = {"price": Decimal("10"), "currency": "INR", "exchange": "NSI", "ticker": "NEWCO.NS"}
        self.client.force_login(self.owner)
        with mock.patch("investments.prices.fetch_quote", return_value=quote) as fetch:
            body = self.client.post("/api/investments/refresh-prices/").json()

        fetch.assert_called_once_with("NEWCO.NS")
        self.assertEqual(body["tickers_updated"], 1)
        self.assertFalse(body["stock_list_refreshing"])  # never from a test run
        self.assertEqual(StockDetail.objects.get(pk=mine.pk).symbol, "NEWCO")
        self.assertEqual(StockDetail.objects.get(pk=theirs.pk).symbol, "OLDCO")  # not in scope

    def test_a_stale_list_starts_one_background_refresh(self):
        import os
        import time
        from unittest import mock

        from django.test import override_settings

        from investments import securities

        stamp = self.tmp / "stamp"
        with override_settings(SECURITIES_AUTO_REFRESH=True), mock.patch.object(
            securities, "STAMP", stamp
        ), mock.patch.object(securities.threading, "Thread") as thread:
            self.assertTrue(securities.refresh_list_if_stale())  # never refreshed
            self.assertFalse(securities.refresh_list_if_stale())  # one already running
            securities._refreshing.release()

            securities.mark_refreshed()
            self.assertFalse(securities.refresh_list_if_stale())  # fresh
            old = time.time() - 2 * 86400
            os.utime(stamp, (old, old))
            self.assertTrue(securities.refresh_list_if_stale())
            securities._refreshing.release()
        self.assertEqual(thread.call_count, 2)

    def test_only_a_full_run_marks_the_list_current(self):
        from unittest import mock

        from investments import securities

        stamp = self.tmp / "stamp"
        path = self.tmp / "equity.csv"
        path.write_text(NSE_HEADER + "NEWCO,New Co Ltd,EQ,01-Jan-2020,10,1,INE001A01010,10\n")
        with mock.patch.object(securities, "STAMP", stamp):
            call_command("import_securities", only="equity", file=str(path), stdout=StringIO())
        self.assertFalse(stamp.exists())
