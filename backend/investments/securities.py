"""Keeping holdings and the security master in step.

`import_securities` downloads the exchanges' lists; this module is what the
rest of the app uses to act on them - moving holdings onto a renamed ticker,
and refreshing the master from the Refresh button when it has gone stale.
"""

import logging
import threading
import time
from datetime import timedelta
from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.db import connection

from .models import GoldDetail, MutualFundDetail, Security, SecurityKind, StockDetail, StockExchange

logger = logging.getLogger(__name__)

#: Touched at the end of every full `import_securities` run.
#: ponytail: a file is per host; with several app hosts make it a database row
#: or a shared cache key so one host's refresh counts for all.
STAMP = settings.BASE_DIR / "var" / "securities_refreshed"

STALE_AFTER = timedelta(days=1)

_refreshing = threading.Lock()


def sync_holdings(investment_ids=None):
    """Bring holdings in line with the listings they point at.

    Two jobs. A holding with no ISIN is identified from what it recorded -
    a BSE scrip code an Upstox tradebook put where the ticker belongs, or an
    exact ticker on its own exchange - and only blanks are filled. A holding
    *with* an ISIN follows it: when the company changes ticker, the holding's
    ticker and exchange move with it so its price keeps fetching. The
    holding's own name is never touched; the detail page shows the current
    listed name beside it.

    `investment_ids` limits it to those holdings - the Refresh button passes
    the caller's scoped holdings, never anyone else's. Returns
    `(filled, followed)`.
    """
    filled = followed = 0

    def scoped(queryset):
        if investment_ids is None:
            return queryset
        return queryset.filter(investment_id__in=investment_ids)

    rows = list(
        Security.objects.filter(kind__in=[SecurityKind.EQUITY, SecurityKind.ETF])
        # Inactive first and BSE before NSE, so in the maps below an active
        # NSE listing wins over a retired or BSE-only row for the same key.
        .order_by("is_active", "exchange")
    )
    listed = {(s.symbol, s.exchange, s.kind): s for s in rows}
    by_code = {s.bse_code: s for s in rows if s.bse_code and s.kind == SecurityKind.EQUITY}
    by_isin = {s.isin: s for s in rows if s.isin and s.is_active}

    stocks = []
    for detail in scoped(StockDetail.objects.all()):
        symbol = detail.symbol.strip().upper()
        if not detail.isin:
            # Only an all-digit symbol is read as a scrip code, so this can
            # never overwrite a ticker somebody typed.
            match = by_code.get(symbol) if symbol.isdigit() else None
            match = match or listed.get((symbol, detail.exchange, SecurityKind.EQUITY))
            if match and match.isin:
                detail.isin = match.isin
                detail.symbol, detail.exchange = match.symbol, match.exchange
                stocks.append(detail)
                filled += 1
            continue
        match = by_isin.get(detail.isin.upper())
        if match and match.symbol != symbol:
            detail.symbol, detail.exchange = match.symbol, match.exchange
            stocks.append(detail)
            followed += 1
    if stocks:
        StockDetail.objects.bulk_update(stocks, ["isin", "symbol", "exchange"], batch_size=200)

    # Gold ETFs and bonds are quoted on NSE (see prices.price_plan).
    golds = []
    for detail in scoped(GoldDetail.objects.exclude(symbol="")):
        symbol = detail.symbol.strip().upper()
        if not detail.isin:
            match = listed.get((symbol, StockExchange.NSE, SecurityKind.ETF)) or listed.get(
                (symbol, StockExchange.NSE, SecurityKind.EQUITY)
            )
            if match and match.isin:
                detail.isin = match.isin
                golds.append(detail)
                filled += 1
            continue
        match = by_isin.get(detail.isin.upper())
        if match and match.exchange == StockExchange.NSE and match.symbol != symbol:
            detail.symbol = match.symbol
            golds.append(detail)
            followed += 1
    if golds:
        GoldDetail.objects.bulk_update(golds, ["isin", "symbol"], batch_size=200)

    schemes = {s.symbol: s for s in Security.objects.filter(kind=SecurityKind.MF_SCHEME)}
    funds = []
    for detail in scoped(MutualFundDetail.objects.filter(isin="").exclude(scheme_code="")):
        match = schemes.get(detail.scheme_code.strip())
        if match and match.isin:
            detail.isin = match.isin
            funds.append(detail)
    if funds:
        MutualFundDetail.objects.bulk_update(funds, ["isin"], batch_size=200)
        filled += len(funds)

    return filled, followed


def mark_refreshed():
    STAMP.parent.mkdir(parents=True, exist_ok=True)
    STAMP.touch()


def list_age():
    """How long since the master was last fully refreshed, or None if never."""
    try:
        return timedelta(seconds=time.time() - STAMP.stat().st_mtime)
    except FileNotFoundError:
        return None


def refresh_list_if_stale(max_age=STALE_AFTER):
    """Start a background refresh of the master if it is older than `max_age`.

    Returns True when one was started. The caller does not wait: the download
    takes about a minute, and the prices it is refreshing do not depend on it.

    ponytail: an in-process thread. It dies with the server if that restarts
    mid-run (the next stale click simply tries again), and two app processes
    could each start one. Move it to a job queue or a scheduled task once the
    app runs more than one worker.
    """
    if not getattr(settings, "SECURITIES_AUTO_REFRESH", True):
        return False
    age = list_age()
    if age is not None and age < max_age:
        return False
    if not _refreshing.acquire(blocking=False):
        return False  # one is already running

    def run():
        try:
            call_command("import_securities", stdout=StringIO(), stderr=StringIO())
            logger.info("Security master refreshed in the background")
        except Exception:
            logger.exception("Background security master refresh failed")
        finally:
            connection.close()
            _refreshing.release()

    threading.Thread(target=run, name="securities-refresh", daemon=True).start()
    return True
