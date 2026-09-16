"""Importing a broker's tradebook.

The tests that matter here are the ones about not guessing: an unrecognised
file must ask rather than pick, a second upload of the same file must add
nothing, and a sale whose purchase is not in the file must be refused rather
than given an invented cost.
"""

import io
import json
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework import status

from accounts.models import Family, Role, User
from investments import brokers, importing, metrics
from investments.models import Category, Investment, Transaction, TransactionKind

from .test_api import BaseAPITestCase, PASSWORD

ZERODHA_HEADERS = [
    "symbol",
    "isin",
    "trade_date",
    "exchange",
    "segment",
    "series",
    "trade_type",
    "quantity",
    "price",
    "trade_id",
    "order_id",
]

UPSTOX_HEADERS = [
    "Company",
    "Scrip Code",
    "ISIN",
    "Exchange",
    "Segment",
    "Trade Date",
    "Trade Num",
    "Trade Time",
    "Side",
    "Quantity",
    "Price",
]


def zerodha_rows(rows):
    """A Kite tradebook: two title lines, then the table."""
    return [
        ["Tradebook for AB1234"],
        [],
        ZERODHA_HEADERS,
        *rows,
    ]


def csv_upload(rows, name="tradebook.csv"):
    buffer = io.StringIO()
    for row in rows:
        buffer.write(",".join(str(cell) for cell in row) + "\n")
    return SimpleUploadedFile(name, buffer.getvalue().encode("utf-8"), content_type="text/csv")


def xlsx_upload(rows, name="tradebook.xlsx", sheet_name="Trades"):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = sheet_name
    for row in rows:
        sheet.append(list(row))
    buffer = io.BytesIO()
    book.save(buffer)
    return SimpleUploadedFile(
        name,
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def zerodha_trade(symbol="INFY", isin="INE009A01021", when="2024-02-05", side="buy", qty=10, price="1500", trade_id="10001", segment="EQ"):
    return [symbol, isin, when, "NSE", segment, "EQ", side, qty, price, trade_id, "70001"]


def upstox_trade(symbol="TCS", when="05-02-2024", side="BUY", qty=5, price="3500", trade_num="55001"):
    return ["Tata Consultancy Services", symbol, "INE467B01029", "NSE", "EQ", when, trade_num, "10:31:02", side, qty, price]


class DetectionTests(BaseAPITestCase):
    """Whose file is this? Answered from the workbook, never the filename."""

    def detect(self, upload, **extra):
        self.login(self.alice)
        response = self.client.post(reverse("imports"), {"file": upload, **extra}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()

    def test_recognises_a_zerodha_tradebook_under_a_meaningless_filename(self):
        body = self.detect(csv_upload(zerodha_rows([zerodha_trade()]), name="download (3).csv"))
        detection = body["detections"][0]
        self.assertEqual(detection["broker"], "ZERODHA")
        self.assertEqual(detection["report"], "TRADEBOOK")
        self.assertFalse(detection["needs_choice"])
        self.assertGreaterEqual(detection["confidence"], 0.7)
        # Reported back in the file's own words, so the mapping can be checked.
        self.assertEqual(detection["columns"]["quantity"], "quantity")
        self.assertEqual(detection["columns"]["kind"], "trade_type")

    def test_recognises_an_upstox_workbook_by_its_columns(self):
        body = self.detect(xlsx_upload([UPSTOX_HEADERS, upstox_trade()], name="report.xlsx"))
        self.assertEqual(body["detections"][0]["broker"], "UPSTOX")
        self.assertEqual(body["detections"][0]["columns"]["symbol"], "Scrip Code")
        self.assertEqual(body["preview"]["totals"]["trades"], 1)

    def test_a_zerodha_file_named_upstox_is_still_a_zerodha_file(self):
        body = self.detect(csv_upload(zerodha_rows([zerodha_trade()]), name="upstox-tradebook.csv"))
        self.assertEqual(body["detections"][0]["broker"], "ZERODHA")

    def test_asks_rather_than_guesses_when_the_columns_are_unfamiliar(self):
        rows = [["Instrument", "Bought On", "Units", "Rate"], ["INFY", "2024-02-05", 10, 1500]]
        body = self.detect(csv_upload(rows))
        self.assertIsNone(body["detections"][0]["broker"])
        self.assertTrue(body["detections"][0]["needs_choice"])
        self.assertTrue(body["detections"][0]["reason"])
        self.assertNotIn("preview", body)  # nothing is parsed on a guess
        self.assertEqual(
            {choice["broker"] for choice in body["detections"][0]["choices"]}, {"ZERODHA", "UPSTOX"}
        )

    def test_the_user_can_name_the_broker_when_we_would_not(self):
        rows = [
            ["Symbol", "Trade Date", "Trade Type", "Quantity", "Price"],
            ["INFY", "2024-02-05", "buy", 10, 1500],
        ]
        unsure = self.detect(csv_upload(rows))
        self.assertTrue(unsure["detections"][0]["needs_choice"])

        told = self.detect(csv_upload(rows), broker="ZERODHA")
        self.assertEqual(told["detections"][0]["broker"], "ZERODHA")
        self.assertEqual(told["preview"]["totals"]["trades"], 1)

    def test_a_file_missing_a_required_column_is_not_that_report(self):
        # Every Zerodha heading it has is right; without a price it is still
        # not a tradebook, and no amount of other matches makes it one.
        headers = [h for h in ZERODHA_HEADERS if h != "price"]
        rows = [headers, ["INFY", "INE009A01021", "2024-02-05", "NSE", "EQ", "EQ", "buy", 10, "10001", "70001"]]
        body = self.detect(csv_upload(rows))
        self.assertIsNone(body["detections"][0]["broker"])
        self.assertIn("price", body["detections"][0]["reason"])


class PreviewTests(BaseAPITestCase):
    def preview(self, upload, **extra):
        self.login(self.alice)
        response = self.client.post(reverse("imports"), {"file": upload, **extra}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()

    def test_preview_writes_nothing(self):
        self.preview(csv_upload(zerodha_rows([zerodha_trade()])))
        self.assertEqual(Investment.objects.count(), 0)
        self.assertEqual(Transaction.objects.count(), 0)

    def test_preview_says_what_each_instrument_would_do(self):
        body = self.preview(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(qty=10, price="1500", trade_id="1"),
                        zerodha_trade(qty=5, price="1600", trade_id="2", when="2024-03-05"),
                        zerodha_trade(symbol="TCS", isin="INE467B01029", qty=2, price="3500", trade_id="3"),
                    ]
                )
            )
        )
        groups = {group["symbol"]: group for group in body["preview"]["groups"]}
        self.assertEqual(groups["INFY"]["action"], "CREATE")
        self.assertEqual(groups["INFY"]["new_trades"], 2)
        self.assertEqual(groups["INFY"]["units_in"], "15.000000")
        self.assertEqual(groups["INFY"]["invested"], "23000.00")
        self.assertEqual(body["preview"]["totals"]["new_holdings"], 2)
        self.assertEqual(body["preview"]["totals"]["trades"], 3)

    def test_non_equity_rows_are_skipped_with_a_reason(self):
        body = self.preview(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(trade_id="1"),
                        zerodha_trade(symbol="NIFTY24FEB22000CE", segment="FO", trade_id="2"),
                    ]
                )
            )
        )
        self.assertEqual(body["preview"]["totals"]["trades"], 1)
        problems = body["preview"]["row_problems"]
        self.assertEqual(len(problems), 1)
        self.assertIn("not an equity trade", problems[0]["reason"])

    def test_unreadable_rows_are_reported_rather_than_guessed_at(self):
        body = self.preview(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(trade_id="1"),
                        zerodha_trade(when="not a date", trade_id="2"),
                        zerodha_trade(side="transfer", trade_id="3"),
                        zerodha_trade(qty=0, trade_id="4"),
                    ]
                )
            )
        )
        self.assertEqual(body["preview"]["totals"]["trades"], 1)
        self.assertEqual(len(body["preview"]["row_problems"]), 3)

    def test_instruments_are_listed_in_order_with_the_blocked_one_last(self):
        body = self.preview(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(symbol="ZOMATO", isin="INE758T01015", trade_id="1"),
                        zerodha_trade(symbol="ASIANPAINT", isin="INE021A01026", trade_id="2"),
                        zerodha_trade(symbol="TCS", isin="INE467B01029", side="sell", trade_id="3"),
                    ]
                )
            )
        )
        self.assertEqual(
            [group["symbol"] for group in body["preview"]["groups"]],
            ["ASIANPAINT", "ZOMATO", "TCS"],
        )

    def test_a_sale_with_no_purchase_in_the_file_blocks_that_instrument(self):
        body = self.preview(
            csv_upload(zerodha_rows([zerodha_trade(side="sell", qty=10, trade_id="1")]))
        )
        group = body["preview"]["groups"][0]
        self.assertEqual(group["action"], "SKIP")
        self.assertIn("never bought", group["problem"])
        self.assertEqual(body["preview"]["totals"]["trades"], 0)
        self.assertEqual(body["preview"]["totals"]["blocked"], 1)


class CommitTests(BaseAPITestCase):
    def commit(self, upload, user=None, **extra):
        self.login(user or self.alice)
        response = self.client.post(
            reverse("imports"), {"file": upload, "confirm": "true", **extra}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()

    def test_creates_the_holding_and_its_trades(self):
        body = self.commit(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(qty=10, price="1500", trade_id="1", when="2024-02-05"),
                        zerodha_trade(qty=5, price="1700", trade_id="2", when="2024-03-05"),
                    ]
                )
            )
        )
        self.assertEqual(body["applied"]["holdings_created"], 1)
        self.assertEqual(body["applied"]["trades_added"], 2)

        investment = Investment.objects.get()
        self.assertEqual(investment.owner, self.alice)
        self.assertEqual(investment.category, Category.STOCK)
        self.assertEqual(investment.stock_detail.symbol, "INFY")
        self.assertEqual(investment.stock_detail.isin, "INE009A01021")
        # The position opens on its earliest purchase, not on the upload date.
        self.assertEqual(str(investment.opened_on), "2024-02-05")
        self.assertEqual(investment.transactions.count(), 2)
        refs = [txn.external_ref for txn in investment.transactions.all()]
        self.assertTrue(all(ref.startswith("ZERODHA:") for ref in refs))
        self.assertEqual(len(set(refs)), 2)

    def test_importing_the_same_file_twice_changes_nothing(self):
        rows = zerodha_rows([zerodha_trade(trade_id="1"), zerodha_trade(trade_id="2", when="2024-03-05")])
        self.commit(csv_upload(rows))
        again = self.commit(csv_upload(rows))

        self.assertEqual(again["applied"]["trades_added"], 0)
        self.assertEqual(again["applied"]["holdings_created"], 0)
        self.assertEqual(again["preview"]["totals"]["duplicates"], 2)
        self.assertEqual(Transaction.objects.count(), 2)

    def test_a_second_file_adds_to_the_holding_it_already_matches(self):
        self.commit(csv_upload(zerodha_rows([zerodha_trade(qty=10, trade_id="1")])))
        body = self.commit(
            csv_upload(zerodha_rows([zerodha_trade(qty=4, price="1800", trade_id="9", when="2024-06-05")]))
        )
        self.assertEqual(body["applied"]["holdings_created"], 0)
        self.assertEqual(body["applied"]["holdings_updated"], 1)
        self.assertEqual(Investment.objects.count(), 1)
        self.assertEqual(Investment.objects.get().transactions.count(), 2)

    def test_a_sale_books_the_same_fifo_gain_as_selling_by_hand(self):
        body = self.commit(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(qty=10, price="1000", trade_id="1", when="2024-02-05"),
                        zerodha_trade(qty=10, price="1200", trade_id="2", when="2024-03-05"),
                        zerodha_trade(qty=12, price="1500", trade_id="3", when="2024-06-05", side="sell"),
                    ]
                )
            )
        )
        self.assertEqual(body["applied"]["trades_added"], 3)
        sale = Transaction.objects.get(kind=TransactionKind.SELL)
        # FIFO: 10 units at 1000 + 2 at 1200 = 12400 of cost against 18000.
        self.assertEqual(sale.cost_basis, Decimal("12400.00"))
        self.assertEqual(sale.realized_gain, Decimal("5600.00"))
        self.assertEqual(sale.amount, Decimal("18000.00"))

    def test_selling_out_completely_closes_the_position(self):
        self.commit(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(qty=10, price="1000", trade_id="1", when="2024-02-05"),
                        zerodha_trade(qty=10, price="1500", trade_id="2", when="2024-06-05", side="sell"),
                    ]
                )
            )
        )
        investment = Investment.objects.get()
        self.assertEqual(investment.status, "SOLD")
        self.assertEqual(str(investment.closed_on), "2024-06-05")

    def test_a_blocked_instrument_writes_nothing_while_the_rest_imports(self):
        body = self.commit(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(symbol="INFY", trade_id="1"),
                        zerodha_trade(symbol="TCS", isin="INE467B01029", side="sell", trade_id="2"),
                    ]
                )
            )
        )
        self.assertEqual(body["applied"]["trades_added"], 1)
        self.assertEqual([item.stock_detail.symbol for item in Investment.objects.all()], ["INFY"])

    def test_one_trade_number_across_two_scrips_is_two_trades(self):
        """A real Upstox export reuses the trade number.

        Bonus rows are all numbered "BONUS", across every scrip, so keying on
        the number alone drops every bonus issue but the first.
        """
        # No ISIN column, so these are two scrips rather than one - the fixture
        # carries a single hard-coded ISIN on every row.
        keep = [column for column in UPSTOX_HEADERS if column != "ISIN"]
        rows = [keep]
        for trade in (
            upstox_trade(symbol="TCS", qty=5, price="0", trade_num="BONUS"),
            upstox_trade(symbol="INFY", qty=7, price="0", trade_num="BONUS"),
        ):
            rows.append(
                [value for index, value in enumerate(trade) if UPSTOX_HEADERS[index] != "ISIN"]
            )
        body = self.commit(xlsx_upload(rows))

        self.assertEqual(body["applied"]["trades_added"], 2)
        self.assertEqual(body["applied"]["holdings_created"], 2)
        # A bonus issue is a nil-cost lot, which is exactly what it is worth.
        self.assertEqual(
            sorted(t.amount for t in Transaction.objects.all()), [Decimal("0"), Decimal("0")]
        )
        # ...and it is still idempotent.
        self.assertEqual(self.commit(xlsx_upload(rows))["applied"]["trades_added"], 0)

    def test_a_split_posted_as_a_sell_and_rebuy_becomes_one_split(self):
        """The three rows a 1:10 split is written as are one purchase and a split.

        Booked literally they are a disposal of the whole position: fictitious
        gains against whichever lots FIFO reaches, and a holding period that
        restarts on the split date.
        """
        rows = [UPSTOX_HEADERS]
        rows.append(upstox_trade(qty=84, price="239.90", when="05-02-2026", trade_num="600655282"))
        rows.append(
            upstox_trade(qty=84, price="239.90", when="27-02-2026", side="SELL", trade_num="600655282")
        )
        rows.append(upstox_trade(qty=840, price="23.99", when="27-02-2026", trade_num="600655282"))
        body = self.commit(xlsx_upload(rows))

        self.assertEqual(body["applied"]["trades_added"], 1)
        self.assertEqual(body["applied"]["splits_added"], 1)

        investment = Investment.objects.get()
        kinds = sorted(t.kind for t in investment.transactions.all())
        self.assertEqual(kinds, ["BUY", "SPLIT"])

        split = investment.transactions.get(kind="SPLIT")
        self.assertEqual(split.ratio, Decimal("10.000000"))
        self.assertEqual(split.amount, Decimal("0"))

        # 840 units, the money that was actually paid, and nothing disposed of.
        state = metrics.walk_ledger(list(investment.transactions.all()))
        self.assertEqual(state["units_held"], Decimal("840"))
        self.assertEqual(state["cost_basis_held"], Decimal("20151.60"))
        self.assertEqual(state["total_proceeds"], Decimal("0"))
        self.assertEqual(state["realized_gain"], Decimal("0"))

        # The units are still held from the day they were bought, not the split.
        lots = metrics.build_lots(list(investment.transactions.all()))["lots"]
        self.assertEqual([lot["txn"].txn_date.isoformat() for lot in lots], ["2026-02-05"])

        # ...and it is still idempotent.
        again = self.commit(xlsx_upload(rows))["applied"]
        self.assertEqual((again["trades_added"], again["splits_added"]), (0, 0))
        self.assertEqual(investment.transactions.count(), 2)

    def test_two_partial_fills_at_one_price_are_two_trades(self):
        # A real Upstox export leaves Trade Num blank on some rows; two fills of
        # one order then look identical, and treating the second as a duplicate
        # would quietly lose the units.
        rows = [UPSTOX_HEADERS]
        rows.append(upstox_trade(qty=5, price="3500", trade_num=""))
        rows.append(upstox_trade(qty=5, price="3500", trade_num=""))
        body = self.commit(xlsx_upload(rows))

        self.assertEqual(body["applied"]["trades_added"], 2)
        self.assertEqual(Investment.objects.get().transactions.count(), 2)

        # ...but the same file uploaded again is still the same two trades.
        again = self.commit(xlsx_upload(rows))
        self.assertEqual(again["applied"]["trades_added"], 0)
        self.assertEqual(again["preview"]["totals"]["duplicates"], 2)

    def test_more_instruments_than_the_preview_lists_are_still_all_imported(self):
        """The list is capped so the page stays readable. The import is not."""
        extra = 3
        count = importing.MAX_GROUPS + extra
        body = self.commit(
            csv_upload(
                zerodha_rows(
                    [
                        zerodha_trade(
                            symbol=f"SYM{index:04d}",
                            isin=f"INE{index:04d}A0102",
                            trade_id=str(index),
                        )
                        for index in range(count)
                    ]
                )
            )
        )
        preview = body["preview"]
        self.assertEqual(len(preview["groups"]), importing.MAX_GROUPS)
        self.assertEqual(preview["not_shown"], extra)
        # Every total counts the whole file, and every holding is written.
        self.assertEqual(preview["totals"]["instruments"], count)
        self.assertEqual(preview["totals"]["trades"], count)
        self.assertEqual(body["applied"]["holdings_created"], count)
        self.assertEqual(Investment.objects.count(), count)

    def test_several_files_reconcile_as_one_batch(self):
        """A year exported a quarter at a time is still one ledger.

        The sale lives in the second file and the shares it sells in the first;
        read one file at a time it would be refused for a missing cost.
        """
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"),
            {
                "file": [
                    csv_upload(
                        zerodha_rows([zerodha_trade(qty=10, price="1000", trade_id="1", when="2024-02-05")]),
                        name="q1.csv",
                    ),
                    csv_upload(
                        zerodha_rows(
                            [zerodha_trade(qty=10, price="1500", trade_id="2", when="2024-06-05", side="sell")]
                        ),
                        name="q2.csv",
                    ),
                ],
                "confirm": "true",
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        body = response.json()

        self.assertEqual([item["file"] for item in body["detections"]], ["q1.csv", "q2.csv"])
        self.assertEqual(body["applied"]["trades_added"], 2)
        self.assertEqual(body["applied"]["holdings_created"], 1)
        # Both files feed one instrument, and the preview says which.
        self.assertEqual(body["preview"]["groups"][0]["sources"], ["q1.csv", "q2.csv"])

        sale = Transaction.objects.get(kind=TransactionKind.SELL)
        self.assertEqual(sale.cost_basis, Decimal("10000.00"))
        self.assertEqual(sale.realized_gain, Decimal("5000.00"))
        self.assertIn("q2.csv", sale.notes)

    def test_one_unreadable_file_holds_up_the_whole_batch(self):
        """Half a preview would be read as the whole of it."""
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"),
            {
                "file": [
                    csv_upload(zerodha_rows([zerodha_trade()]), name="good.csv"),
                    csv_upload([["Instrument", "Bought On", "Units", "Rate"], ["INFY", "2024-02-05", 10, 1500]], name="mystery.csv"),
                ],
                "confirm": "true",
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        body = response.json()
        self.assertTrue(body["detections"][1]["needs_choice"])
        self.assertNotIn("preview", body)
        self.assertEqual(Investment.objects.count(), 0)

    def test_an_upstox_workbook_imports_the_same_way(self):
        body = self.commit(xlsx_upload([UPSTOX_HEADERS, upstox_trade(qty=5, price="3500")]))
        self.assertEqual(body["detections"][0]["broker"], "UPSTOX")
        investment = Investment.objects.get()
        self.assertEqual(investment.name, "Tata Consultancy Services")
        self.assertEqual(investment.stock_detail.symbol, "TCS")
        self.assertTrue(investment.transactions.get().external_ref.startswith("UPSTOX:55001:"))
        # dd-mm-yyyy, as Indian brokers write it.
        self.assertEqual(str(investment.transactions.get().txn_date), "2024-02-05")


class MatchingTests(BaseAPITestCase):
    """Which holding a trade belongs to."""

    def commit(self, upload):
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"), {"file": upload, "confirm": "true"}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()

    def test_an_export_without_isins_still_matches_one_company(self):
        # Upstox carries no ISIN column, so the security master supplies it -
        # otherwise NSE and BSE rows for one company become two holdings.
        from investments.models import Security, SecurityKind

        Security.objects.create(
            symbol="TCS", name="Tata Consultancy Services", isin="INE467B01029", exchange="NSE"
        )
        Security.objects.create(
            symbol="532540", name="Tata Consultancy Services", isin="INE467B01029", exchange="BSE"
        )
        headers = [column for column in UPSTOX_HEADERS if column != "ISIN"]
        rows = [headers]
        for trade in (
            upstox_trade(symbol="TCS", qty=5, trade_num="1"),
            upstox_trade(symbol="532540", qty=3, trade_num="2"),
        ):
            rows.append([value for index, value in enumerate(trade) if UPSTOX_HEADERS[index] != "ISIN"])

        body = self.commit(xlsx_upload(rows))
        self.assertEqual(body["applied"]["holdings_created"], 1)
        self.assertEqual(Investment.objects.get().transactions.count(), 2)

    def test_a_trade_joins_a_holding_that_was_entered_by_hand(self):
        existing = self.create_investment(self.alice)  # Infosys, symbol INFY
        body = self.commit(
            csv_upload(zerodha_rows([zerodha_trade(symbol="INFY", when="2024-06-05", trade_id="9")]))
        )
        self.assertEqual(body["applied"]["holdings_created"], 0)
        self.assertEqual(body["applied"]["updated"][0]["id"], existing["id"])


class ImportScopeTests(BaseAPITestCase):
    """Whose books the trades land in is an authorisation question."""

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

    def post(self, user, **extra):
        self.login(user)
        return self.client.post(
            reverse("imports"),
            {"file": csv_upload(zerodha_rows([zerodha_trade()])), "confirm": "true", **extra},
            format="multipart",
        )

    def test_a_member_naming_another_owner_still_imports_into_their_own_books(self):
        response = self.post(self.member, owner=self.outsider.id)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(Investment.objects.get().owner, self.member)

    def test_a_family_admin_may_import_for_their_own_member(self):
        response = self.post(self.family_admin, owner=self.member.id)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        self.assertEqual(Investment.objects.get().owner, self.member)

    def test_a_family_admin_may_not_import_into_another_family(self):
        response = self.post(self.family_admin, owner=self.outsider.id)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Investment.objects.count(), 0)

    def test_anonymous_callers_are_turned_away(self):
        self.client.force_authenticate(user=None)
        response = self.client.post(
            reverse("imports"),
            {"file": csv_upload(zerodha_rows([zerodha_trade()]))},
            format="multipart",
        )
        self.assertIn(response.status_code, {401, 403})


class FileTests(BaseAPITestCase):
    def post(self, upload):
        self.login(self.alice)
        return self.client.post(reverse("imports"), {"file": upload}, format="multipart")

    def test_a_missing_file_is_a_field_error(self):
        self.login(self.alice)
        response = self.client.post(reverse("imports"), {}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", response.json()["errors"])

    def test_an_empty_file_says_so(self):
        response = self.post(SimpleUploadedFile("empty.csv", b"", content_type="text/csv"))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_something_that_is_not_a_spreadsheet_says_so(self):
        response = self.post(
            SimpleUploadedFile("holiday.png", b"PK\x03\x04not-a-workbook", content_type="image/png")
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ParserUnitTests(BaseAPITestCase):
    """The parser on its own, where the edge cases are cheapest to state."""

    def parse(self, rows):
        sheets = [brokers.Sheet(name="", rows=rows)]
        detection = brokers.detect(sheets)
        return brokers.parse(sheets, detection)

    def test_numbers_survive_indian_grouping_and_currency_marks(self):
        trades, problems = self.parse(zerodha_rows([zerodha_trade(qty="1,000", price="1,234.50")]))
        self.assertEqual(problems, [])
        self.assertEqual(trades[0].quantity, Decimal("1000"))
        self.assertEqual(trades[0].price_per_unit, Decimal("1234.50"))

    def test_a_trade_dated_tomorrow_is_refused(self):
        from datetime import date, timedelta

        tomorrow = (date.today() + timedelta(days=1)).isoformat()
        trades, problems = self.parse(zerodha_rows([zerodha_trade(when=tomorrow)]))
        self.assertEqual(trades, [])
        self.assertIn("future", problems[0]["reason"])

    def test_rows_are_grouped_by_isin_not_by_ticker(self):
        # A renamed ticker, same company: one holding, not two.
        trades, _ = self.parse(
            zerodha_rows(
                [
                    zerodha_trade(symbol="MINDTREE", trade_id="1"),
                    zerodha_trade(symbol="LTIM", trade_id="2"),
                ]
            )
        )
        self.assertEqual(len({trade.key for trade in trades}), 1)


class InstrumentIdentityTests(BaseAPITestCase):
    """What counts as "the same share" across exchanges, brokers and eras.

    All three of these produced duplicate holdings - and then refused the half
    holding the sales for having no purchases - on a real set of nine tradebooks.
    """

    def upstox_rows(self, trades):
        """An Upstox workbook with no ISIN column at all, as they really come."""
        keep = [column for column in UPSTOX_HEADERS if column != "ISIN"]
        rows = [keep]
        for trade in trades:
            rows.append(
                [value for index, value in enumerate(trade) if UPSTOX_HEADERS[index] != "ISIN"]
            )
        return rows

    def preview(self, upload, **extra):
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"), {"file": upload, **extra}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()["preview"]

    def listed(self, **overrides):
        from investments.models import Security

        values = {
            "symbol": "YESBANK",
            "name": "Yes Bank Ltd.",
            "isin": "INE528G01035",
            "exchange": "NSE",
            "bse_code": "532648",
        }
        return Security.objects.create(**{**values, **overrides})

    def test_a_scrip_code_becomes_the_ticker_and_the_isin(self):
        # Upstox writes the BSE scrip code where a ticker belongs. A number
        # quotes no price, so the holding would sit at cost for ever.
        self.listed()
        rows = self.upstox_rows([upstox_trade(symbol="532648", qty=10, trade_num="1")])
        preview = self.preview(xlsx_upload(rows))
        group = preview["groups"][0]
        self.assertEqual(group["symbol"], "YESBANK")
        self.assertEqual(group["isin"], "INE528G01035")
        self.assertFalse(group["problem"])
        self.assertFalse(group["note"])

    def test_buying_on_one_exchange_and_selling_on_the_other_is_one_holding(self):
        # One demat account holds one pile of shares. Keying on the exchange
        # split it in two and then blocked the half with the sales.
        rows = self.upstox_rows(
            [
                upstox_trade(symbol="NOTLISTED", side="BUY", qty=10, trade_num="1"),
                upstox_trade(symbol="NOTLISTED", side="SELL", qty=4, trade_num="2", when="06-02-2024"),
            ]
        )
        exchange = rows[0].index("Exchange")
        rows[1][exchange] = "NSE"
        rows[2][exchange] = "BSE"
        preview = self.preview(xlsx_upload(rows))
        self.assertEqual(preview["totals"]["instruments"], 1)
        self.assertEqual(preview["totals"]["blocked"], 0)
        self.assertEqual(preview["totals"]["trades"], 2)

    def test_an_upstox_code_and_a_zerodha_ticker_are_the_same_share(self):
        # The purchase is in the Upstox file under a number, the sale is in the
        # Zerodha file under a ticker. Planned as one batch they must meet.
        self.listed()
        upstox = xlsx_upload(
            self.upstox_rows([upstox_trade(symbol="532648", side="BUY", qty=10, trade_num="1")]),
            name="upstox.xlsx",
        )
        zerodha = csv_upload(
            zerodha_rows(
                [
                    zerodha_trade(
                        symbol="YESBANK",
                        isin="INE528G01035",
                        side="sell",
                        qty=4,
                        when="2024-03-05",
                        trade_id="2",
                    )
                ]
            ),
            name="zerodha.csv",
        )
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"), {"file": [upstox, zerodha]}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        preview = response.json()["preview"]
        self.assertEqual(preview["totals"]["instruments"], 1)
        self.assertEqual(preview["totals"]["blocked"], 0)
        self.assertEqual(preview["totals"]["trades"], 2)

    def test_a_code_we_cannot_identify_still_imports_and_says_so(self):
        # Delisted, debt and SME scrips are absent from BSE's active list. The
        # trades are still good; only the ticker is unknown.
        rows = self.upstox_rows([upstox_trade(symbol="751003", qty=10, trade_num="1")])
        preview = self.preview(xlsx_upload(rows))
        group = preview["groups"][0]
        self.assertEqual(group["symbol"], "751003")
        self.assertFalse(group["problem"])
        self.assertEqual(preview["totals"]["trades"], 1)
        self.assertIn("not a ticker", group["note"])

    def test_re_uploading_after_translation_adds_nothing(self):
        # The trade reference is built from the raw row, before the symbol is
        # rewritten - so a file imported once stays imported once.
        self.listed()
        rows = self.upstox_rows([upstox_trade(symbol="532648", qty=10, trade_num="1")])
        self.login(self.alice)
        first = self.client.post(
            reverse("imports"),
            {"file": xlsx_upload(rows), "confirm": "true"},
            format="multipart",
        )
        self.assertEqual(first.status_code, status.HTTP_200_OK, first.json())
        self.assertEqual(first.json()["applied"]["trades_added"], 1)

        again = self.client.post(
            reverse("imports"),
            {"file": xlsx_upload(rows), "confirm": "true"},
            format="multipart",
        )
        self.assertEqual(again.status_code, status.HTTP_200_OK, again.json())
        self.assertEqual(again.json()["applied"]["trades_added"], 0)
        self.assertEqual(again.json()["preview"]["totals"]["duplicates"], 1)
        self.assertEqual(Investment.objects.count(), 1)


class CorporateActionTests(BaseAPITestCase):
    """Splits, bonus issues, and units a tradebook cannot account for."""

    def commit(self, upload, **extra):
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"), {"file": upload, "confirm": "true", **extra}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()

    def preview(self, upload, **extra):
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"), {"file": upload, **extra}, format="multipart"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()["preview"]

    def test_a_sale_after_a_split_draws_on_the_multiplied_units(self):
        # Buy 10, split 1:10, sell 50 of the 100. The cost of those 50 is the
        # post-split cost - a tenth of what each share originally cost.
        rows = [ZERODHA_HEADERS]
        rows.append(zerodha_trade(when="2024-01-05", qty=10, price="1000", trade_id="1"))
        rows.append(zerodha_trade(when="2024-06-05", qty=10, price="1000", side="sell", trade_id="2"))
        rows.append(zerodha_trade(when="2024-06-05", qty=100, price="100", trade_id="3"))
        rows.append(zerodha_trade(when="2024-09-05", qty=50, price="250", side="sell", trade_id="4"))
        body = self.commit(csv_upload(rows))

        self.assertEqual(body["applied"]["splits_added"], 1)
        investment = Investment.objects.get()
        sale = investment.transactions.get(kind="SELL")
        # 50 units at a post-split cost of 100 each.
        self.assertEqual(sale.cost_basis, Decimal("5000.00"))
        self.assertEqual(sale.realized_gain, Decimal("7500.00"))
        # The units that left were held from January, not from the split.
        lots = metrics.build_lots(list(investment.transactions.all()))["lots"]
        self.assertEqual(lots[0]["txn"].txn_date.isoformat(), "2024-01-05")

    def test_a_bonus_issue_is_a_nil_cost_lot(self):
        # Bonus shares cost nothing to acquire, so a zero-priced buy is exactly
        # right - and must not be mistaken for a split.
        rows = [ZERODHA_HEADERS]
        rows.append(zerodha_trade(when="2024-01-05", qty=10, price="1000", trade_id="1"))
        rows.append(zerodha_trade(when="2024-06-05", qty=10, price="0", trade_id="BONUS"))
        body = self.commit(csv_upload(rows))

        self.assertEqual(body["applied"]["trades_added"], 2)
        self.assertEqual(body["applied"]["splits_added"], 0)
        state = metrics.walk_ledger(list(Investment.objects.get().transactions.all()))
        self.assertEqual(state["units_held"], Decimal("20"))
        self.assertEqual(state["cost_basis_held"], Decimal("10000.00"))

    def test_an_ordinary_round_trip_is_not_read_as_a_split(self):
        # Sold the lot and bought the same number back the same day: same units,
        # so nothing was split.
        rows = [ZERODHA_HEADERS]
        rows.append(zerodha_trade(when="2024-01-05", qty=10, price="1000", trade_id="1"))
        rows.append(zerodha_trade(when="2024-06-05", qty=10, price="1200", side="sell", trade_id="2"))
        rows.append(zerodha_trade(when="2024-06-05", qty=10, price="1200", trade_id="3"))
        body = self.commit(csv_upload(rows))
        self.assertEqual(body["applied"]["splits_added"], 0)
        self.assertEqual(body["applied"]["trades_added"], 3)

    def test_a_demerged_holding_is_refused_until_its_cost_is_given(self):
        # Shares from a demerger arrive with no trade behind them, so the file
        # sells something it never bought.
        upload = csv_upload(
            zerodha_rows(
                [zerodha_trade(symbol="TATAMOTORS", isin="INE155A01022", side="sell", qty=20, trade_id="1")]
            )
        )
        preview = self.preview(upload)
        self.assertEqual(preview["totals"]["blocked"], 1)
        self.assertIn("demerger", preview["groups"][0]["problem"])

    def test_an_opening_purchase_unblocks_it_and_books_the_stated_cost(self):
        rows = zerodha_rows(
            [zerodha_trade(symbol="TATAMOTORS", isin="INE155A01022", side="sell", qty=20,
                           price="900", when="2024-06-05", trade_id="1")]
        )
        openings = json.dumps(
            [{"isin": "INE155A01022", "symbol": "TATAMOTORS",
              "txn_date": "2023-01-10", "quantity": "20", "price_per_unit": "400"}]
        )
        preview = self.preview(csv_upload(rows), openings=openings)
        self.assertEqual(preview["totals"]["blocked"], 0)

        body = self.commit(csv_upload(rows), openings=openings)
        investment = Investment.objects.get()
        sale = investment.transactions.get(kind="SELL")
        self.assertEqual(sale.cost_basis, Decimal("8000.00"))
        self.assertEqual(sale.realized_gain, Decimal("10000.00"))
        # The stated purchase is the position's opening date.
        self.assertEqual(investment.opened_on.isoformat(), "2023-01-10")

    def test_an_opening_purchase_is_validated_not_trusted(self):
        rows = zerodha_rows([zerodha_trade(side="sell", qty=20, trade_id="1")])
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"),
            {"file": csv_upload(rows),
             "openings": json.dumps([{"symbol": "INFY", "txn_date": "2023-01-10",
                                      "quantity": "0", "price_per_unit": "400"}])},
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class ImportDemergerTests(BaseAPITestCase):
    """Resolving a blocked instrument by saying where its shares came from.

    This is the Jasch shape out of the user's own tradebooks: a parent bought
    and part-sold, then a child sold that nothing ever bought.
    """

    ROWS = [
        zerodha_trade(symbol="JASCH", isin="INE00PP01015", when="2023-09-08",
                      qty=59, price="238.85", trade_id="1"),
        zerodha_trade(symbol="JASCH", isin="INE00PP01015", when="2023-09-22",
                      side="sell", qty=15, price="316", trade_id="2"),
        zerodha_trade(symbol="JASCHGT", isin="INE00QQ01013", when="2024-02-19",
                      side="sell", qty=17, price="507.85", trade_id="3"),
    ]

    def post(self, confirm=False, demergers=None):
        self.login(self.alice)
        body = {"file": csv_upload(zerodha_rows(self.ROWS))}
        if confirm:
            body["confirm"] = "true"
        if demergers is not None:
            body["demergers"] = json.dumps(demergers)
        response = self.client.post(reverse("imports"), body, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.json())
        return response.json()

    def instruction(self, **overrides):
        return [{
            "child_symbol": "JASCHGT", "child_isin": "INE00QQ01013",
            "parent_symbol": "JASCH", "parent_isin": "INE00PP01015",
            "txn_date": "2024-02-15", "units": "44", "cost_percent": "20",
            **overrides,
        }]

    def test_without_it_the_child_is_blocked(self):
        totals = self.post()["preview"]["totals"]
        self.assertEqual(totals["blocked"], 1)

    def test_naming_the_parent_unblocks_the_child(self):
        preview = self.post(demergers=self.instruction())["preview"]
        self.assertEqual(preview["totals"]["blocked"], 0)
        self.assertEqual(preview["totals"]["demergers"], 1)
        parent = next(g for g in preview["groups"] if g["symbol"] == "JASCH")
        self.assertEqual(parent["demerger"]["cost_percent"], "20.0000")

    def test_the_cost_is_divided_and_the_dates_inherited(self):
        self.post(confirm=True, demergers=self.instruction())

        parent = Investment.objects.get(stock_detail__symbol="JASCH")
        child = Investment.objects.get(stock_detail__symbol="JASCHGT")

        # 59 at 238.85 = 14,092.15; 44 held after the September sale.
        parent_cost = metrics.walk_ledger(list(parent.transactions.all()))["cost_basis_held"]
        child_cost = metrics.walk_ledger(list(child.transactions.all()))["cost_basis_held"]
        # 44 units were held when the demerger happened; the child has since
        # sold 17 of its parcels, so that cost sits in the sale, not the holding.
        sold = child.transactions.get(kind="SELL").cost_basis
        self.assertEqual(
            metrics.money(parent_cost + child_cost + sold),
            metrics.money(Decimal("44") * Decimal("238.85")),
        )

        # The child's units were acquired with the parent's, not on the demerger.
        lots = metrics.build_lots(list(child.transactions.all()))["lots"]
        self.assertEqual({lot["txn"].txn_date.isoformat() for lot in lots}, {"2023-09-08"})

        # The September sale, booked before the demerger, is untouched.
        september = parent.transactions.get(kind="SELL", txn_date="2023-09-22")
        self.assertEqual(september.cost_basis, Decimal("3582.75"))  # 15 x 238.85

    def test_re_uploading_with_the_same_demerger_adds_nothing(self):
        first = self.post(confirm=True, demergers=self.instruction())["applied"]
        self.assertEqual(first["demergers_added"], 1)
        again = self.post(confirm=True, demergers=self.instruction())["applied"]
        self.assertEqual((again["trades_added"], again["demergers_added"]), (0, 0))
        self.assertEqual(Investment.objects.count(), 2)

    def test_a_demerger_naming_a_holding_that_is_not_there_changes_nothing(self):
        totals = self.post(demergers=self.instruction(parent_symbol="NOSUCH", parent_isin=""))
        self.assertEqual(totals["preview"]["totals"]["blocked"], 1)
        self.assertEqual(totals["preview"]["totals"]["demergers"], 0)

    def test_the_share_of_cost_is_validated(self):
        self.login(self.alice)
        response = self.client.post(
            reverse("imports"),
            {"file": csv_upload(zerodha_rows(self.ROWS)),
             "demergers": json.dumps(self.instruction(cost_percent="140"))},
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
