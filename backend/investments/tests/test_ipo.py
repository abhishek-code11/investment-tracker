from datetime import date
from decimal import Decimal
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework.test import APITestCase

from accounts.models import User

from investments import ipo
from investments.prices import PriceUnavailable


def _row(name, gmp, open_on, close_on, badge="IPO"):
    return (
        f'<tr><td data-label="Name"><div><a href="/gmp/{name.lower()}/1/" title="{name}">{name}</a>'
        f' <span class="badge">{badge}</span></div></td>'
        f'<td data-label="GMP"><div>&#8377;<b>7</b> ({gmp}%)<br><small><b>3 ↓ / 9 ↑</b></small></div></td>'
        f'<td data-label="Price (₹)"><div>185</div></td><td data-label="Lot"><div>81</div></td>'
        f'<td data-label="Open"><div>{open_on}<br><small><b>GMP: 9.5</b></small></div></td>'
        f'<td data-label="Close"><div>{close_on}</div></td></tr>'
    )


PAGE = (
    '<table class="report-data-table" id="reportTable"><thead><tr><th>Name</th><th>GMP</th></tr></thead><tbody>'
    + _row("Kept", "28.41", "13-Oct", "15-Oct")
    + _row("LowGmp", "10.71", "13-Oct", "15-Oct", badge="SME")
    + _row("ExactlyTwenty", "20", "12-Oct", "14-Oct")
    + "<tr><th>Name</th><th>GMP</th></tr>"  # header repeated mid-table
    + _row("Upcoming", "40", "20-Oct", "22-Oct")
    + _row("NoPrice", "-", "13-Oct", "15-Oct")
    + _row("Better", "58.82", "11-Oct", "13-Oct")
    + "</tbody></table>"
)


class IpoGmpTests(SimpleTestCase):
    def test_open_today_above_twenty_best_first(self):
        today = date(2026, 10, 13)
        picked = ipo.open_high_gmp(ipo.parse(PAGE, today), today)
        self.assertEqual([row["name"] for row in picked], ["Better", "Kept"])
        self.assertEqual(picked[1]["gmp_pct"], Decimal("28.41"))
        self.assertEqual(picked[1]["url"], "https://www.investorgain.com/gmp/kept/1/")

    def test_parses_every_row_and_segment(self):
        rows = ipo.parse(PAGE, date(2026, 10, 13))
        self.assertEqual(len(rows), 6)
        by_name = {row["name"]: row for row in rows}
        self.assertEqual(by_name["LowGmp"]["segment"], "SME")
        self.assertIsNone(by_name["NoPrice"]["gmp_pct"])

    def test_year_is_the_one_nearest_today(self):
        page = PAGE.replace("13-Oct", "30-Dec").replace("15-Oct", "2-Jan")
        today = date(2027, 1, 1)
        kept = [row for row in ipo.parse(page, today) if row["name"] == "Kept"][0]
        self.assertEqual((kept["open_on"], kept["close_on"]), (date(2026, 12, 30), date(2027, 1, 2)))
        self.assertIn("Kept", [row["name"] for row in ipo.open_high_gmp([kept], today)])

    def test_every_dropped_row_says_why(self):
        today = date(2026, 10, 13)
        reasons = {row["name"]: ipo.verdict(row, today) for row in ipo.parse(PAGE, today)}
        self.assertEqual(reasons, {
            "Kept": None,
            "Better": None,
            "LowGmp": "GMP 10.71% is not above 20%",
            "ExactlyTwenty": "GMP 20% is not above 20%",
            "Upcoming": "Opens 20-Oct",
            "NoPrice": "GMP not available",
        })
        self.assertEqual(ipo.verdict(ipo.parse(PAGE, today)[0], date(2026, 10, 16)), "Closed 15-Oct")

    def test_missing_table_is_loud(self):
        with self.assertRaises(PriceUnavailable):
            ipo.parse("<html>maintenance</html>", date(2026, 10, 13))


class IpoGmpViewTests(APITestCase):
    def test_date_param_reaches_the_filter(self):
        self.client.force_authenticate(User.objects.create_user(username="u", password="x-pass-123"))
        with mock.patch.object(ipo, "fetch", return_value=([], [{"name": "A"}])) as fetch:
            response = self.client.get(reverse("ipo-gmp"), {"date": "2026-10-13"})
        fetch.assert_called_once_with(date(2026, 10, 13))
        self.assertEqual(response.json()["total"], 1)
        self.assertEqual(response.json()["as_of"], "2026-10-13")
