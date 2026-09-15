"""Refresh the local lookup tables that let people search by name.

Three sources, all free and key-less:

    equity   NSE equity list      symbol, company name, ISIN
    etf      NSE ETF list         symbol, fund name, ISIN  (gold ETFs live here)
    mf       AMFI scheme list     scheme code, scheme name, ISIN, fund house
    bse      BSE scrip list       BSE scrip code, matched onto the above by ISIN

Mirroring them locally means "type Infosys" or "type Parag Parikh" is one
indexed query against our own database instead of an outbound call on every
keystroke, and the same record supplies the identifier the price feed needs.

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
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from investments.models import (
    GoldDetail,
    MutualFundDetail,
    Security,
    SecurityKind,
    StockDetail,
    StockExchange,
)

NSE_EQUITY_LIST = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_EQUITY_FALLBACK = "https://archives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_ETF_LIST = "https://nsearchives.nseindia.com/content/equities/eq_etfseclist.csv"
NSE_ETF_FALLBACK = "https://archives.nseindia.com/content/equities/eq_etfseclist.csv"

# AMFI's own NAVAll.txt serves an incomplete certificate chain, which this
# client correctly refuses. Disabling TLS verification for financial reference
# data is not an option, so we read AMFI's data from a mirror that presents a
# valid certificate. Swap this back to AMFI directly if their chain is fixed.
AMFI_SCHEME_LIST = "https://api.mfapi.in/mf"

# BSE's own list of active equities. We want one column from it: the scrip code.
# An Upstox tradebook writes that number where a ticker belongs, so without this
# mapping those trades cannot be priced and will not reconcile against a file
# from any other broker.
BSE_SCRIP_LIST = (
    "https://api.bseindia.com/BseIndiaAPI/api/ListofScripData/w"
    "?Group=&Scripcode=&industry=&segment=Equity&status=Active"
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT_SECONDS = 120


def _pick(row, *names):
    """Read a column whatever spacing or casing the file happens to use."""
    wanted = {name.upper().replace(" ", "") for name in names}
    for key, value in row.items():
        if key and key.strip().upper().replace(" ", "") in wanted:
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

        if not self.dry_run:
            self._backfill_identifiers()

    # --- sources ----------------------------------------------------------

    def _import_equity(self, local_file=None):
        raw = self._read(local_file, [NSE_EQUITY_LIST, NSE_EQUITY_FALLBACK], "NSE equity list")
        if raw is None:
            return False

        parsed = {}
        for row in csv.DictReader(io.StringIO(raw)):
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
        return self._store("equity", SecurityKind.EQUITY, parsed)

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
        """Annotate the listings we already have with their BSE scrip code.

        Deliberately not a fourth set of rows. A BSE listing of Infosys is the
        same company as the NSE one, and a second row would only double every
        name in the search dropdown; the NSE row is also the one that prices.
        So this adds a column to what is there, matched on ISIN, and creates
        nothing.
        """
        if local_file:
            rows = json.loads(Path(local_file).read_text(encoding="utf-8"))
        else:
            self.stdout.write(f"Downloading {BSE_SCRIP_LIST}")
            rows = fetch_first(
                [BSE_SCRIP_LIST],
                as_json=True,
                # Without a Referer, BSE answers 200 with a block page rather than
                # its data, which reads as success right up until the JSON fails.
                headers={"Referer": "https://www.bseindia.com/"},
                on_error=lambda url, exc: self.stderr.write(self.style.WARNING(f"  failed: {exc}")),
            )
        if not rows:
            self.stderr.write(self.style.WARNING("Could not load the BSE scrip list."))
            return False

        by_isin = {}
        for row in rows:
            isin = str(row.get("ISIN_NUMBER") or "").strip().upper()
            code = str(row.get("SCRIP_CD") or "").strip()
            if isin and code:
                by_isin.setdefault(isin, code[:8])

        self.stdout.write(f"  bse: read {len(by_isin)} scrip codes")
        if self.dry_run:
            for isin in list(by_isin)[:3]:
                self.stdout.write(f"    {isin}: {by_isin[isin]}")
            return True

        changed = []
        for security in Security.objects.exclude(isin="").only("id", "isin", "bse_code"):
            code = by_isin.get(security.isin.upper(), "")
            if code and security.bse_code != code:
                security.bse_code = code
                changed.append(security)
        Security.objects.bulk_update(changed, ["bse_code"], batch_size=500)
        self.stdout.write(self.style.SUCCESS(f"  bse: {len(changed)} listings given a scrip code"))
        return True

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

    def _store(self, label, kind, parsed):
        if not parsed:
            self.stderr.write(self.style.WARNING(f"{label}: no usable rows; nothing written."))
            return False

        self.stdout.write(f"  {label}: read {len(parsed)} listings")
        if self.dry_run:
            for symbol in list(parsed)[:3]:
                self.stdout.write(f"    {symbol}: {parsed[symbol]}")
            return True

        created, updated, retired = self._sync(kind, parsed)
        self.stdout.write(
            self.style.SUCCESS(
                f"  {label}: {created} added, {updated} updated, {retired} no longer listed"
            )
        )
        return True

    @transaction.atomic
    def _sync(self, kind, parsed):
        existing = {
            security.symbol: security for security in Security.objects.filter(kind=kind)
        }
        fields = ("name", "isin", "series", "issuer", "exchange")

        to_create, to_update = [], []
        for symbol, values in parsed.items():
            security = existing.get(symbol)
            if security is None:
                to_create.append(Security(symbol=symbol, kind=kind, is_active=True, **values))
                continue

            if any(getattr(security, f) != values[f] for f in fields) or not security.is_active:
                for field in fields:
                    setattr(security, field, values[field])
                security.is_active = True
                to_update.append(security)

        Security.objects.bulk_create(to_create, batch_size=500)
        if to_update:
            Security.objects.bulk_update(to_update, [*fields, "is_active"], batch_size=500)

        # Delisted or wound-up names are kept but flagged: a holding may still
        # reference one, and its history has to stay readable.
        retired = (
            Security.objects.filter(kind=kind, is_active=True)
            .exclude(symbol__in=parsed.keys())
            .update(is_active=False)
        )
        return len(to_create), len(to_update), retired

    def _backfill_identifiers(self):
        """Fill in identifiers on holdings entered before these tables existed.

        Matched on what those rows already recorded, and only blanks are filled -
        nothing the user typed is overwritten.
        """
        filled = 0

        listed = {
            (s.symbol, s.kind): s
            for s in Security.objects.filter(kind__in=[SecurityKind.EQUITY, SecurityKind.ETF])
        }

        # A holding imported from an Upstox tradebook carries the BSE scrip code
        # where its ticker belongs, which prices nothing. Only an all-digit symbol
        # is rewritten, so this can never overwrite a ticker somebody typed.
        by_code = {
            s.bse_code: s
            for s in Security.objects.filter(kind=SecurityKind.EQUITY).exclude(bse_code="")
        }
        coded = []
        for detail in StockDetail.objects.filter(isin=""):
            if not detail.symbol.strip().isdigit():
                continue
            match = by_code.get(detail.symbol.strip())
            if match and match.isin:
                detail.isin = match.isin
                detail.symbol = match.symbol[:32]
                coded.append(detail)
        if coded:
            StockDetail.objects.bulk_update(coded, ["isin", "symbol"], batch_size=200)
            filled += len(coded)

        stocks = []
        for detail in StockDetail.objects.filter(isin=""):
            match = listed.get((detail.symbol.strip().upper(), SecurityKind.EQUITY))
            if match and match.isin:
                detail.isin = match.isin
                stocks.append(detail)
        if stocks:
            StockDetail.objects.bulk_update(stocks, ["isin"], batch_size=200)
            filled += len(stocks)

        golds = []
        for detail in GoldDetail.objects.filter(isin="").exclude(symbol=""):
            symbol = detail.symbol.strip().upper()
            match = listed.get((symbol, SecurityKind.ETF)) or listed.get(
                (symbol, SecurityKind.EQUITY)
            )
            if match and match.isin:
                detail.isin = match.isin
                golds.append(detail)
        if golds:
            GoldDetail.objects.bulk_update(golds, ["isin"], batch_size=200)
            filled += len(golds)

        schemes = {s.symbol: s for s in Security.objects.filter(kind=SecurityKind.MF_SCHEME)}
        funds = []
        for detail in MutualFundDetail.objects.filter(isin="").exclude(scheme_code=""):
            match = schemes.get(detail.scheme_code.strip())
            if match and match.isin:
                detail.isin = match.isin
                funds.append(detail)
        if funds:
            MutualFundDetail.objects.bulk_update(funds, ["isin"], batch_size=200)
            filled += len(funds)

        if filled:
            self.stdout.write(
                self.style.SUCCESS(f"Filled in the identifier for {filled} existing holdings.")
            )
