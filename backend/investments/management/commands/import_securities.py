"""Refresh the local lookup tables that let people search by name.

Four sources, all free and key-less:

    equity   NSE main board + SME lists   symbol, company name, ISIN
    etf      NSE ETF list                 symbol, fund name, ISIN  (gold ETFs live here)
    mf       AMFI scheme list             scheme code, scheme name, ISIN, fund house
    bse      BSE daily bhavcopy           scrip code, ticker, name, ISIN

Mirroring them locally means "type Infosys" or "type Parag Parikh" is one
indexed query against our own database instead of an outbound call on every
keystroke, and the same record supplies the identifier the price feed needs.

A listing is identified by its ISIN, not its ticker: a company that renames
itself or changes symbol keeps its ISIN, so its row is updated in place and the
holdings on it follow (see `_sync_holdings`). A company listed on both
exchanges is one row, the NSE one, carrying its BSE scrip code; a BSE-only
company is a row of its own with `exchange=BSE`.

Reference data, so re-running is safe and expected.

    manage.py import_securities                 # all four
    manage.py import_securities --only mf       # just fund schemes
    manage.py import_securities --only bse      # just the BSE scrip codes
    manage.py import_securities --dry-run
"""

import csv
import io
import json
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from investments import securities
from investments.models import Security, SecurityKind, StockExchange

NSE_EQUITY_LIST = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_EQUITY_FALLBACK = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_SME_LIST = "https://nsearchives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
NSE_SME_FALLBACK = "https://archives.nseindia.com/emerge/corporates/content/SME_EQUITY_L.csv"
NSE_ETF_LIST = "https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv"
NSE_ETF_FALLBACK = "https://archives.nseindia.com/content/equities/eq_etfseclist.csv"

# AMFI's own NAVAll.txt serves an incomplete certificate chain, which this
# client correctly refuses. Disabling TLS verification for financial reference
# data is not an option, so we read AMFI's data from a mirror that presents a
# valid certificate. Swap this back to AMFI directly if their chain is fixed.
AMFI_SCHEME_LIST = "https://api.mfapi.in/mf"

# BSE's daily bhavcopy: every share that traded that day, with its scrip code,
# ticker, name and ISIN. An Upstox tradebook writes the scrip code where a ticker
# belongs, so without this those trades cannot be priced and will not reconcile
# against a file from any other broker. (BSE's scrip-list API answers 403 to
# scripts; the bhavcopy is a plain file download.)
BSE_BHAVCOPY = (
    "https://www.bseindia.com/download/BhavCopy/Equity/"
    "BhavCopy_BSE_CM_0_0_0_{day:%Y%m%d}_F_0000.CSV"
)
#: No file on weekends and holidays, so look back far enough to cover a long break.
BSE_LOOKBACK_DAYS = 7

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT_SECONDS = 120


def _pick(row, *names):
    """Read a column whatever spacing or casing the file happens to use."""
    def norm(text):
        return text.strip().upper().replace(" ", "").replace("_", "")

    wanted = {norm(name) for name in names}
    for key, value in row.items():
        if key and norm(key) in wanted:
            return (value or "").strip()
    return ""


def fetch(url, *, as_json=False, headers=None):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "*/*", **(headers or {})}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        payload = response.read()
    if as_json:
        return json.loads(payload)
    # NSE files are not consistently UTF-8; cp1252 covers the stray dashes.
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise CommandError(f"Could not decode the file at {url}.")


def fetch_first(urls, *, as_json=False, on_error=None, headers=None):
    for url in urls:
        try:
            return fetch(url, as_json=as_json, headers=headers)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
            if on_error:
                on_error(url, exc)
    return None


class Command(BaseCommand):
    help = "Refresh the equity, ETF and mutual fund lookup tables."

    #: `bse` runs last: it matches on the ISINs the first two put there.
    SOURCES = ("equity", "etf", "mf", "bse")

    def add_arguments(self, parser):
        parser.add_argument("--only", choices=self.SOURCES, help="Import a single source.")
        parser.add_argument("--file", help="Local file for the single source given by --only.")
        parser.add_argument("--dry-run", action="store_true", help="Report without writing.")

    def handle(self, *args, **options):
        if options["file"] and not options["only"]:
            raise CommandError("--file needs --only, so it is clear which source it replaces.")

        sources = (options["only"],) if options["only"] else self.SOURCES
        self.dry_run = options["dry_run"]
        any_success = False

        for source in sources:
            handler = getattr(self, f"_import_{source}")
            try:
                if handler(options["file"] if options["only"] else None):
                    any_success = True
            except CommandError:
                raise
            except Exception as exc:  # one bad source must not lose the others
                self.stderr.write(self.style.ERROR(f"{source}: {exc}"))

        if not any_success:
            raise CommandError("No source could be imported. Nothing was written.")

        if self.dry_run:
            return
        filled, followed = securities.sync_holdings()
        if followed:
            self.stdout.write(
                self.style.SUCCESS(f"Moved {followed} holdings to their listing's new ticker.")
            )
        if filled:
            self.stdout.write(
                self.style.SUCCESS(f"Filled in the identifier for {filled} existing holdings.")
            )
        # Only a full, networked run counts as "the list is current".
        if not options["only"]:
            securities.mark_refreshed()

    # --- sources ----------------------------------------------------------

    def _import_equity(self, local_file=None):
        raw = self._read(local_file, [NSE_EQUITY_LIST, NSE_EQUITY_FALLBACK], "NSE equity list")
        if raw is None:
            return False
        # The SME board is a separate file with the same shape. A local file
        # stands for the whole list, so it is not topped up from the network.
        sme = None if local_file else self._read(None, [NSE_SME_LIST, NSE_SME_FALLBACK], "NSE SME list")

        parsed = {}
        for text in (raw, sme or ""):
            for row in csv.DictReader(io.StringIO(text)):
                symbol = _pick(row, "SYMBOL").upper()
                name = _pick(row, "NAME OF COMPANY")
                if symbol and name:
                    parsed[symbol] = {
                        "name": name,
                        "isin": _pick(row, "ISIN NUMBER").upper(),
                        "series": _pick(row, "SERIES").upper()[:4],
                        "issuer": "",
                        "exchange": StockExchange.NSE,
                    }
        # Retiring on a partial read would hide every SME share for a day just
        # because one download failed.
        return self._store(
            "equity", SecurityKind.EQUITY, parsed, retire=bool(local_file or sme)
        )

    def _import_etf(self, local_file=None):
        raw = self._read(local_file, [NSE_ETF_LIST, NSE_ETF_FALLBACK], "NSE ETF list")
        if raw is None:
            return False

        parsed = {}
        for row in csv.DictReader(io.StringIO(raw)):
            symbol = _pick(row, "Symbol").upper()
            name = _pick(row, "SecurityName", "Security Name") or _pick(row, "Underlying")
            if symbol and name:
                parsed[symbol] = {
                    "name": name,
                    "isin": _pick(row, "ISINNumber", "ISIN Number").upper(),
                    "series": "",
                    "issuer": _pick(row, "Underlying"),
                    "exchange": StockExchange.NSE,
                }
        return self._store("etf", SecurityKind.ETF, parsed)

    def _import_mf(self, local_file=None):
        if local_file:
            rows = json.loads(Path(local_file).read_text(encoding="utf-8"))
        else:
            self.stdout.write(f"Downloading {AMFI_SCHEME_LIST}")
            rows = fetch_first(
                [AMFI_SCHEME_LIST],
                as_json=True,
                on_error=lambda url, exc: self.stderr.write(self.style.WARNING(f"  failed: {exc}")),
            )
        if not rows:
            self.stderr.write(self.style.WARNING("Could not load the mutual fund scheme list."))
            return False

        parsed = {}
        for row in rows:
            code = str(row.get("schemeCode") or "").strip()
            name = (row.get("schemeName") or "").strip()
            isin = (row.get("isinGrowth") or row.get("isinDivReinvestment") or "").strip()
            # Schemes with no ISIN are long-dead legacy plans; keeping them
            # would bury the funds people actually hold in the dropdown.
            if code and name and isin:
                parsed[code] = {
                    "name": name,
                    "isin": isin.upper()[:12],
                    "series": "",
                    "issuer": (row.get("fundHouse") or "").strip()[:140],
                    "exchange": "",
                }
        return self._store("mf", SecurityKind.MF_SCHEME, parsed)

    def _import_bse(self, local_file=None):
        """BSE scrip codes onto NSE listings, and a row for each BSE-only share.

        A company on both exchanges stays one row - the NSE one, which is what
        prices - with its BSE scrip code added, matched on ISIN. A second row
        would only double the name in the search dropdown. A company found only
        on BSE gets a row of its own, so it can be searched, priced and matched
        by its scrip code.
        """
        raw = self._read_bhavcopy(local_file)
        if raw is None:
            self.stderr.write(self.style.WARNING("Could not load a BSE bhavcopy."))
            return False

        listings = {}
        for row in csv.DictReader(io.StringIO(raw)):
            isin = _pick(row, "ISIN").upper()[:12]
            code = _pick(row, "FinInstrmId")[:8]
            symbol = _pick(row, "TckrSymb").upper()[:32]
            name = _pick(row, "FinInstrmNm")[:200]
            # The bhavcopy is every cash-market instrument - bonds, government
            # securities, fund units, InvITs - all typed "STK". An Indian ISIN
            # says which: issuer type E (company) or 9 (partly paid), and
            # security type 01 for equity shares. Anything else is not a share.
            is_share = isin[:3] in ("INE", "IN9") and isin[7:9] == "01"
            if is_share and code and symbol and name:
                listings[isin] = {
                    "bse_code": code,
                    "symbol": symbol,
                    "name": name,
                    "series": _pick(row, "SctySrs").upper()[:4],
                }

        self.stdout.write(f"  bse: read {len(listings)} listings")
        if not listings:
            return False
        if self.dry_run:
            for isin in list(listings)[:3]:
                self.stdout.write(f"    {isin}: {listings[isin]}")
            return True

        created, updated, coded = self._sync_bse(listings)
        self.stdout.write(
            self.style.SUCCESS(
                f"  bse: {coded} NSE listings given a scrip code, "
                f"{created} BSE-only added, {updated} BSE-only updated"
            )
        )
        return True

    def _read_bhavcopy(self, local_file):
        if local_file:
            return self._read(local_file, [], "BSE bhavcopy")
        today = date.today()
        urls = [BSE_BHAVCOPY.format(day=today - timedelta(days=back)) for back in range(BSE_LOOKBACK_DAYS)]
        self.stdout.write("Downloading the latest BSE bhavcopy")
        for url in urls:
            # Without a Referer, BSE answers with a block page rather than its
            # data, and a day with no file (weekend, holiday) can come back as an
            # ordinary page too - so a response only counts if it is the file.
            raw = fetch_first([url], headers={"Referer": "https://www.bseindia.com/"})
            if raw and "FinInstrmId" in raw[:500]:
                self.stdout.write(f"  using {url.rsplit('/', 1)[-1]}")
                return raw
        return None

    @transaction.atomic
    def _sync_bse(self, listings):
        listed = list(Security.objects.filter(kind__in=[SecurityKind.EQUITY, SecurityKind.ETF]))
        on_nse = {s.isin: s for s in listed if s.exchange == StockExchange.NSE and s.isin}
        bse_only = [s for s in listed if s.exchange == StockExchange.BSE and s.kind == SecurityKind.EQUITY]
        bse_by_symbol = {s.symbol: s for s in bse_only}
        bse_by_isin = {s.isin: s for s in bse_only if s.isin}
        fields = ("symbol", "name", "isin", "series", "bse_code")

        coded, to_create, to_update = [], [], []
        for isin, values in listings.items():
            nse = on_nse.get(isin)
            if nse is not None:
                if nse.bse_code != values["bse_code"]:
                    nse.bse_code = values["bse_code"]
                    coded.append(nse)
                # Was BSE-only, now on NSE too: the NSE row takes over.
                stale = bse_by_isin.get(isin)
                if stale is not None and stale.is_active:
                    stale.is_active = False
                    to_update.append(stale)
                continue

            # Ticker first, then ISIN - the same order `_sync` uses, so a renamed
            # share moves its own row rather than colliding with another.
            security = bse_by_symbol.get(values["symbol"]) or bse_by_isin.get(isin)
            if security is None:
                security = Security(
                    kind=SecurityKind.EQUITY, exchange=StockExchange.BSE, isin=isin, is_active=True,
                    **{f: values[f] for f in fields if f != "isin"},
                )
                bse_by_symbol[security.symbol] = security
                to_create.append(security)
                continue
            if security.pk is None:
                continue  # the file lists one ticker twice; the first one stands
            current = {**values, "isin": isin}
            if any(getattr(security, f) != current[f] for f in fields) or not security.is_active:
                for field in fields:
                    setattr(security, field, current[field])
                security.is_active = True
                to_update.append(security)

        Security.objects.bulk_update(coded, ["bse_code"], batch_size=500)
        Security.objects.bulk_create(to_create, batch_size=500)
        Security.objects.bulk_update(to_update, [*fields, "is_active"], batch_size=500)
        # ponytail: a BSE run never retires anything. The bhavcopy only lists
        # what traded that day, so one quiet day would hide every illiquid share.
        # Retire after N consecutive absent days if delisted names start to clutter search.
        return len(to_create), len(to_update), len(coded)

    # --- shared -----------------------------------------------------------

    def _read(self, local_file, urls, label):
        if local_file:
            path = Path(local_file)
            if not path.exists():
                raise CommandError(f"No such file: {path}")
            return path.read_text(encoding="utf-8-sig", errors="replace")

        self.stdout.write(f"Downloading {label}")
        raw = fetch_first(
            urls, on_error=lambda url, exc: self.stderr.write(self.style.WARNING(f"  failed: {exc}"))
        )
        if raw is None:
            self.stderr.write(
                self.style.WARNING(
                    f"Could not download the {label}. If this network blocks it, pass "
                    f"--only <source> --file <path>."
                )
            )
        return raw

    def _store(self, label, kind, parsed, retire=True):
        if not parsed:
            self.stderr.write(self.style.WARNING(f"{label}: no usable rows; nothing written."))
            return False

        self.stdout.write(f"  {label}: read {len(parsed)} listings")
        if self.dry_run:
            for symbol in list(parsed)[:3]:
                self.stdout.write(f"    {symbol}: {parsed[symbol]}")
            return True

        created, updated, retired = self._sync(kind, parsed, retire=retire)
        self.stdout.write(
            self.style.SUCCESS(
                f"  {label}: {created} added, {updated} updated, {retired} no longer listed"
            )
        )
        return True

    @transaction.atomic
    def _sync(self, kind, parsed, retire=True):
        """Upsert one source's listings. Every row in `parsed` shares one exchange."""
        exchange = next(iter(parsed.values()))["exchange"]
        rows = list(Security.objects.filter(kind=kind, exchange=exchange))
        by_symbol = {security.symbol: security for security in rows}
        by_isin = {security.isin: security for security in rows if security.isin}
        fields = ("symbol", "name", "isin", "series", "issuer", "exchange")

        claimed, to_create, to_update = set(), [], []
        for symbol, values in parsed.items():
            values = {**values, "symbol": symbol}
            # The ticker first; failing that the ISIN, which is what survives a
            # rename - so a share that changed symbol updates its own row in
            # place instead of being retired and re-added as a stranger.
            security = by_symbol.get(symbol)
            if security is None and values["isin"]:
                security = by_isin.get(values["isin"])
                if security is not None and (security.pk in claimed or security.symbol in parsed):
                    security = None  # that row is still listed under its own ticker
            if security is None:
                to_create.append(Security(kind=kind, is_active=True, **values))
                continue
            claimed.add(security.pk)

            if any(getattr(security, f) != values[f] for f in fields) or not security.is_active:
                for field in fields:
                    setattr(security, field, values[field])
                security.is_active = True
                to_update.append(security)

        if to_update:
            Security.objects.bulk_update(to_update, [*fields, "is_active"], batch_size=500)
        Security.objects.bulk_create(to_create, batch_size=500)

        # Delisted or wound-up names are kept but flagged: a holding may still
        # reference one, and its history has to stay readable. Only this
        # source's exchange is in question - an NSE list says nothing about BSE.
        retired = 0
        if retire:
            retired = (
                Security.objects.filter(kind=kind, exchange=exchange, is_active=True)
                .exclude(symbol__in=parsed.keys())
                .update(is_active=False)
            )
        return len(to_create), len(to_update), retired
