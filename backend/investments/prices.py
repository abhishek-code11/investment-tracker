"""Market price providers. All free, none needing an account or a key.

    stocks / ETFs / SGBs   Yahoo Finance chart endpoint, by ticker
    mutual funds           AMFI daily NAV, by scheme code
    physical / digital gold   derived from international spot x USD-INR

The first two are real quotes and are stored with `source=API`. The third is
*derived*, not quoted, so it is stored with `source=REFERENCE` and the UI says
so: an international spot price excludes Indian import duty, GST and making
charges, and would otherwise understate what physical gold is worth locally.

Everything lands in the ordinary `Valuation` table, which is why one refresh
updates every total, chart and return percentage with no further work.

Fetching happens on threads and writing happens on the caller's thread: no
database work crosses a thread boundary.
"""

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal, InvalidOperation

from .models import Category, GoldForm, GoldUnit, StockExchange, Valuation, ValuationSource

logger = logging.getLogger(__name__)

QUOTE_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range=1d"

# Yahoo rejects the default urllib agent; this is the minimum to look like a browser.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT_SECONDS = 10
MAX_WORKERS = 8

#: Yahoo's ticker suffix per Indian exchange. NSE reports as `INFY.NS`, BSE as `INFY.BO`.
EXCHANGE_SUFFIX = {
    StockExchange.NSE: ".NS",
    StockExchange.BSE: ".BO",
    StockExchange.OTHER: "",
}

#: AMFI's own NAVAll.txt serves an incomplete certificate chain, which this
#: client rightly refuses; disabling TLS verification for financial data is not
#: an option. This mirror carries the same AMFI figures over a valid
#: certificate. Point it back at AMFI if their chain is ever fixed.
NAV_URL = "https://api.mfapi.in/mf/{scheme_code}/latest"
NAV_HISTORY_URL = "https://api.mfapi.in/mf/{scheme_code}"

#: International spot gold is quoted in USD per troy ounce.
GOLD_SPOT_TICKER = "GC=F"
USD_INR_TICKER = "USDINR=X"
GRAMS_PER_TROY_OUNCE = Decimal("31.1034768")

#: Categories this provider can price. A fifth asset class means one more
#: `_plan_*` branch and one more fetch function - nothing else changes.
SUPPORTED_CATEGORIES = frozenset(
    {Category.STOCK, Category.MUTUAL_FUND, Category.GOLD}
)


class PriceUnavailable(Exception):
    """No usable quote. The message is safe to show a user."""


def _ticker(symbol, exchange):
    symbol = (symbol or "").strip().upper()
    if not symbol:
        return None
    # A symbol the user already qualified ("INFY.NS") is taken as given.
    if "." in symbol:
        return symbol
    return symbol + EXCHANGE_SUFFIX.get(exchange, EXCHANGE_SUFFIX[StockExchange.NSE])


def ticker_for(investment):
    """Yahoo ticker for a holding priced by quote, or None."""
    plan = price_plan(investment)
    return plan["ticker"] if plan and plan["via"] == "TICKER" else None


def price_plan(investment):
    """How this holding gets priced, or None if it cannot be priced yet.

    Keeping the decision in one place is what stops the refresh endpoints and
    the UI from disagreeing about what is refreshable.
    """
    category = investment.category

    if category == Category.STOCK:
        detail = getattr(investment, "stock_detail", None)
        ticker = _ticker(getattr(detail, "symbol", ""), getattr(detail, "exchange", None))
        if ticker:
            return {"via": "TICKER", "ticker": ticker, "source": ValuationSource.API}
        return None

    if category == Category.MUTUAL_FUND:
        detail = getattr(investment, "mutual_fund_detail", None)
        code = (getattr(detail, "scheme_code", "") or "").strip()
        if code:
            return {"via": "NAV", "scheme_code": code, "source": ValuationSource.API}
        return {
            "via": None,
            "reason": "Pick the scheme from the list so we know which NAV to fetch.",
        }

    if category == Category.GOLD:
        detail = getattr(investment, "gold_detail", None)
        if detail is None:
            return None
        # An ETF or sovereign bond is a listed instrument and can be quoted exactly.
        if detail.form in {GoldForm.ETF, GoldForm.SGB}:
            ticker = _ticker(detail.symbol, StockExchange.NSE)
            if ticker:
                return {"via": "TICKER", "ticker": ticker, "source": ValuationSource.API}
            return {
                "via": None,
                "reason": "Pick the fund from the list so we know which price to fetch.",
            }
        # Physical and digital gold have no quote; only a per-gram reference.
        if detail.unit == GoldUnit.GRAM:
            return {"via": "GOLD_REFERENCE", "source": ValuationSource.REFERENCE}
        return {
            "via": None,
            "reason": "A reference gold price is only available per gram.",
        }

    return None


def fetch_quote(ticker):
    """One live quote. Raises PriceUnavailable rather than returning junk."""
    request = urllib.request.Request(
        QUOTE_URL.format(ticker=urllib.parse.quote(ticker)),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PriceUnavailable(f"{ticker} was not found on Yahoo Finance.") from exc
        if exc.code == 429:
            raise PriceUnavailable("Yahoo Finance is rate limiting us. Try again shortly.") from exc
        raise PriceUnavailable(f"Yahoo Finance returned an error for {ticker}.") from exc
    except urllib.error.URLError as exc:
        raise PriceUnavailable("Could not reach Yahoo Finance. Check the connection.") from exc
    except (TimeoutError, json.JSONDecodeError) as exc:
        raise PriceUnavailable(f"No timely response for {ticker}.") from exc

    try:
        meta = payload["chart"]["result"][0]["meta"]
    except (KeyError, IndexError, TypeError) as exc:
        raise PriceUnavailable(f"No price data for {ticker}.") from exc

    raw = meta.get("regularMarketPrice")
    if raw is None:
        raw = meta.get("chartPreviousClose")  # market closed before the first trade
    if raw is None:
        raise PriceUnavailable(f"No price quoted for {ticker}.")

    try:
        # Via str: float(...) -> Decimal would carry binary rounding into money.
        price = Decimal(str(raw))
    except (InvalidOperation, ValueError) as exc:
        raise PriceUnavailable(f"Unreadable price for {ticker}.") from exc

    if price <= 0:
        raise PriceUnavailable(f"Yahoo Finance quoted {ticker} at zero.")

    return {
        "price": price,
        "currency": (meta.get("currency") or "").upper(),
        "exchange": meta.get("exchangeName") or "",
        "ticker": ticker,
    }


def fetch_nav(scheme_code):
    """Latest published NAV for one AMFI scheme code."""
    request = urllib.request.Request(
        NAV_URL.format(scheme_code=urllib.parse.quote(str(scheme_code))),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PriceUnavailable(f"Scheme {scheme_code} was not found in the NAV feed.") from exc
        raise PriceUnavailable("The NAV feed returned an error.") from exc
    except urllib.error.URLError as exc:
        raise PriceUnavailable("Could not reach the NAV feed. Check the connection.") from exc
    except (TimeoutError, json.JSONDecodeError) as exc:
        raise PriceUnavailable(f"No timely NAV response for scheme {scheme_code}.") from exc

    rows = payload.get("data") or []
    if not rows:
        raise PriceUnavailable(f"No NAV published for scheme {scheme_code} yet.")

    raw = rows[0].get("nav")
    try:
        nav = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise PriceUnavailable(f"Unreadable NAV for scheme {scheme_code}.") from exc

    if nav <= 0:
        raise PriceUnavailable(f"Scheme {scheme_code} reported a NAV of zero.")

    return {
        "price": nav,
        "currency": "INR",
        "as_of": (rows[0].get("date") or "").strip(),
        "name": (payload.get("meta") or {}).get("scheme_name", ""),
    }


def fetch_nav_history(scheme_code):
    """Every published NAV for a scheme, as {date: Decimal}.

    A SIP instalment must be priced at the NAV of *its own* date, not today's,
    otherwise every backfilled instalment would buy the wrong number of units.
    """
    request = urllib.request.Request(
        NAV_HISTORY_URL.format(scheme_code=urllib.parse.quote(str(scheme_code))),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS * 3) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PriceUnavailable(f"Scheme {scheme_code} was not found in the NAV feed.") from exc
        raise PriceUnavailable("The NAV feed returned an error.") from exc
    except urllib.error.URLError as exc:
        raise PriceUnavailable("Could not reach the NAV feed. Check the connection.") from exc
    except (TimeoutError, json.JSONDecodeError) as exc:
        raise PriceUnavailable(f"No timely NAV history for scheme {scheme_code}.") from exc

    history = {}
    for row in payload.get("data") or []:
        try:
            day, month, year = (row.get("date") or "").split("-")
            nav = Decimal(str(row.get("nav")))
        except (ValueError, AttributeError, InvalidOperation, TypeError):
            continue
        if nav > 0:
            history[date(int(year), int(month), int(day))] = nav

    if not history:
        raise PriceUnavailable(f"No NAV history published for scheme {scheme_code}.")
    return history


def fetch_gold_reference_per_gram():
    """Indicative INR per gram, from international spot and the USD-INR rate.

    This is deliberately *not* an Indian retail price: it carries no import
    duty, GST or making charge, so it tracks the direction of the gold price
    rather than what a jeweller would pay you. Stored as REFERENCE for exactly
    that reason.
    """
    spot = fetch_quote(GOLD_SPOT_TICKER)
    if spot["currency"] and spot["currency"] != "USD":
        raise PriceUnavailable("The gold spot quote was not in USD; refusing to convert it.")

    rate = fetch_quote(USD_INR_TICKER)
    if rate["price"] <= 0:
        raise PriceUnavailable("Could not read a USD-INR rate.")

    per_gram = spot["price"] * rate["price"] / GRAMS_PER_TROY_OUNCE
    return {
        "price": per_gram.quantize(Decimal("0.0001")),
        "currency": "INR",
        "usd_per_ounce": spot["price"],
        "usd_inr": rate["price"],
    }


def refresh_prices(investments, user, as_of=None):
    """Fetch and store today's price for each holding that can be priced.

    Returns a per-investment report: partial success is normal (one delisted
    symbol must not cost you the other nine prices).
    """
    as_of = as_of or date.today()
    updated, failed, skipped = [], [], []

    plans = {}
    for investment in investments:
        plan = price_plan(investment)
        if plan is None or not plan.get("via"):
            skipped.append(
                {
                    "id": investment.id,
                    "name": investment.name,
                    "reason": (plan or {}).get(
                        "reason", "This holding cannot be priced automatically yet."
                    ),
                }
            )
        else:
            plans[investment.id] = (investment, plan)

    quotes = _gather(plans.values())

    for investment, plan in plans.values():
        result = quotes.get(_plan_key(plan))

        if isinstance(result, PriceUnavailable):
            failed.append({"id": investment.id, "name": investment.name, "reason": str(result)})
            continue
        if result is None:
            failed.append(
                {"id": investment.id, "name": investment.name, "reason": "No price returned."}
            )
            continue

        # A USD quote written into an INR position would silently corrupt every
        # total that rolls it up, so a currency mismatch is refused outright.
        if result["currency"] and result["currency"] != investment.currency:
            failed.append(
                {
                    "id": investment.id,
                    "name": investment.name,
                    "reason": (
                        f"That price is quoted in {result['currency']} but this holding is "
                        f"in {investment.currency}."
                    ),
                }
            )
            continue

        previous = investment.valuations.all()[:1]
        previous_price = previous[0].price_per_unit if previous else None

        # One mark per day: a fresh price supersedes anything already set today.
        Valuation.objects.update_or_create(
            investment=investment,
            as_of=as_of,
            defaults={
                "price_per_unit": result["price"],
                "source": plan["source"],
                "created_by": user,
            },
        )
        updated.append(
            {
                "id": investment.id,
                "name": investment.name,
                "ticker": plan.get("ticker") or plan.get("scheme_code") or "gold (per gram)",
                "price": result["price"],
                "previous_price": previous_price,
                "source": plan["source"],
                "provider": PROVIDER_NAMES[plan["via"]],
            }
        )

    logger.info(
        "Price refresh by %s: %d updated, %d failed, %d skipped",
        getattr(user, "username", "?"), len(updated), len(failed), len(skipped),
    )

    return {
        "as_of": as_of,
        "source": ", ".join(sorted({row["provider"] for row in updated})) or "no provider",
        "updated": updated,
        "failed": failed,
        "skipped": skipped,
    }


PROVIDER_NAMES = {
    "TICKER": "Yahoo Finance",
    "NAV": "AMFI NAV",
    "GOLD_REFERENCE": "gold reference price",
}


def _plan_key(plan):
    """One cache key per distinct lookup, so two funds on the same scheme fetch once."""
    if plan["via"] == "TICKER":
        return ("TICKER", plan["ticker"])
    if plan["via"] == "NAV":
        return ("NAV", plan["scheme_code"])
    return ("GOLD_REFERENCE",)


def _gather(planned):
    """Run every distinct lookup once, in parallel, without raising."""
    jobs = {}
    for _, plan in planned:
        key = _plan_key(plan)
        if key in jobs:
            continue
        if plan["via"] == "TICKER":
            jobs[key] = lambda p=plan: fetch_quote(p["ticker"])
        elif plan["via"] == "NAV":
            jobs[key] = lambda p=plan: fetch_nav(p["scheme_code"])
        else:
            jobs[key] = fetch_gold_reference_per_gram

    if not jobs:
        return {}

    def run(item):
        key, job = item
        try:
            return key, job()
        except PriceUnavailable as exc:
            return key, exc

    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(jobs))) as pool:
        return dict(pool.map(run, jobs.items()))
