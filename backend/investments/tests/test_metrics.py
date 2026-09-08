"""Unit tests for the calculation engine - no database, no HTTP."""

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from investments import metrics
from investments.models import FixedDepositDetail, PayoutFrequency


class FakeTxn:
    """Stand-in for a Transaction row; `walk_ledger` only reads these fields."""

    _next_id = 0

    def __init__(self, kind, txn_date, quantity, price, charges="0", cost_basis=None, realized=None):
        FakeTxn._next_id += 1
        self.id = FakeTxn._next_id
        self.kind = kind
        self.txn_date = txn_date
        self.quantity = Decimal(quantity)
        self.price_per_unit = Decimal(price)
        self.charges = Decimal(charges)
        self.cost_basis = Decimal(cost_basis) if cost_basis is not None else None
        self.realized_gain = Decimal(realized) if realized is not None else None
        self.amount = (
            self.quantity * self.price_per_unit + self.charges
            if kind == "BUY"
            else self.quantity * self.price_per_unit - self.charges
        )


class HoldingPeriodTests(SimpleTestCase):
    def test_days_only(self):
        result = metrics.holding_period(date(2025, 1, 1), date(2025, 1, 20))
        self.assertEqual(result["days"], 19)
        self.assertEqual(result["label"], "19 days")

    def test_months(self):
        self.assertEqual(metrics.holding_period(date(2025, 1, 1), date(2025, 5, 5))["label"], "4 months")

    def test_years_and_months(self):
        result = metrics.holding_period(date(2022, 1, 1), date(2024, 4, 10))
        self.assertEqual(result["label"], "2 years 3 months")

    def test_never_reports_twelve_months_alongside_a_year(self):
        result = metrics.holding_period(date(2024, 1, 1), date(2025, 12, 30))
        self.assertNotIn("12 months", result["label"])
        self.assertEqual(result["label"], "2 years")

    def test_same_day_is_zero_not_negative(self):
        self.assertEqual(metrics.holding_period(date(2025, 5, 5), date(2025, 5, 5))["days"], 0)
        self.assertEqual(metrics.holding_period(date(2025, 5, 5), date(2025, 1, 1))["days"], 0)


class LedgerTests(SimpleTestCase):
    def test_charges_are_part_of_cost(self):
        ledger = metrics.walk_ledger([FakeTxn("BUY", date(2024, 1, 1), "10", "100", charges="50")])
        self.assertEqual(ledger["units_held"], Decimal("10"))
        self.assertEqual(ledger["total_invested"], Decimal("1050"))

    def test_weighted_average_across_two_buys(self):
        txns = [
            FakeTxn("BUY", date(2024, 1, 1), "10", "100"),
            FakeTxn("BUY", date(2024, 6, 1), "10", "200"),
        ]
        ledger = metrics.walk_ledger(txns)
        self.assertEqual(ledger["cost_basis_held"] / ledger["units_held"], Decimal("150"))

    def test_sale_charges_reduce_proceeds(self):
        txns = [FakeTxn("BUY", date(2024, 1, 1), "10", "100")]
        booked = metrics.realise(txns, Decimal("10"), Decimal("150"), Decimal("100"))
        self.assertEqual(booked["amount"], Decimal("1400.00"))
        self.assertEqual(booked["realized_gain"], Decimal("400.00"))

    def test_cannot_sell_more_than_held(self):
        txns = [FakeTxn("BUY", date(2024, 1, 1), "10", "100")]
        with self.assertRaises(ValueError):
            metrics.realise(txns, Decimal("11"), Decimal("150"))

    def test_full_exit_zeroes_the_position(self):
        txns = [
            FakeTxn("BUY", date(2024, 1, 1), "10", "100"),
            FakeTxn("SELL", date(2024, 8, 1), "10", "130", cost_basis="1000", realized="300"),
        ]
        ledger = metrics.walk_ledger(txns)
        self.assertEqual(ledger["units_held"], Decimal("0"))
        self.assertEqual(ledger["cost_basis_held"], Decimal("0"))
        self.assertEqual(ledger["realized_gain"], Decimal("300"))

    def test_snapshotted_gain_survives_a_backdated_buy(self):
        """A later-entered purchase must not rewrite an already booked gain."""
        txns = [
            FakeTxn("BUY", date(2024, 1, 1), "10", "100"),
            FakeTxn("SELL", date(2024, 8, 1), "10", "130", cost_basis="1000", realized="300"),
            FakeTxn("BUY", date(2024, 3, 1), "10", "500"),  # entered afterwards
        ]
        self.assertEqual(metrics.walk_ledger(txns)["realized_gain"], Decimal("300"))


class FixedDepositTests(SimpleTestCase):
    def _detail(self, **overrides):
        defaults = dict(
            institution="HDFC",
            interest_rate=Decimal("7.000"),
            start_date=date(2024, 1, 1),
            maturity_date=date(2029, 1, 1),
            payout_frequency=PayoutFrequency.CUMULATIVE,
            compounding_per_year=4,
        )
        defaults.update(overrides)
        return FixedDepositDetail(**defaults)

    def test_quarterly_compounding_maturity_value(self):
        # 100000 * (1 + 0.07/4)^(4 * 5.0027y) = ~141,551
        projection = metrics.fixed_deposit_projection(
            self._detail(), Decimal("100000"), on_date=date(2029, 1, 1)
        )
        self.assertAlmostEqual(projection["maturity_amount"], Decimal("141551.00"), delta=Decimal("60"))
        self.assertEqual(projection["current_value"], projection["maturity_amount"])
        self.assertTrue(projection["is_matured"])

    def test_value_does_not_grow_past_maturity(self):
        at_maturity = metrics.fixed_deposit_projection(
            self._detail(), Decimal("100000"), on_date=date(2029, 1, 1)
        )
        long_after = metrics.fixed_deposit_projection(
            self._detail(), Decimal("100000"), on_date=date(2032, 1, 1)
        )
        self.assertEqual(at_maturity["current_value"], long_after["current_value"])

    def test_payout_fd_keeps_principal_and_books_income(self):
        projection = metrics.fixed_deposit_projection(
            self._detail(payout_frequency=PayoutFrequency.QUARTERLY),
            Decimal("100000"),
            on_date=date(2025, 1, 1),
        )
        self.assertEqual(projection["current_value"], Decimal("100000.00"))
        self.assertAlmostEqual(projection["income_received"], Decimal("7019.18"), delta=Decimal("5"))

    def test_interest_accrues_over_time(self):
        early = metrics.fixed_deposit_projection(self._detail(), Decimal("100000"), date(2024, 7, 1))
        later = metrics.fixed_deposit_projection(self._detail(), Decimal("100000"), date(2026, 7, 1))
        self.assertLess(early["interest_accrued"], later["interest_accrued"])
        self.assertGreater(early["interest_accrued"], Decimal("0"))


class PortfolioTotalsTests(SimpleTestCase):
    def test_empty_portfolio_has_no_return_percentage(self):
        totals = metrics.portfolio_totals([])
        self.assertEqual(totals["current_value"], Decimal("0.00"))
        self.assertIsNone(totals["return_pct"])

    def test_totals_add_up(self):
        summaries = [
            {
                "invested": Decimal("1000"), "total_invested": Decimal("1000"),
                "current_value": Decimal("1200"), "realized_gain": Decimal("0"),
                "income_received": Decimal("0"),
            },
            {
                "invested": Decimal("0"), "total_invested": Decimal("500"),
                "current_value": Decimal("0"), "realized_gain": Decimal("100"),
                "income_received": Decimal("0"),
            },
        ]
        totals = metrics.portfolio_totals(summaries)
        self.assertEqual(totals["current_value"], Decimal("1200.00"))
        self.assertEqual(totals["unrealized_gain"], Decimal("200.00"))
        self.assertEqual(totals["total_gain"], Decimal("300.00"))
        self.assertEqual(totals["return_pct"], Decimal("20.00"))  # 300 / 1500
