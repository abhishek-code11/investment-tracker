"""The arithmetic, checked against known answers and against itself.

Two kinds of test here. The first is known answers: a figure worked out by hand
that the code must reproduce exactly. The second is invariants - relationships
that have to hold whatever the inputs, because a portfolio where the parts do
not add up to the whole is worse than one that is merely wrong.
"""

from datetime import date
from decimal import Decimal as D

from django.test import SimpleTestCase, TestCase

from accounts.models import User
from investments import churn, metrics, reports
from investments.models import (
    Category,
    FixedDepositDetail,
    Investment,
    PayoutFrequency,
    StockDetail,
    Transaction,
    TransactionKind,
    Valuation,
    ValuationSource,
)
from investments.serializers import FixedDepositDetailSerializer, transaction_amount

PASSWORD = "correct-horse-battery"


class RoundingTests(SimpleTestCase):
    """Paise are the unit. Nothing may round in a direction of its own."""

    def test_money_rounds_half_away_from_zero(self):
        self.assertEqual(metrics.money(D("10.005")), D("10.01"))
        self.assertEqual(metrics.money(D("-10.005")), D("-10.01"))
        self.assertEqual(metrics.money(D("10.004")), D("10.00"))

    def test_money_of_nothing_is_zero_not_an_error(self):
        self.assertEqual(metrics.money(None), D("0.00"))
        self.assertEqual(metrics.money(0), D("0.00"))
        self.assertEqual(metrics.money(D("0.00")), D("0.00"))

    def test_quantity_rounds_to_the_column_precision(self):
        self.assertEqual(metrics.qty(D("1.00000049")), D("1.000000"))
        self.assertEqual(metrics.qty(D("1.0000005")), D("1.000001"))

    def test_percent_of_nothing_is_unknown_not_zero(self):
        # A missing denominator must never render as a confident 0%.
        self.assertIsNone(metrics._pct(D("5"), D("0")))
        self.assertIsNone(metrics._pct(D("5"), None))
        self.assertEqual(metrics._pct(D("50"), D("200")), D("25.00"))

    def test_a_quantity_in_a_sentence_never_reads_as_scientific_notation(self):
        self.assertEqual(metrics.units_text(D("10.000000")), "10")
        self.assertEqual(metrics.units_text(D("10.500000")), "10.5")

    def test_rounding_survives_a_figure_no_portfolio_could_reach(self):
        """A nonsense row must look absurd, not 500 every list it appears on."""
        self.assertEqual(len(str(metrics.money(D("1e40"))).split(".")[0]), 41)


class HoldingPeriodTests(SimpleTestCase):
    def test_known_day_counts(self):
        self.assertEqual(
            metrics.holding_period(date(2024, 1, 1), date(2024, 12, 31))["days"], 365
        )
        # 2024 is a leap year, so a calendar year is 366 days.
        self.assertEqual(metrics.holding_period(date(2024, 1, 1), date(2025, 1, 1))["days"], 366)

    def test_a_future_start_reads_as_nothing_held_not_negative(self):
        self.assertEqual(metrics.holding_period(date(2025, 1, 1), date(2024, 1, 1))["days"], 0)

    def test_labels(self):
        self.assertEqual(metrics.holding_period(date(2024, 1, 1), date(2024, 1, 1))["label"], "0 days")
        self.assertEqual(metrics.holding_period(date(2024, 1, 1), date(2024, 1, 2))["label"], "1 day")
        self.assertEqual(
            metrics.holding_period(date(2024, 1, 1), date(2024, 12, 31))["label"], "1 year"
        )


class CostBasisTests(SimpleTestCase):
    """FIFO, with charges inside the cost of the units they were paid on."""

    def lots(self):
        def buy(day, quantity, price, charges, tid):
            txn = Transaction(
                kind="BUY", txn_date=day, quantity=D(quantity), price_per_unit=D(price),
                charges=D(charges),
                amount=metrics.money(D(quantity) * D(price) + D(charges)),
            )
            txn.id = tid
            return txn

        return [
            buy(date(2024, 1, 1), "10", "100", "10", 1),   # 1010 -> 101.00/unit
            buy(date(2024, 6, 1), "10", "200", "20", 2),   # 2020 -> 202.00/unit
        ]

    def test_charges_are_part_of_the_cost_of_a_lot(self):
        built = metrics.build_lots(self.lots())["lots"]
        self.assertEqual(built[0]["cost_per_unit"], D("101"))
        self.assertEqual(built[1]["cost_per_unit"], D("202"))

    def test_fifo_takes_the_oldest_units_first(self):
        # 15 units = all 10 of the first lot (1010) + 5 of the second (1010).
        booked = metrics.realise(self.lots(), D("15"), D("300"))
        self.assertEqual(booked["cost_basis"], D("2020.00"))
        self.assertEqual(booked["amount"], D("4500.00"))
        self.assertEqual(booked["realized_gain"], D("2480.00"))

    def test_a_named_lot_is_sold_out_of_instead(self):
        booked = metrics.realise(self.lots(), D("10"), D("300"), lot_id=2)
        self.assertEqual(booked["cost_basis"], D("2020.00"))

    def test_gain_is_always_exactly_proceeds_less_cost(self):
        booked = metrics.realise(self.lots(), D("7.5"), D("311.11"), D("13.13"))
        self.assertEqual(booked["realized_gain"], booked["amount"] - booked["cost_basis"])

    def test_selling_in_pieces_costs_the_same_as_selling_at_once(self):
        one_go = metrics.realise(self.lots(), D("20"), D("300"))

        history, piecewise = [], D("0")
        for index, quantity in enumerate(["7", "6", "7"], start=10):
            booked = metrics.realise(self.lots() + history, D(quantity), D("300"))
            piecewise += booked["cost_basis"]
            sale = Transaction(
                kind="SELL", txn_date=date(2024, 7, index), quantity=D(quantity),
                price_per_unit=D("300"), charges=D("0"), amount=booked["amount"],
                cost_basis=booked["cost_basis"], realized_gain=booked["realized_gain"],
            )
            sale.id = index
            history.append(sale)

        self.assertEqual(piecewise, one_go["cost_basis"])


class FixedDepositTests(SimpleTestCase):
    def test_cumulative_compounds_at_the_stated_frequency(self):
        detail = FixedDepositDetail(
            institution="X", interest_rate=D("7.1"), start_date=date(2024, 1, 1),
            maturity_date=date(2029, 1, 1), payout_frequency=PayoutFrequency.CUMULATIVE,
            compounding_per_year=4,
        )
        projection = metrics.fixed_deposit_projection(detail, D("200000"), date(2029, 1, 1))
        years = D((date(2029, 1, 1) - date(2024, 1, 1)).days) / D("365")
        expected = D("200000") * (1 + D("7.1") / 100 / 4) ** (4 * years)

        self.assertEqual(projection["maturity_amount"], metrics.money(expected))
        self.assertEqual(
            projection["expected_interest"], metrics.money(expected) - D("200000.00")
        )
        self.assertTrue(projection["is_matured"])

    def test_a_payout_deposit_earns_simple_interest_and_stays_at_par(self):
        detail = FixedDepositDetail(
            institution="X", interest_rate=D("7"), start_date=date(2024, 1, 1),
            maturity_date=date(2025, 1, 1), payout_frequency=PayoutFrequency.MONTHLY,
            compounding_per_year=4,
        )
        projection = metrics.fixed_deposit_projection(detail, D("100000"), date(2025, 1, 1))
        years = D("366") / D("365")

        self.assertEqual(
            projection["expected_interest"], metrics.money(D("100000") * D("0.07") * years)
        )
        # The interest was paid out as cash; the deposit itself did not grow.
        self.assertEqual(projection["current_value"], D("100000.00"))
        self.assertEqual(projection["income_received"], projection["interest_accrued"])

    def test_a_mistyped_maturity_year_is_refused(self):
        """2400 for 2040 compounds a principal across four centuries."""
        serializer = FixedDepositDetailSerializer(
            data={
                "institution": "X", "interest_rate": "7.1", "start_date": "2024-01-01",
                "maturity_date": "2400-01-01", "payout_frequency": "CUMULATIVE",
                "compounding_per_year": 4,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("maturity_date", serializer.errors)

    def test_a_normal_deposit_is_still_accepted(self):
        serializer = FixedDepositDetailSerializer(
            data={
                "institution": "X", "interest_rate": "7.1", "start_date": "2024-01-01",
                "maturity_date": "2029-01-01", "payout_frequency": "CUMULATIVE",
                "compounding_per_year": 4,
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)


class AnnualisedReturnTests(SimpleTestCase):
    def test_doubling_in_two_years_is_41_42_percent(self):
        self.assertEqual(metrics.annualised_pct(D("100"), D("200"), 730), D("41.42"))

    def test_ten_percent_over_one_year(self):
        self.assertEqual(metrics.annualised_pct(D("100"), D("110"), 365), D("10.00"))

    def test_a_few_weeks_is_not_annualised(self):
        # Annualising a 3-week move produces an eye-catching, meaningless number.
        self.assertIsNone(metrics.annualised_pct(D("100"), D("200"), 89))

    def test_no_cost_means_no_figure(self):
        self.assertIsNone(metrics.annualised_pct(D("0"), D("200"), 400))


class HoldingBucketTests(SimpleTestCase):
    def test_the_buckets_leave_no_gap(self):
        self.assertEqual({reports.bucket_for(d) for d in range(0, 4000)} - {None}, {
            "UP_TO_1M", "1M_TO_3M", "3M_TO_6M", "6M_TO_1Y", "OVER_1Y",
        })
        self.assertFalse(any(reports.bucket_for(d) is None for d in range(0, 4000)))

    def test_the_boundaries(self):
        self.assertEqual(reports.bucket_for(0), "UP_TO_1M")
        self.assertEqual(reports.bucket_for(30), "UP_TO_1M")
        self.assertEqual(reports.bucket_for(31), "1M_TO_3M")
        self.assertEqual(reports.bucket_for(365), "6M_TO_1Y")
        self.assertEqual(reports.bucket_for(366), "OVER_1Y")


class FinancialYearTests(SimpleTestCase):
    def test_the_indian_year_turns_on_1_april(self):
        self.assertEqual(churn.financial_year(date(2025, 3, 31))["label"], "2024-25")
        self.assertEqual(churn.financial_year(date(2025, 4, 1))["label"], "2025-26")
        year = churn.financial_year(date(2025, 6, 1))
        self.assertEqual((year["start"], year["end"]), (date(2025, 4, 1), date(2026, 3, 31)))


class LedgerInvariantTests(TestCase):
    """Relationships that must hold whatever the numbers are."""

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="inv", email="inv@i.test", password=PASSWORD
        )

    def messy_holding(self):
        """Awkward on purpose: fractional units, prices that do not divide."""
        investment = Investment.objects.create(
            owner=self.user, category=Category.STOCK, name="Messy",
            opened_on=date(2024, 1, 1),
        )
        StockDetail.objects.create(investment=investment, symbol="MESS")
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=D("7"), price_per_unit=D("143.37"), charges=D("11.11"),
            amount=metrics.money(D("7") * D("143.37") + D("11.11")),
        )
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2024, 3, 9),
            quantity=D("3.5"), price_per_unit=D("201.999"), charges=D("0.07"),
            amount=metrics.money(D("3.5") * D("201.999") + D("0.07")),
        )
        booked = metrics.realise(
            list(investment.transactions.all()), D("4.25"), D("310.505"), D("2.03")
        )
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.SELL, txn_date=date(2024, 9, 2),
            quantity=D("4.25"), price_per_unit=D("310.505"), charges=D("2.03"),
            amount=booked["amount"], cost_basis=booked["cost_basis"],
            realized_gain=booked["realized_gain"],
        )
        Valuation.objects.create(
            investment=investment, as_of=date(2025, 1, 6), price_per_unit=D("288.1234"),
            source=ValuationSource.MANUAL,
        )
        return reports.loaded(Investment.objects.filter(pk=investment.pk)).first()

    def test_every_stored_amount_is_what_the_facts_imply(self):
        investment = self.messy_holding()
        for txn in investment.transactions.all():
            with self.subTest(txn=str(txn)):
                self.assertEqual(txn.amount, transaction_amount(txn))

    def test_a_sales_gain_is_exactly_its_proceeds_less_its_cost(self):
        investment = self.messy_holding()
        for sale in investment.transactions.filter(kind=TransactionKind.SELL):
            self.assertEqual(sale.realized_gain, sale.amount - sale.cost_basis)

    def test_the_reported_figures_agree_with_each_other(self):
        summary = metrics.summarise(self.messy_holding(), as_of=date(2025, 6, 1))

        self.assertEqual(
            summary["current_value"],
            metrics.money(summary["units_held"] * summary["current_price"]),
        )
        self.assertEqual(
            summary["unrealized_gain"],
            metrics.money(summary["current_value"] - summary["invested"]),
        )
        self.assertEqual(
            summary["total_gain"],
            metrics.money(
                summary["unrealized_gain"] + summary["realized_gain"]
                + summary["income_received"]
            ),
        )
        self.assertEqual(
            summary["return_pct"],
            metrics._pct(summary["total_gain"], summary["total_invested"]),
        )
        self.assertEqual(
            summary["average_cost"],
            metrics.money(summary["invested"] / summary["units_held"]),
        )

    def test_the_portfolio_is_the_sum_of_its_parts(self):
        self.messy_holding()
        second = Investment.objects.create(
            owner=self.user, category=Category.STOCK, name="Other",
            opened_on=date(2024, 2, 2),
        )
        StockDetail.objects.create(investment=second, symbol="OTHR")
        Transaction.objects.create(
            investment=second, kind=TransactionKind.BUY, txn_date=date(2024, 2, 2),
            quantity=D("13.333"), price_per_unit=D("6111.77"), charges=D("999.99"),
            amount=metrics.money(D("13.333") * D("6111.77") + D("999.99")),
        )
        Valuation.objects.create(
            investment=second, as_of=date(2025, 2, 2), price_per_unit=D("13695.4321"),
            source=ValuationSource.MANUAL,
        )

        pairs = reports.summarise_all(
            reports.loaded(Investment.objects.filter(owner=self.user)), as_of=date(2025, 6, 1)
        )
        totals = reports.portfolio(pairs)

        for key in ["invested", "current_value", "unrealized_gain", "total_gain"]:
            with self.subTest(key=key):
                self.assertEqual(
                    totals[key], metrics.money(sum(s[key] for _, s in pairs))
                )

        # And the per-category breakdown has to add back to the same figures.
        categories = reports.by_category(pairs)
        self.assertEqual(
            metrics.money(sum(D(str(row["current_value"])) for row in categories)),
            totals["current_value"],
        )
        self.assertEqual(
            metrics.money(sum(D(str(row["total_gain"])) for row in categories)),
            totals["total_gain"],
        )

    def test_monthly_activity_adds_back_to_the_ledger(self):
        investment = self.messy_holding()
        pairs = reports.summarise_all([investment], as_of=date(2025, 6, 15))
        months = reports.monthly_activity(pairs, months=36, as_of=date(2025, 6, 15))
        ledger = metrics.walk_ledger(list(investment.transactions.all()))

        self.assertEqual(
            metrics.money(sum(D(str(row["invested"])) for row in months)),
            metrics.money(ledger["total_invested"]),
        )
        self.assertEqual(
            metrics.money(sum(D(str(row["withdrawn"])) for row in months)),
            metrics.money(ledger["total_proceeds"]),
        )
        self.assertEqual(
            metrics.money(sum(D(str(row["realized_gain"])) for row in months)),
            metrics.money(ledger["realized_gain"]),
        )


class RealisedHoldingPeriodTests(TestCase):
    """Which units left decides the tax, and it is not the opening date.

    A FIFO sale does not necessarily come out of the first purchase: once an
    earlier sale has eaten it, a later sale draws on a much newer lot. Dating
    the gain from `investment.opened_on` reported a 31-day gain as long-term -
    the wrong rate, and charged against an exemption it should not touch.
    """

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="tax", email="tax@t.test", password=PASSWORD
        )
        cls.year = churn.financial_year(date(2025, 6, 1))

    def _holding(self, name):
        investment = Investment.objects.create(
            owner=self.user, category=Category.STOCK, name=name, opened_on=date(2023, 1, 1)
        )
        StockDetail.objects.create(investment=investment, symbol="TAX")
        return investment

    def _sell(self, investment, day, quantity, price, charges="0", lot_id=None):
        booked = metrics.realise(
            list(investment.transactions.all()), D(quantity), D(price), D(charges),
            lot_id=lot_id,
        )
        return Transaction.objects.create(
            investment=investment, kind=TransactionKind.SELL, txn_date=day,
            quantity=D(quantity), price_per_unit=D(price), charges=D(charges),
            amount=booked["amount"], cost_basis=booked["cost_basis"],
            realized_gain=booked["realized_gain"], source_lot_id=lot_id,
        )

    def _realised(self, investment):
        loaded = reports.loaded(Investment.objects.filter(pk=investment.pk)).first()
        pairs = reports.summarise_all([loaded], as_of=date(2025, 6, 1))
        return churn._realised_this_year(pairs, self.year)

    def test_a_later_sale_is_dated_from_the_lot_it_really_consumed(self):
        investment = self._holding("Two sales")
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2023, 1, 1),
            quantity=D("10"), price_per_unit=D("100"), amount=D("1000"),
        )
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2025, 5, 1),
            quantity=D("10"), price_per_unit=D("200"), amount=D("2000"),
        )
        # Sale 1 eats the whole 2023 lot, so sale 2 can only be the 2025 units.
        self._sell(investment, date(2024, 6, 1), "10", "150")
        sale = self._sell(investment, date(2025, 6, 1), "10", "300")
        self.assertEqual(sale.cost_basis, D("2000.00"))

        realised = self._realised(investment)
        event = [e for e in realised["events"] if e["sold_on"] == date(2025, 6, 1)][0]

        self.assertEqual(event["holding_days"], 31)
        self.assertEqual(event["holding_class"], "SHORT_TERM")
        self.assertEqual(realised["short_term"], D("1000.00"))
        self.assertEqual(realised["long_term"], D("0.00"))
        self.assertEqual(realised["ltcg_exemption_used"], D("0.00"))

    def test_a_sale_spanning_two_lots_is_split_between_them_to_the_paisa(self):
        investment = self._holding("Straddle")
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2023, 1, 1),
            quantity=D("10"), price_per_unit=D("103.33"), charges=D("7.77"),
            amount=metrics.money(D("10") * D("103.33") + D("7.77")),
        )
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2025, 5, 1),
            quantity=D("10"), price_per_unit=D("207.77"), charges=D("3.03"),
            amount=metrics.money(D("10") * D("207.77") + D("3.03")),
        )
        sale = self._sell(investment, date(2025, 6, 1), "15", "311.11", "1.01")

        state = metrics.build_lots(list(investment.transactions.all()))
        pieces = metrics.gain_pieces(sale, state["sales"][0]["consumed"])

        self.assertEqual(len(pieces), 2)
        # The whole point: the split loses nothing.
        self.assertEqual(sum(p["gain"] for p in pieces), sale.realized_gain)
        self.assertEqual(sum(p["quantity"] for p in pieces), sale.quantity)

        realised = self._realised(investment)
        self.assertEqual(
            metrics.money(realised["short_term"] + realised["long_term"]), sale.realized_gain
        )
        self.assertEqual(realised["total"], sale.realized_gain)
        self.assertEqual(
            sorted(e["holding_class"] for e in realised["events"]),
            ["LONG_TERM", "SHORT_TERM"],
        )

    def test_a_named_lot_sale_is_dated_from_that_lot(self):
        investment = self._holding("Named")
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2023, 1, 1),
            quantity=D("10"), price_per_unit=D("100"), amount=D("1000"),
        )
        recent = Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2025, 5, 1),
            quantity=D("10"), price_per_unit=D("200"), amount=D("2000"),
        )
        self._sell(investment, date(2025, 6, 1), "10", "300", lot_id=recent.id)

        realised = self._realised(investment)
        self.assertEqual(realised["events"][0]["holding_days"], 31)
        self.assertEqual(realised["events"][0]["holding_class"], "SHORT_TERM")


class IndicativeTaxTests(SimpleTestCase):
    def profile(self, category):
        return churn.tax_profile(type("I", (), {"category": category})())

    def test_statutory_flat_rates(self):
        equity = self.profile(Category.STOCK)
        self.assertEqual(churn._indicative_tax(D("100000"), "LONG_TERM", equity), D("12500.00"))
        self.assertEqual(churn._indicative_tax(D("100000"), "SHORT_TERM", equity), D("20000.00"))

    def test_a_loss_is_never_taxed(self):
        self.assertEqual(
            churn._indicative_tax(D("-500"), "LONG_TERM", self.profile(Category.STOCK)), D("0")
        )

    def test_a_slab_rate_case_offers_no_figure_rather_than_a_guess(self):
        self.assertIsNone(
            churn._indicative_tax(
                D("100000"), "LONG_TERM", self.profile(Category.FIXED_DEPOSIT)
            )
        )


class ReturnMeasureTests(SimpleTestCase):
    """Three measures, three different questions.

    The gap between them is not error, it is information: a wide gap means the
    money went in at very different times.
    """

    def test_xirr_known_answers(self):
        self.assertEqual(
            metrics.xirr([(date(2024, 1, 1), D("-1000")), (date(2024, 12, 31), D("1100"))]),
            D("10.00"),
        )
        self.assertEqual(
            metrics.xirr([(date(2024, 1, 1), D("-1000")), (date(2025, 12, 31), D("2000"))]),
            D("41.42"),
        )
        self.assertEqual(
            metrics.xirr([(date(2024, 1, 1), D("-1000")), (date(2024, 12, 31), D("500"))]),
            D("-50.00"),
        )

    def test_a_nil_return_is_zero_not_negative_zero(self):
        self.assertEqual(
            metrics.xirr([(date(2024, 1, 1), D("-1000")), (date(2024, 12, 31), D("1000"))]),
            D("0.00"),
        )
        self.assertEqual(metrics._pct(D("0"), D("1000")), D("0.00"))

    def test_a_single_purchase_agrees_with_compound(self):
        """One flow in, one out: XIRR and CAGR are the same question."""
        flows = [(date(2024, 1, 1), D("-1000")), (date(2025, 12, 31), D("2000"))]
        self.assertEqual(
            metrics.xirr(flows), metrics.annualised_pct(D("1000"), D("2000"), 730)
        )

    def test_a_sip_is_where_compound_misleads_and_xirr_does_not(self):
        # 12 monthly instalments of 1000, worth 13000 after a year. The money
        # averaged about six months invested, not twelve.
        flows = [(date(2024, month, 1), D("-1000")) for month in range(1, 13)]
        flows.append((date(2025, 1, 1), D("13000")))

        xirr = metrics.xirr(flows)
        compound = metrics.annualised_pct(D("12000"), D("13000"), 366)

        self.assertEqual(compound, D("8.31"))
        self.assertEqual(xirr, D("15.66"))
        # Nearly double: that difference is exactly why XIRR exists.
        self.assertGreater(xirr, compound * 2 - 1)

    def test_no_rate_exists_so_none_is_returned(self):
        # Fewer than two flows.
        self.assertIsNone(metrics.xirr([(date(2024, 1, 1), D("-1000"))]))
        self.assertIsNone(metrics.xirr([]))
        # All the money went the same way: no rate can balance it.
        self.assertIsNone(
            metrics.xirr([(date(2024, 1, 1), D("-1000")), (date(2025, 1, 1), D("-500"))])
        )
        # A total loss has no finite rate.
        self.assertIsNone(
            metrics.xirr([(date(2024, 1, 1), D("-1000")), (date(2025, 1, 1), D("0"))])
        )

    def test_too_short_a_period_is_not_annualised(self):
        self.assertIsNone(
            metrics.xirr([(date(2024, 1, 1), D("-1000")), (date(2024, 2, 1), D("1100"))])
        )

    def test_the_three_bases_are_all_labelled_for_the_ui(self):
        keys = [item["key"] for item in metrics.RETURN_BASES]
        self.assertEqual(keys, ["simple", "compound", "xirr"])
        for item in metrics.RETURN_BASES:
            self.assertTrue(item["label"] and item["note"])


class ReturnsOnRealHoldingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="ret", email="ret@r.test", password=PASSWORD
        )

    def test_a_holding_reports_all_three_and_simple_matches_the_headline(self):
        investment = Investment.objects.create(
            owner=self.user, category=Category.STOCK, name="Ret",
            opened_on=date(2024, 1, 1),
        )
        StockDetail.objects.create(investment=investment, symbol="RET")
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2024, 1, 1),
            quantity=D("10"), price_per_unit=D("100"), amount=D("1000"),
        )
        Valuation.objects.create(
            investment=investment, as_of=date(2025, 1, 1), price_per_unit=D("150"),
            source=ValuationSource.MANUAL,
        )
        loaded = reports.loaded(Investment.objects.filter(pk=investment.pk)).first()
        summary = metrics.summarise(loaded, as_of=date(2025, 1, 1))

        self.assertEqual(set(summary["returns"]), {"simple", "compound", "xirr"})
        # The headline figure and the simple basis are the same number.
        self.assertEqual(summary["returns"]["simple"], summary["return_pct"])
        self.assertEqual(summary["returns"]["simple"], D("50.00"))
        # Bought once, so annualising and solving the flows agree.
        self.assertEqual(summary["returns"]["compound"], summary["returns"]["xirr"])

    def test_the_portfolio_rate_is_solved_not_averaged(self):
        """Two holdings with opposite timing: the portfolio rate is neither."""
        for name, buy_on, price_now in [("Old", date(2023, 1, 1), D("200")),
                                        ("New", date(2024, 10, 1), D("110"))]:
            investment = Investment.objects.create(
                owner=self.user, category=Category.STOCK, name=name, opened_on=buy_on
            )
            StockDetail.objects.create(investment=investment, symbol=name[:4].upper())
            Transaction.objects.create(
                investment=investment, kind=TransactionKind.BUY, txn_date=buy_on,
                quantity=D("10"), price_per_unit=D("100"), amount=D("1000"),
            )
            Valuation.objects.create(
                investment=investment, as_of=date(2025, 1, 1), price_per_unit=price_now,
                source=ValuationSource.MANUAL,
            )

        pairs = reports.summarise_all(
            reports.loaded(Investment.objects.filter(owner=self.user)), as_of=date(2025, 1, 1)
        )
        totals = reports.portfolio(pairs, as_of=date(2025, 1, 1))

        # Simple is a ratio of sums, so it still adds up.
        self.assertEqual(
            totals["returns"]["simple"],
            metrics._pct(totals["total_gain"], totals["total_invested"]),
        )
        # The portfolio XIRR is not the mean of the two holdings' XIRRs.
        each = sorted(s["returns"]["xirr"] for _, s in pairs)
        self.assertIsNotNone(totals["returns"]["xirr"])
        self.assertNotEqual(totals["returns"]["xirr"], (each[0] + each[1]) / 2)
        # But it does sit between the best and the worst holding.
        self.assertGreater(totals["returns"]["xirr"], each[0])
        self.assertLess(totals["returns"]["xirr"], each[1])


class MonthEndTests(SimpleTestCase):
    """The dates the value chart is plotted against."""

    def test_the_newest_point_is_today_not_the_end_of_this_month(self):
        # A chart drawn out to a future month end would plot a value nobody has.
        anchor = date(2026, 9, 16)
        self.assertEqual(reports._month_end(anchor, 0), anchor)

    def test_earlier_points_are_calendar_month_ends(self):
        anchor = date(2026, 9, 16)
        self.assertEqual(reports._month_end(anchor, 1), date(2026, 8, 31))
        self.assertEqual(reports._month_end(anchor, 9), date(2025, 12, 31))

    def test_february_and_the_year_boundary(self):
        self.assertEqual(reports._month_end(date(2024, 3, 15), 1), date(2024, 2, 29))
        self.assertEqual(reports._month_end(date(2025, 3, 15), 1), date(2025, 2, 28))
        self.assertEqual(reports._month_end(date(2026, 1, 10), 1), date(2025, 12, 31))


class TimelineProvenanceTests(TestCase):
    """What the value chart is entitled to claim about the past.

    A month with no price recorded on or before it is carried at cost. The
    chart has to be able to tell those months from priced ones, or it draws a
    flat stretch and a step and lets them be read as a gain.
    """

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(
            username="tl", email="tl@i.test", password=PASSWORD
        )

    def holding(self, priced_on=None):
        investment = Investment.objects.create(
            owner=self.user, category=Category.STOCK, name="Infosys",
            opened_on=date(2026, 1, 5),
        )
        StockDetail.objects.create(investment=investment, symbol="INFY")
        Transaction.objects.create(
            investment=investment, kind=TransactionKind.BUY, txn_date=date(2026, 1, 5),
            quantity=D("10"), price_per_unit=D("1000"), charges=D("0"),
            amount=D("10000.00"),
        )
        if priced_on is not None:
            Valuation.objects.create(
                investment=investment, as_of=priced_on, price_per_unit=D("1400"),
                source=ValuationSource.MANUAL,
            )
        return list(reports.loaded(Investment.objects.filter(pk=investment.pk)))

    def test_months_before_the_first_price_report_their_value_as_estimated(self):
        points = reports.value_timeline(
            self.holding(priced_on=date(2026, 5, 20)), months=8, as_of=date(2026, 8, 20)
        )
        by_date = {point["date"]: point for point in points}

        before = by_date[date(2026, 3, 31)]
        self.assertEqual(before["current_value"], D("10000.00"))  # cost, not a price
        self.assertEqual(before["estimated"], before["current_value"])

        after = by_date[date(2026, 6, 30)]
        self.assertEqual(after["current_value"], D("14000.00"))
        self.assertEqual(after["estimated"], D("0.00"))

    def test_with_no_price_at_all_every_point_is_estimated(self):
        points = reports.value_timeline(
            self.holding(), months=4, as_of=date(2026, 8, 20)
        )
        self.assertTrue(points)
        for point in points:
            self.assertEqual(point["estimated"], point["current_value"])
