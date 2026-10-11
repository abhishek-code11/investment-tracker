"""IPOs open for application today whose grey-market premium clears a bar.

Read from InvestorGain's live GMP table. The table is server-rendered, so the
stdlib reads it the same way `prices` reads a quote - no browser, no parser
dependency. Every cell carries a `data-label` naming its column, which is what
the parse keys on rather than column positions.

# ponytail: a scrape of somebody else's page - a markup change breaks it.
# `parse` is the only place that knows the layout, and a missing table raises
# rather than reporting "nothing open", so a break is loud, not silent.
"""

import html
import re
import urllib.error
import urllib.request
from datetime import date
from decimal import Decimal, InvalidOperation

from . import prices

SITE = "https://www.investorgain.com"
GMP_URL = f"{SITE}/report/ipo-gmp-live/331/"
MIN_GMP_PCT = Decimal("20")

_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r'<td[^>]*data-label="([^"]+)"[^>]*>(.*?)</td>', re.S)
_TAG = re.compile(r"<[^>]+>")
_PCT = re.compile(r"\((-?[\d.]+)%\)")
_DAY = re.compile(r"(\d{1,2})-([A-Z][a-z]{2})")
_MONTHS = {m: i for i, m in enumerate(
    "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), start=1)}


def _text(cell):
    return " ".join(html.unescape(_TAG.sub(" ", cell)).split())


def _decimal(text):
    try:
        return Decimal(text.replace(",", ""))
    except (InvalidOperation, AttributeError):
        return None


def _day(text, today):
    """`15-Oct` -> a date. The table gives no year: take the one nearest today,
    so a December IPO read in January (or the reverse) lands in the right year."""
    match = _DAY.search(text)
    if not match or match.group(2) not in _MONTHS:
        return None
    day, month = int(match.group(1)), _MONTHS[match.group(2)]
    candidates = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:  # 29-Feb outside a leap year
            pass
    return min(candidates, key=lambda d: abs(d - today), default=None)


def parse(page, today):
    """Every IPO row in the table. Raises if the table is not there at all."""
    start = page.find('id="reportTable"')
    if start < 0:
        raise prices.PriceUnavailable("InvestorGain's GMP table was not found - the page layout may have changed.")
    table = page[start:page.find("</table>", start)]

    rows = []
    for body in _ROW.findall(table):
        cells = dict(_CELL.findall(body))
        if "Name" not in cells:  # the header row, repeated down the table
            continue
        name_cell = cells["Name"]
        title = re.search(r'<a[^>]*title="([^"]+)"', name_cell)
        link = re.search(r'<a[^>]*href="(/gmp/[^"]+)"', name_cell)
        gmp = _PCT.search(_text(cells.get("GMP", "")))
        rows.append({
            "name": html.unescape(title.group(1)) if title else _text(name_cell),
            "segment": "SME" if ">SME<" in name_cell or " SME" in _text(name_cell) else "IPO",
            "gmp_pct": _decimal(gmp.group(1)) if gmp else None,
            "price": _decimal(_text(cells.get("Price (₹)", ""))),
            "lot": _decimal(_text(cells.get("Lot", ""))),
            "open_on": _day(_text(cells.get("Open", "")), today),
            "close_on": _day(_text(cells.get("Close", "")), today),
            "url": SITE + link.group(1) if link else GMP_URL,
        })
    return rows


def verdict(row, today, min_pct=MIN_GMP_PCT):
    """None if the IPO is kept, else why not - the same test the filter uses."""
    if not (row["open_on"] and row["close_on"]):
        return "Dates not announced"
    if today < row["open_on"]:
        return f"Opens {row['open_on']:%d-%b}"
    if today > row["close_on"]:
        return f"Closed {row['close_on']:%d-%b}"
    if row["gmp_pct"] is None:
        return "GMP not available"
    if row["gmp_pct"] <= min_pct:
        return f"GMP {row['gmp_pct']}% is not above {min_pct}%"
    return None


def open_high_gmp(rows, today, min_pct=MIN_GMP_PCT):
    """Open for application today, GMP strictly above `min_pct`, best first."""
    keep = [row for row in rows if verdict(row, today, min_pct) is None]
    return sorted(keep, key=lambda row: row["gmp_pct"], reverse=True)


def fetch(today=None):
    today = today or date.today()
    request = urllib.request.Request(
        GMP_URL, headers={"User-Agent": prices.USER_AGENT, "Accept": "text/html"}
    )
    try:
        with urllib.request.urlopen(
            request, timeout=prices.TIMEOUT_SECONDS, context=prices._tls()
        ) as response:
            page = response.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise prices._unreachable(exc, "InvestorGain") from exc
    rows = [{**row, "reason": verdict(row, today)} for row in parse(page, today)]
    return open_high_gmp(rows, today), rows
