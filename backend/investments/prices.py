"""Market price providers. All free, none needing an account or a key.

    stocks / ETFs / SGBs        Yahoo Finance chart endpoint, by ticker
    mutual funds                AMFI daily NAV, by scheme code
    physical / digital metal    derived from international spot x USD-INR

A price belongs to a *market*, not to a holding. Two holdings of the same share,
or two bars of the same metal, are worth the same thing per unit, so everything
here works in terms of a **price group** (`plan_key`): one lookup per group, and
one rate applied across every holding in it. That is what `mark_group` gives the
manual path too - marking one holding and leaving its twin at last month's rate
is not a portfolio, it is two portfolios.

The first two are real quotes and are stored with `source=API`. The third is
*derived*, not quoted, so it is stored with `source=REFERENCE` and the UI says
so. It is built for India: international spot is landed here through customs
duty and GST (settings, because the Finance Act moves them) and then scaled by
the holding's stated purity, because 22K jewellery is not worth the 24K price.
It still carries no making charge, so a jeweller's buy-back is lower again.

Everything lands in the ordinary `Valuation` table, which is why one refresh
updates every total, chart and return percentage with no further work.

Fetching happens on threads and writing happens on the caller's thread: no
database work crosses a thread boundary.
"""

import json
import logging
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal, InvalidOperation

from django.conf import settings

from .models import (
    Category,
    GoldForm,
    GoldUnit,
    Metal,
    StockExchange,
    Status,
    Valuation,
    ValuationSource,
)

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

#: International spot is quoted in USD per troy ounce, one ticker per metal.
#: Adding a commodity is a line here plus a line in `models.Metal`.
SPOT_TICKERS = {
    Metal.GOLD: "GC=F",
    Metal.SILVER: "SI=F",
}
USD_INR_TICKER = "USDINR=X"
GRAMS_PER_TROY_OUNCE = Decimal("31.1034768")
HUNDRED = Decimal("100")
ONE = Decimal("1")

#: 24 carat / 999 fineness is the pure metal the spot price quotes. Most Indian
#: gold jewellery is 22K and most silverware is 925, worth proportionally less.
PURE_CARATS = Decimal("24")

#: The default purity assumed per metal when none is recorded, as text that
#: `fineness()` understands. Both are the bullion grade, i.e. effectively pure.
DEFAULT_PURITY = {Metal.GOLD: "24K", Metal.SILVER: "999"}

#: Categories this provider can price. A fifth asset class means one more
#: `_plan_*` branch and one more fetch function - nothing else changes.
SUPPORTED_CATEGORIES = frozenset(
    {Category.STOCK, Category.MUTUAL_FUND, Category.GOLD}
)


class PriceUnavailable(Exception):
    """No usable quote. The message is safe to show a user."""


@lru_cache(maxsize=2)
def _context(relaxed):
    """The TLS context a price fetch uses.

    Python 3.13 turned on `VERIFY_X509_STRICT`, which refuses a certificate
    that leaves out extensions RFC 5280 requires - among them the Authority
    Key Identifier, which TLS-inspecting corporate proxies routinely omit. The
    chain, the hostname and the expiry are verified either way; what the
    relaxed context drops is conformance linting, and that is the difference
    between "prices work behind the company proxy" and "nothing ever prices".

    Off unless asked for: a price feed failing is not a reason to quietly lower
    somebody's security defaults for them. Cached per setting because building
    a context reloads the whole trust store, and a refresh does this per
    holding.
    """
    context = ssl.create_default_context()
    if relaxed:
        context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


def _tls():
    return _context(bool(getattr(settings, "PRICE_TLS_RELAXED", False)))


def _unreachable(exc, provider):
    """Why a provider could not be reached, in terms the reader can act on.

    "Check the connection" sends somebody to their router when the connection
    was fine and their proxy's certificate was the problem, which is an hour
    nobody gets back.
    """
    if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
        return PriceUnavailable(
            f"{provider}'s certificate did not verify - a proxy is probably inspecting "
            "TLS. See PRICE_TLS_RELAXED."
        )
    return PriceUnavailable(f"Could not reach {provider}. Check the connection.")


def _pct_setting(name):
    """A percentage from settings, as a Decimal. Unreadable reads as zero."""
    try:
        return Decimal(str(getattr(settings, name, "") or "0"))
    except InvalidOperation:
        logger.warning("%s is not a number; treating it as 0 percent.", name)
        return Decimal("0")


def fineness(purity):
    """The fraction of pure gold in a stated purity; 1 when it is not stated.

    Reads what people actually write on a bill - "22K", "22 kt", "916", "995",
    "99.5%" - and treats anything it cannot read as pure, so a purity note
    nobody can parse never quietly marks a holding down.
    """
    text = (purity or "").strip().upper()
    match = re.match(r"(\d+(?:\.\d+)?)", text)
    if not match:
        return ONE

    number = Decimal(match.group(1))
    if "K" in text or number <= PURE_CARATS:  # carats: "22K", "22"
        return min(number / PURE_CARATS, ONE)
    # Fineness, per mille ("916", "999") or per cent ("99.5%").
    return min(number / (Decimal("1000") if number > HUNDRED else HUNDRED), ONE)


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
        # Physical and digital metal has no quote; only a per-gram reference.
        if detail.unit == GoldUnit.GRAM:
            metal = detail.metal or Metal.GOLD
            return {
                "via": "SPOT_REFERENCE",
                "metal": metal,
                "source": ValuationSource.REFERENCE,
                # The reference is the pure metal; this holding may not be.
                "fineness": fineness(detail.purity or DEFAULT_PURITY.get(metal)),
            }
        return {
            "via": None,
            "reason": "A reference metal price is only available per gram.",
        }

    return None


# --- Price groups ---------------------------------------------------------


def plan_key(investment):
    """Which market this holding is priced off, or None if it has none.

    Holdings sharing a key share a price: the same ticker, the same scheme, or
    the same metal. It is the unit of both fetching (one call per group) and
    marking (one rate per group).
    """
    plan = price_plan(investment)
    return _plan_key(plan) if plan and plan.get("via") else None


def group_name(key):
    """The market's plain name, for a heading."""
    kind, _, value = key.partition(":")
    if kind == "METAL":
        return Metal(value).label
    if kind == "NAV":
        return f"Scheme {value}"
    return value


def group_label(key):
    """The name plus what the rate is *of*, for a one-line confirmation."""
    kind, _, value = key.partition(":")
    if kind == "METAL":
        return f"{Metal(value).label} (per gram, pure)"
    return group_name(key)


def peers(investment, scope):
    """Everything in `scope` priced off the same market as `investment`.

    `scope` must already be the caller's visible investments - the rate is a
    market fact, but whose books it may be written into is still an
    authorisation question, and it is answered the same way as every other.
    """
    key = plan_key(investment)
    if key is None:
        return [investment]
    found = [item for item in scope if plan_key(item) == key]
    if not any(item.pk == investment.pk for item in found):
        found.append(investment)
    return found


def to_reference(investment, price_per_unit):
    """The market rate a single holding's own price implies.

    Marking a 22K chain at Rs 13,691/g means the pure-gold rate is Rs 14,936/g,
    which is the figure a 24K coin should then be marked at. Backing it out here
    is what lets a rate be entered on whichever holding is in front of you.
    """
    plan = price_plan(investment) or {}
    return Decimal(price_per_unit) / plan.get("fineness", ONE)


def mark_group(investments, reference, as_of, user, source=ValuationSource.MANUAL):
    """Write one market rate across every holding given, scaled by its purity.

    `reference` is the rate for the pure metal (or simply the quoted price, for
    a listed instrument, whose fineness is 1).
    """
    marked = []
    for investment in investments:
        plan = price_plan(investment) or {}
        price = (Decimal(reference) * plan.get("fineness", ONE)).quantize(Decimal("0.000001"))
        Valuation.objects.update_or_create(
            investment=investment,
            as_of=as_of,
            defaults={"price_per_unit": price, "source": source, "created_by": user},
        )
        marked.append(
            {
                "id": investment.id,
                "name": investment.name,
                "price": price,
                "purity": plan.get("fineness", ONE),
            }
        )
    return marked


def groups_in_scope(investments):
    """Every price group the caller holds something in, with its current rate.

    This is what a "set the gold rate" screen lists: one row per market rather
    than one per holding, because one rate is what the user actually has.
    """
    rows = {}
    for investment in investments:
        key = plan_key(investment)
        if key is None:
            continue
        row = rows.setdefault(
            key,
            {
                "key": key,
                "name": group_name(key),
                "label": group_label(key),
                "kind": key.partition(":")[0],
                # Which metal, so the UI can default to how it is quoted here:
                # gold by 10 grams, silver by the kilogram.
                "metal": key.partition(":")[2] if key.startswith("METAL:") else None,
                "holdings": 0,
                "names": [],
                "reference": None,
                "as_of": None,
                "source": None,
            },
        )
        row["holdings"] += 1
        row["names"].append(investment.name)

        # The freshest mark in the group, expressed as the shared rate.
        latest = next(iter(investment.valuations.all()), None)
        if latest and (row["as_of"] is None or latest.as_of > row["as_of"]):
            row["as_of"] = latest.as_of
            row["reference"] = to_reference(investment, latest.price_per_unit).quantize(
                Decimal("0.0001")
            )
            row["source"] = latest.source
    return sorted(rows.values(), key=lambda row: (row["kind"] != "METAL", row["label"]))


def priceable(investments):
    """The open holdings a rate can be written onto."""
    return [
        item
        for item in investments
        if item.status == Status.ACTIVE and item.category != Category.FIXED_DEPOSIT
    ]


def fetch_quote(ticker):
    """One live quote. Raises PriceUnavailable rather than returning junk."""
    request = urllib.request.Request(
        QUOTE_URL.format(ticker=urllib.parse.quote(ticker)),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=_tls()) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PriceUnavailable(f"{ticker} was not found on Yahoo Finance.") from exc
        if exc.code == 429:
            raise PriceUnavailable("Yahoo Finance is rate limiting us. Try again shortly.") from exc
        raise PriceUnavailable(f"Yahoo Finance returned an error for {ticker}.") from exc
    except urllib.error.URLError as exc:
        raise _unreachable(exc, "Yahoo Finance") from exc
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
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=_tls()) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PriceUnavailable(f"Scheme {scheme_code} was not found in the NAV feed.") from exc
        raise PriceUnavailable("The NAV feed returned an error.") from exc
    except urllib.error.URLError as exc:
        raise _unreachable(exc, "the NAV feed") from exc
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
        with urllib.request.urlopen(
            request, timeout=TIMEOUT_SECONDS * 3, context=_tls()
        ) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise PriceUnavailable(f"Scheme {scheme_code} was not found in the NAV feed.") from exc
        raise PriceUnavailable("The NAV feed returned an error.") from exc
    except urllib.error.URLError as exc:
        raise _unreachable(exc, "the NAV feed") from exc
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


def fetch_spot_reference_per_gram(metal=Metal.GOLD):
    """Indicative INR per gram of pure metal, landed in India.

    International spot is the world price of the metal, and on its own it is
    *not* what it costs here - it reads roughly 9% low. Metal imported into
    India attracts customs duty and selling it attracts GST, so the landed
    price is spot plus both. Those rates live in settings because the Finance
    Act moves them; see COMMODITY_IMPORT_DUTY_PCT in config/settings.py.

    Still indicative, and still stored as REFERENCE: it carries no making
    charge, and a jeweller buying back from you will pay less than this.
    """
    ticker = SPOT_TICKERS.get(metal)
    if ticker is None:
        raise PriceUnavailable(f"No spot price source is configured for {metal}.")

    spot = fetch_quote(ticker)
    if spot["currency"] and spot["currency"] != "USD":
        raise PriceUnavailable("The spot quote was not in USD; refusing to convert it.")

    rate = fetch_quote(USD_INR_TICKER)
    if rate["price"] <= 0:
        raise PriceUnavailable("Could not read a USD-INR rate.")

    duty = _pct_setting("COMMODITY_IMPORT_DUTY_PCT")
    gst = _pct_setting("COMMODITY_GST_PCT")
    premium = _pct_setting("COMMODITY_LOCAL_PREMIUM_PCT")

    spot_per_gram = spot["price"] * rate["price"] / GRAMS_PER_TROY_OUNCE
    landed = (
        spot_per_gram
        * (ONE + duty / HUNDRED)
        * (ONE + gst / HUNDRED)
        * (ONE + premium / HUNDRED)
    )
    return {
        "price": landed.quantize(Decimal("0.0001")),
        "currency": "INR",
        "metal": metal,
        "usd_per_ounce": spot["price"],
        "usd_inr": rate["price"],
        "spot_per_gram": spot_per_gram.quantize(Decimal("0.0001")),
        "import_duty_pct": duty,
        "gst_pct": gst,
        "local_premium_pct": premium,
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

        # One lookup serves every holding on it, but purity is per holding: a
        # 22K chain is worth 22/24 of the pure-metal reference per gram.
        price = result["price"]
        purity = plan.get("fineness", ONE)
        if purity != ONE:
            price = (price * purity).quantize(Decimal("0.0001"))

        previous = investment.valuations.all()[:1]
        previous_price = previous[0].price_per_unit if previous else None

        # One mark per day: a fresh price supersedes anything already set today.
        Valuation.objects.update_or_create(
            investment=investment,
            as_of=as_of,
            defaults={
                "price_per_unit": price,
                "source": plan["source"],
                "created_by": user,
            },
        )
        updated.append(
            {
                "id": investment.id,
                "name": investment.name,
                "ticker": (
                    plan.get("ticker")
                    or plan.get("scheme_code")
                    or f"{Metal(plan['metal']).label.lower()} (per gram)"
                ),
                "price": price,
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
    "SPOT_REFERENCE": "spot reference price",
}


def _plan_key(plan):
    """The price group: one lookup, and one rate, per distinct market.

    A string rather than a tuple because it also crosses the wire - the "set
    one rate for all my gold" endpoint addresses a group by this key.
    """
    if plan["via"] == "TICKER":
        return f"TICKER:{plan['ticker']}"
    if plan["via"] == "NAV":
        return f"NAV:{plan['scheme_code']}"
    return f"METAL:{plan.get('metal', Metal.GOLD)}"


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
            jobs[key] = lambda p=plan: fetch_spot_reference_per_gram(p["metal"])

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
