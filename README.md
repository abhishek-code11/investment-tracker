# Investment Tracker

A private, mobile-first investment tracker for one or many households. A super admin manages the
families; each family has its own admin who sees that family's portfolios; every member signs in
and sees only their own.

Supports **stocks, mutual funds, fixed deposits and gold**, with purchases, partial sales,
manual price marks, returns, holding periods, category reports and a family-wide admin view.

---

## Contents

- [Architecture](#architecture)
- [Data model](#data-model)
- [Authentication and authorisation](#authentication-and-authorisation)
- [Look and feel](#look-and-feel)
- [Financial calculations](#financial-calculations)
- [Finding what you hold](#finding-what-you-hold)
- [Live prices](#live-prices)
- [Correcting and selling](#correcting-and-selling)
- [Copying instead of retyping](#copying-instead-of-retyping)
- [SIPs](#sips)
- [Performance report](#performance-report)
- [Churn report](#churn-report)
- [API](#api)
- [Setup](#setup)
- [Environment variables](#environment-variables)
- [Tests](#tests)
- [Production deployment](#production-deployment)
- [Security notes](#security-notes)
- [What version 1 does not do](#what-version-1-does-not-do)

---

## Architecture

```
React 18 (Vite, plain JS) ──fetch, credentials: include──> Django 5 + DRF ──> PostgreSQL 14+
        :5173                    session cookie + CSRF            :8000
        │                                                             │
        └── /api proxied to :8000 in dev, so the browser              └── all money maths
            sees a single origin exactly as in production                 happens here
```

Two deliberate choices shape everything else:

**The backend owns every number.** The frontend never computes a gain, a return percentage or a
holding period — it renders what the API sends. Amounts cross the wire as decimal *strings*
(never JSON floats) and are formatted for display only. A sale preview in the UI is explicitly
labelled an estimate; the authoritative figure is calculated and stored server-side on confirm.

**Money is a ledger, not a column.** An investment has no `current_amount` field to overwrite.
Positions are derived by replaying an append-only transaction log, which is what makes partial
sales, SIPs and non-destructive edits work without a schema change.

```
backend/
  config/         settings, URLs, error envelope, JSON renderer
  accounts/       custom user model, roles, auth + user-management API
  investments/
    models.py     Investment, Transaction, Valuation, 4 detail models
    metrics.py    the calculation engine (no I/O, fully unit-tested)
    reports.py    aggregation for dashboard and reports
    serializers.py / views.py / urls.py
    prices.py     live prices: Yahoo quotes, AMFI NAV, gold reference
    churn.py      holding-period, tax-timing and concentration analysis
    sip.py        SIP schedule: what is due, priced at each date's own NAV
    management/   import_securities, seed_demo
    tests/        89 tests

frontend/src/
  api/            fetch client (CSRF, error normalisation), endpoint map
  components/     Card, Button, Field, Modal, Charts, state panels, icons
  layouts/        AppLayout — bottom nav on phones, sidebar from 900px
  features/       auth · dashboard · investments · reports · users · profile
  hooks/          useResource (fetch + abort), useDebounced, useSubmit
  utils/          format.js — INR formatting, dates, tone helpers
```

---

## Data model

```
Family
 └─ name (unique) · notes · is_active · members via User.family

User (accounts.User)
 ├─ role: SUPER_ADMIN | FAMILY_ADMIN | MEMBER
 ├─ family → Family (nullable: a super admin need not belong to one)
 └─ unique email · is_active is the on/off switch

Investment                          the position a user holds
 ├─ owner, category, name, status, opened_on, closed_on, currency, notes
 ├─ StockDetail        1:1          symbol, exchange, ISIN, sector
 ├─ MutualFundDetail   1:1          amc, folio, scheme_code, ISIN, type,
 │                                 mode, SIP frequency/amount/end date
 ├─ FixedDepositDetail 1:1          institution, rate, start/maturity, payout, compounding
 └─ GoldDetail         1:1          form (PHYSICAL|DIGITAL|ETF|SGB), unit, symbol, ISIN

Transaction    append-only ledger — the source of truth for money
 └─ kind (BUY|SELL), txn_date, quantity, price_per_unit, charges, amount,
    cost_basis*, realized_gain*, created_by        (* frozen onto SELL rows)

Valuation      price marks over time
 └─ as_of, price_per_unit, source (MANUAL | API), created_by

Security       mirrored listings - the name-search lookup
 └─ symbol/scheme code, name, kind (EQUITY|ETF|MF_SCHEME), isin, issuer
```

**Why this shape**

| Requirement | How the model answers it |
|---|---|
| Partial sales | A sale is another ledger row. Units held = ΣBUY − ΣSELL; the position closes when that reaches zero, and reopens if a sale is later removed. |
| Selling one specific purchase | `Transaction.source_lot` points a sale at the purchase it came out of. Unset means oldest-first. |
| SIPs | A SIP is a schedule producing N `BUY` rows on one position — each its own lot, with its own holding period. The dated cashflows XIRR would need are already stored. |
| Fixing a mistyped entry | Transactions can be corrected or removed; every sale that depended on the change is re-booked in the same request. |
| Recording a purchase late | Any past date is accepted, including one before the position was opened. `opened_on` follows the earliest purchase rather than constraining it, so the holding period stays truthful. |
| Estimated vs real value | FDs carry no `Valuation` rows; their value is derived and always tagged `is_estimated: true`. Marks carry `source`, so an API price and a typed one never get confused. |
| A fifth asset class later | One detail model plus one serializer entry. Nothing existing migrates. |
| Future price feeds | `StockDetail.symbol`/`isin` and `MutualFundDetail.scheme_code` are indexed for lookup; a provider writes `Valuation` rows with `source=API` alongside manual ones. |
| Not knowing the ticker or scheme code | `Security` mirrors the NSE equity, NSE ETF and AMFI scheme lists, so every form searches by name and records the identifier for you. |
| Tax-aware selling | Lots carry their own purchase date, which is what makes per-lot holding-period and long/short-term classification possible. |

Indexes on `(owner, status)`, `(owner, category)`, `opened_on`, `(investment, txn_date)` and
`symbol`. Database-level check constraints enforce positive quantities, non-negative prices and
charges, one valuation per day, `closed_on >= opened_on`, `maturity_date > start_date` and
`0 <= interest_rate <= 100` — so the invariants hold even if something writes outside the API.

---

## Authentication and authorisation

**Django session auth over an httpOnly cookie, with CSRF** — not a JWT in `localStorage`.
Financial data should not sit anywhere an XSS bug can read it, and this removes all
refresh-token machinery. In development the Vite proxy makes the browser see one origin, so
cookies behave exactly as they will in production behind a single domain.

### Three roles

| Role | Sees | Manages |
|---|---|---|
| **Member** | Their own investments | Their own investments |
| **Family admin** | Every portfolio in **their** family | Members of their family, and their holdings |
| **Super admin** | Every family, every portfolio | Families, and everyone in them |

A family admin is scoped to exactly one household. They can add members to it, edit them, reset
their passwords and record holdings on their behalf — and can do none of that, or even see that it
exists, for any other family.

Authorisation is a queryset filter rather than a per-view check:

```python
def visible_investments(user, owner_id=None, family_id=None):
    queryset = Investment.objects.all()

    if user.is_super_admin:
        if family_id:
            queryset = queryset.filter(owner__family_id=family_id)
    elif user.administers_family_id:
        # Pinned to their own family - a family_id from the request is ignored
        # rather than honoured, so it cannot be used to step sideways.
        queryset = queryset.filter(owner__family_id=user.administers_family_id)
    else:
        queryset = queryset.filter(owner=user)

    if owner_id:
        queryset = queryset.filter(owner_id=owner_id)   # a filter, never a grant
    return queryset
```

**The scope comes from who is asking; an id in the request can only ever narrow it.** That
ordering is the whole design: the caller's own scope is established first and `owner_id` is
applied last, so an owner in someone else's family cannot widen anything — it just matches
nothing. `accounts/scoping.py` does the same for accounts and families.

Consequences, all covered by tests:

- A member requesting another member's investment, or a family admin requesting another family's,
  gets **404, not 403** — no existence leak.
- Every detail route (`GET`, `PATCH`, `DELETE`, `sell/`, `buy/`, `valuations/`, `refresh-price/`)
  resolves through the same scoped queryset, so there is no route where the check could be
  forgotten.
- `owner` is set from `request.user` on create and is read-only thereafter. An `owner_id` in the
  request body is honoured only for admins, and resolved through the *scoped* roster — so a
  family admin cannot record a holding against another family's member.
- `?owner=` narrows an admin's view. `?family=` narrows a **super** admin's; for a family admin it
  is ignored, so naming another family gains them nothing.
- Admin endpoints (`/api/users/`, `/api/families/`, `/api/reports/users/`) sit behind
  `IsAdminRole`; creating or deleting a family additionally requires `IsSuperAdmin`.
- A family admin cannot mint a super admin, plant a user in another family, promote themselves, or
  move their own account out of their family.
- Accounts are never deleted — investments hang off them. Deactivation is the off switch, and an
  admin cannot deactivate or demote their own account. A family with members cannot be deleted
  either; move them out, or mark the family inactive.

Passwords use Django's PBKDF2 hashing with a 10-character minimum plus the common-password and
numeric-password validators. Login is throttled (10/min by default) and returns one message for
both a wrong username and a wrong password, so accounts cannot be enumerated.

---

## Look and feel

One design system, defined once as CSS custom properties in `frontend/src/styles.css`: a colour
palette, a spacing rhythm, a type scale, an elevation set and five chart hues. Components are
plain class names over those tokens, which is what keeps thirty screens consistent without a UI
dependency — no component library, no CSS framework, no icon package (the icons are a handful of
inline stroke SVGs).

**Light, dark, or follow the system**, chosen from the header and remembered per browser. The
*choice* is stored in `localStorage`; the *resolved* theme is stamped on `<html data-theme>`, and
`index.html` repeats that resolution inline before the first paint so a dark-mode user never sees
a white flash. Dark is a designed palette rather than an inversion: surfaces get lighter as they
come forward, borders sit at low contrast, and the accent deepens so white button text still
reads on it.

Because everything is a token, both themes are checked rather than eyeballed. Every
text-on-background pair in both palettes clears WCAG AA (4.5:1), and every interactive boundary —
an empty input is identified by its border alone — clears 3:1. That is why `--border-strong` is a
little heavier than current fashion: it is the contrast requirement, not a preference. Colour is
never the only signal either, so a gain carries a sign and the word "Gain" or "Loss", and a state
carries text as well as a hue.

Layout is mobile-first: a bottom tab bar and single-column cards on a phone, a sidebar and tables
from 900px. Wide tables scroll inside their own container so the page itself never does. Motion is
short and purposeful — a sheet slides up, a dropdown fades in, a button settles 1px on press — and
all of it collapses under `prefers-reduced-motion`.

---

## Financial calculations

All in `backend/investments/metrics.py`, which does no I/O and is unit-tested in isolation.

| Figure | How |
|---|---|
| Units held | Sum of what is left in each purchase lot |
| Invested | Cost of the units still held (purchase charges included) |
| Total invested | Every `BUY` amount ever, so a closed position still reports what it cost |
| Current value | units × latest price mark ≤ today |
| Unrealised gain | current value − cost basis of the holding |
| Realised gain | Sum of the gains frozen onto `SELL` rows at the time of each sale |
| Return % | total gain ÷ total invested × 100 |
| Holding period | `opened_on` → `closed_on` or today, rendered as "2 years 3 months" |

**Cost basis is per purchase lot.** Every purchase is a lot with its own cost and its own
remaining units. A sale either names the lot it comes out of, or takes units from the oldest
purchases first (FIFO, which is also the method Indian capital-gains tax uses). This matters
whenever the same holding was bought more than once: 5 shares at ₹1,000 last month and 5 at
₹1,200 today are not interchangeable, and which 5 you sell changes the gain.

**Realised gains are frozen at sale time, and re-derived only when you correct something.**
A sale stores the cost basis it consumed and the gain it produced. A *new* purchase entered
afterwards — even one back-dated before the sale — never rewrites a gain already booked. But
*editing or deleting* a transaction is an explicit correction, so every sale that depended on it
is recomputed; leaving the old figures would report a profit the ledger no longer supports.

**Fixed deposits are estimates and say so.** Cumulative deposits compound at the stated frequency
(quarterly by default, the Indian convention); payout deposits keep the principal at par and book
simple interest as income received. Value stops growing at maturity. Every FD figure is returned
with `valuation_source: "ESTIMATED"` and `is_estimated: true`, and the UI labels it. When the
deposit actually closes, you record what the bank credited and the estimate stops being used.

**A missing price is not a zero return.** With no valuation recorded, an investment reports its
value at cost with `valuation_source: "COST"`, and the UI shows a "No price yet" badge rather
than implying a 0% return.

---

## Live prices

Press **Refresh prices** and every holding that can be priced is. Nothing is
fetched in the background - only when you ask.

| Holding | Source | Stored as |
|---|---|---|
| Stocks | Yahoo Finance, by ticker (`INFY` + NSE → `INFY.NS`) | `API` |
| Gold ETFs and sovereign bonds | Yahoo Finance, by ticker | `API` |
| Mutual funds | AMFI daily NAV, by scheme code | `API` |
| Physical and digital gold | international spot x USD-INR, per gram | `REFERENCE` |
| Fixed deposits | not priced - value comes from the interest rate | `ESTIMATED` |

```
POST /api/investments/refresh-prices/       everything you can see
POST /api/investments/{id}/refresh-price/   just this one
```

All free, no account, no key, no quota.

**Physical gold is a reference, not a quote, and the app says so.** There is no
public feed for what an Indian jeweller would pay you. The figure shown is
international spot converted to rupees per gram, which carries **no import duty,
GST or making charge** - so local retail value is typically higher. It is stored
with `source=REFERENCE`, badged differently from a live price, and carries that
explanation in the UI. Manual entry remains available for the exact local rate.
Gold **ETFs and SGBs** are listed instruments and get an exact quote instead.

**Guarantees:**

- **Partial success is normal.** One delisted symbol reports as failed while every
  other price still saves. You get a per-holding report, not pass/fail.
- **A foreign-currency quote is refused**, not stored - a USD price written into an
  INR holding would corrupt every total that rolls it up. The gold conversion is
  the one deliberate exception, and it validates that spot really is in USD first.
- Prices are read as **strings, never floats**, so binary rounding never enters money.
- **One mark per day**: a fresh price supersedes anything set today; older marks stay,
  so the value-over-time chart keeps its history.
- **Ownership applies** - the refresh runs through the same scoped queryset as
  everything else.
- Throttled (`THROTTLE_PRICES`, 20/min), closed positions are never repriced, and a
  provider outage returns a readable message rather than a 500.
- Two holdings of the same instrument fetch **once**, not twice.

**Why not `yfinance`?** It wraps the same endpoint but pulls in pandas and ~50 MB of
transitive dependencies for what is one HTTP GET and one dict lookup.
`investments/prices.py` calls the endpoints directly with the standard library.

---

## Finding what you hold

Nobody should have to remember that Infosys trades as `INFY`, or look up a fund's
AMFI scheme code. Three exchange/industry lists are mirrored into a local
`Security` table and every form searches it as you type:

| Source | What it gives | Rows |
|---|---|---|
| NSE equity list | symbol, company name, **ISIN** | ~2,570 |
| NSE ETF list | symbol, fund name, ISIN (gold ETFs live here) | ~350 |
| AMFI scheme list | **scheme code**, scheme name, ISIN | ~9,205 |

```
manage.py import_securities              # all three
manage.py import_securities --only mf    # just fund schemes
manage.py import_securities --dry-run
manage.py import_securities --only equity --file EQUITY_L.csv   # if a download is blocked
```

Type "infosys", "parag parikh flexi", "gold bees", or an ISIN, and pick from the
dropdown. Choosing a result fills in the identifier the price feed needs, the
ISIN, and the fund house, and names the investment for you unless you have
already typed a name. Search is word-by-word, so "gold bees" finds
`NIPINDETFGOLDBEES`. Each form only searches its own kind - a stock form is
never offered a fund scheme.

**Why local tables rather than a search API.** Each lookup is one indexed query
against our own database instead of an outbound call on every keystroke: faster,
no rate limit, and it keeps working if an upstream search changes. The files are
reference data, so re-running the import is always safe - it upserts.

**Why the identifiers are stored.** A ticker can be renamed or reassigned; an
ISIN cannot. Storing it means the identity of what you own survives a symbol
change. Re-running the import also **fills in missing identifiers on holdings
entered earlier**, matched on what those rows already recorded - existing values
are never overwritten.

Delisted companies and wound-up schemes are kept and marked inactive rather than
deleted, since a holding may still reference one and its history has to stay
readable. Free text is still accepted, so something too new to be in a file does
not block you.

**A note on AMFI.** AMFI's own `NAVAll.txt` serves an incomplete TLS certificate
chain, which Python correctly rejects. Disabling certificate verification for
financial data is not an acceptable trade, so both the scheme list and the NAV
feed read AMFI's figures from a mirror that presents a valid certificate. The URL
is a single constant in each module if you would rather point it elsewhere.

---

## Correcting and selling

**Everything entered can be corrected.** Each row in an investment's transaction history has
**Edit** and **Delete**. Data entry goes wrong — a fat-fingered quantity, the wrong price, a
purchase recorded twice — and none of that should be permanent.

What the server does when you correct something:

- Re-derives the transaction's own amount from the facts you changed. The client never supplies
  a computed figure.
- **Re-books every sale that depended on it**, so a corrected purchase price flows through to the
  realised gain instead of leaving a stale number behind.
- Re-checks the whole ledger *before* saving, and refuses a change that would leave units sold
  that were never bought.
- Brings the status back in step: a position that was closed reopens if you delete the sale that
  closed it.
- Refuses to delete a purchase that has sales recorded against it — remove those sales first, or
  edit the purchase in place. The last remaining purchase cannot be deleted either; delete the
  investment instead.

**Selling handles all three cases.** Say you hold 10 shares: 5 bought a month ago at ₹1,000 and
5 bought today at ₹1,200.

| You want to | Do this |
|---|---|
| Sell one specific purchase | On that row in the history, **Sell these 5**. The gain is worked out against that purchase alone. |
| Sell all 10 at one price | **Sell**, leave the selector on *Everything*. One transaction, units taken oldest-first, position closes. |
| Sell some of them | **Sell**, then set the quantity. The rest stays with you. |

The picker only appears when there is more than one purchase to choose between.

---

## API

```
POST   /api/auth/login/            identifier (username or email) + password
POST   /api/auth/logout/
GET    /api/auth/me/
GET    /api/auth/csrf/             issues the CSRF cookie on boot
POST   /api/auth/password/         change own password

GET    /api/users/                 admin only; ?search= &family= (family is super admin only)
POST   /api/users/                 admin creates a member (family admins: into their own family)
PATCH  /api/users/{id}/            admin edits role / family / status
POST   /api/users/{id}/reset-password/

GET    /api/families/              admins; a family admin sees only their own
POST   /api/families/              super admin only
PATCH  /api/families/{id}/         super admin only
DELETE /api/families/{id}/         super admin only, and only when it has no members

GET    /api/investments/           ?category &status &owner &family &search &ordering
                                   &date_from &date_to &page
POST   /api/investments/           position + detail + opening BUY, one transaction
GET    /api/investments/{id}/      includes transactions and valuations
PATCH  /api/investments/{id}/      descriptive fields only
DELETE /api/investments/{id}/      refused once anything has been sold
POST   /api/investments/{id}/buy/
POST   /api/investments/{id}/sell/       partial or full
POST   /api/investments/{id}/close/      ended without proceeds
GET|POST /api/investments/{id}/valuations/
GET    /api/securities/?q=infosys           company/symbol/ISIN lookup
POST   /api/investments/refresh-prices/     live prices for what you can see
POST   /api/investments/{id}/refresh-price/ live price for one holding
PATCH  /api/investments/{id}/transactions/{txn_id}/   correct a transaction
DELETE /api/investments/{id}/transactions/{txn_id}/   remove a transaction

GET    /api/dashboard/             ?owner (admin) &family (super admin)
GET    /api/reports/categories/
GET    /api/reports/users/         admin only, scoped to the caller's family
GET    /api/reports/history/
GET    /api/reports/churn/
GET    /api/reports/performance/
GET|POST /api/investments/{id}/sip-instalments/   what a SIP owes, and record it
```

Errors use one envelope: `{"detail": "...", "errors": {"field": ["..."]}}`. Unrecognised
exceptions are logged server-side and returned as a generic message — stack traces and internal
details never reach a client. Lists are paginated at 25 per page.

---

## Copying instead of retyping

Two ways to avoid entering the same details twice, both available on every
category.

**Copy a transaction.** Every row in the transaction history has a **Copy**
button. It opens the purchase or sale form pre-filled with that row's quantity,
price, charges and notes — with the date reset to today, because copying the
amounts is the point and copying the date never is. Nothing is recorded until
you save.

**Add another like this.** On any investment, this starts a *new* investment
carrying the descriptive details across — the company or scheme, exchange, ISIN,
bank, interest rate, payout frequency, gold form and purity — plus the amounts
from the most recent purchase. Dates always start fresh.

Fixed deposits get **"Another deposit like this"** instead of a transaction copy,
and that is deliberate: an FD is a single contracted sum. Adding a second
purchase to the same record would earn interest from the *original* start date,
which is not what happened. A new deposit is the honest equivalent, and it still
saves retyping the bank, rate, tenure and payout terms.

Neither creates anything until you save, so a copy is a starting point rather
than a commitment.

---

## SIPs

Set a mutual fund's mode to **SIP** and it asks for four things: the scheme, the
frequency (**monthly** by default, or weekly, fortnightly, quarterly), the amount
debited each instalment, and the start date. No units, no NAV, no opening
purchase — those are derived.

**Every instalment from the start date to today is then recorded automatically**,
each priced at the NAV published on its own date:

```
SIP, monthly, Rs 10,000, started 400 days ago
   -> 14 instalments recorded, Rs 1,40,000 invested, 1521.46 units, avg cost Rs 92.02
      2025-08-03   NAV 91.3302   109.492807 units
      2025-09-03   NAV 92.1782   108.485520 units
      2025-10-03   NAV 92.6404   107.944266 units
      ...
```

It stays current three ways, all idempotent — an instalment already recorded for
a date is never added twice:

| When | What happens |
|---|---|
| Creating the SIP | Every instalment from the start date to today |
| **Refresh prices** | Any instalment that has since fallen due, then the prices |
| `manage.py catch_up_sips` | The same, on a schedule, so it keeps up untouched |

```
manage.py catch_up_sips             # run from cron / Task Scheduler
manage.py catch_up_sips --dry-run   # see what it would record
manage.py catch_up_sips --owner alice
```

If the NAV feed cannot be reached, nothing is guessed: the instalment is left
outstanding and reported, because one priced at the wrong NAV would buy the wrong
number of units and quietly corrupt the position. The investment page still shows
what is due, and one tap records it:

```
PENDING: 8 instalments, about Rs 40,000
   2026-02-04  NAV 94.08670  ->  53.142474 units
   2026-03-04  NAV 91.03980  ->  54.921035 units
   2026-04-04  NAV 86.51550  ->  57.793112 units
```

**Each instalment is priced at the NAV published on its own date**, pulled from the
NAV history — not today's NAV backdated, which would credit the wrong number of
units to every past month. Dates that fall on a weekend or holiday settle at the
previous published NAV, as they do in reality.

**If a mandate bounces or the SIP is paused, correct it.** Instalments are posted
on the assumption that the schedule ran. That is the trade for not typing them:
delete the instalment that did not happen, or edit its amount, and every figure
re-books around the change.

Nothing else in the app needed changing to support this. A SIP is not a special
kind of investment; it is a schedule that produces ordinary purchases, and each
instalment becomes its own lot with its own cost, holding period and tax
treatment. That is exactly what makes the per-lot selling and the churn report
work correctly for a SIP.

---

## Performance report

Reports → **Performance**. Built for one question: *hold or sell?*

- **Held for** — up to 1 month, 1-3, 3-6, 6-12 months, or more than a year
- **Category** — stocks, mutual funds, FDs, gold, or all
- **Sort** — best or worst return, largest holding, longest or shortest held

Filtering is instant: the rows are already loaded and carry their own holding-period
bucket, so changing a dropdown does not go back to the server.

Every row shows invested, current value, gain, **return %**, and the **compound
annual rate**, which is what makes a 3-month holding comparable with a 3-year one.
The annual rate is deliberately left blank below three months, where annualising a
short run turns noise into a headline. The tiles above the list re-total for
whatever the current filter selects.

**Whole holdings or each purchase.** For anything bought more than once — a SIP
especially — the per-purchase view is the truthful one, because each instalment has
its own holding period and its own return.

A holding bought twice spans two periods, so the **Held for** filter matches a
holding if *any* of its purchases falls in the selected period. Buy in May and
again in July, and the holding appears under both *1 to 3 months* and *3 to 6
months* — filtering on the first purchase alone would hide the recent top-up
behind the older date. Such rows are shown as a span ("2 months – 4 months ·
2 purchases") rather than a single figure, and a note points at the per-purchase
view when the totals cover more than the period you asked for.

A single SIP will spread across several buckets:

```
bought 2026-01-04   held 8 months    [6M_TO_1Y]
bought 2026-04-04   held 5 months    [3M_TO_6M]
bought 2026-07-04   held 2 months    [1M_TO_3M]
```

---

## Churn report

Reports → **Churn**. A holdings list tells you what you own; this tells you what
is worth doing about it. Three things drive a sell decision and none of them are
visible on a plain list:

**1. Holding period, per purchase lot.** Indian capital-gains tax depends on how
long *those particular units* were held - which is exactly what the lot ledger
records. So the report can say "this specific purchase turns long-term in 25
days; selling now costs Rs 6,600 in tax instead of Rs 4,125". Selling a few weeks
early can cost more than the price move you were chasing.

**2. Gains already booked this financial year** (1 April - 31 March), split
short-term and long-term, with a bar showing how much of the annual long-term
equity exemption is left. Once it is used, the next rupee of gain is taxed.

**3. Concentration.** A position that has run up has quietly become a bigger share
of the portfolio than you intended. Anything over 20% on its own is flagged.

From those, five lists you can act on at a glance:

| Section | What is in it |
|---|---|
| **Worth holding a little longer** | Lots in profit within 60 days of turning long-term, with the tax saved by waiting |
| **Clearest trims** | Already long-term *and* in an oversized holding - lower tax rate, and the weight needs reducing anyway |
| **Long-term, cheaper to exit** | Every lot past the threshold, largest gain first |
| **Sitting at a loss** | Lots underwater, which can offset gains already booked |
| **Prices worth refreshing first** | Anything whose price is over a week old, because the rest is guesswork without it |

Fixed deposits appear in concentration but never in the sell lists: breaking one
early is a penalty question, not a tax-timing one.

**On the tax figures.** They are arithmetic on recorded data, shown to make timing
visible - not tax advice. A flat rate is only applied where one exists in statute;
where the outcome depends on your income slab, **no number is shown** rather than a
fabricated one. Hybrid funds are left unclassified because the treatment turns on
their equity share, which this app does not record. Every threshold, rate and
assumption used is listed under *How these numbers are worked out* in the report
itself, so the figures can be checked. Rules change with each Finance Act - confirm
with a qualified adviser before acting.

```
GET /api/reports/churn/     ?owner= (admin only)
```

---

## Setup

**Requirements:** Python 3.11+, Node 18+, PostgreSQL 14+.

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env
python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
# paste that into DJANGO_SECRET_KEY, and set DATABASE_URL
```

Create the database:

```sql
CREATE DATABASE investment_tracker;
CREATE USER investment WITH PASSWORD 'a-strong-password';
GRANT ALL PRIVILEGES ON DATABASE investment_tracker TO investment;
```

Then:

```bash
python manage.py migrate
python manage.py createsuperuser     # this becomes your super admin account
python manage.py runserver           # http://127.0.0.1:8000
```

> **Upgrading an existing single-household install?** Just migrate. Everyone already registered is
> put into one family called "My family" and the old `ADMIN` account becomes a `SUPER_ADMIN` — it
> was already seeing every portfolio, so anything narrower would remove access it had yesterday.
> Rename that family, add more, and reassign people from **Families** and **Members** in the app.

> No PostgreSQL to hand? `DATABASE_URL=sqlite:///local.sqlite3` runs everything, including the
> test suite. PostgreSQL is the supported target for anything real.

**Load the stock lookup** (needed for the company-name search and for live prices):

```bash
python manage.py import_securities
```

**Sample data** (development only — every record is prefixed `DEMO` and the command refuses to
run with `DEBUG` off):

```bash
python manage.py seed_demo
```

It builds two households so the roles are actually visible. Password for all of them is
`demo-password-123`:

| Account | Role | Sees |
|---|---|---|
| `demo_root` | Super admin | Every family |
| `demo_admin` | Family admin | DEMO Sharma family |
| `demo_iyer` | Family admin | DEMO Iyer family |
| `demo_alice`, `demo_bob` | Members | Their own holdings (Sharma) |
| `demo_meera`, `demo_ravi` | Members | Their own holdings (Iyer) |

Re-running it is safe: it converges existing demo accounts onto that layout.

### Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173, /api proxied to :8000
```

Point the proxy elsewhere with `VITE_API_TARGET=http://127.0.0.1:9000 npm run dev`.

### Migrations

```bash
python manage.py makemigrations
python manage.py migrate
python manage.py migrate investments 0001    # roll back to a specific migration
```

---

## Environment variables

Every one of these is documented in `backend/.env.example`. `.env` is gitignored; no secret is
ever committed.

| Variable | Default | Notes |
|---|---|---|
| `DJANGO_SECRET_KEY` | — | **Required** when `DJANGO_DEBUG=false`; startup fails without it |
| `DJANGO_DEBUG` | `false` | Secure-by-default: production settings apply unless you opt out |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated |
| `DATABASE_URL` | local postgres | Keeps credentials out of the codebase |
| `DJANGO_TIME_ZONE` | `Asia/Kolkata` | |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173,…` | Not needed when served same-origin |
| `CSRF_TRUSTED_ORIGINS` | `http://localhost:5173,…` | |
| `SESSION_COOKIE_AGE` | `43200` (12h) | |
| `SESSION_EXPIRE_AT_BROWSER_CLOSE` | `false` | |
| `THROTTLE_LOGIN` | `10/min` | Login and password change |
| `THROTTLE_WRITE` | `120/min` | Investment endpoints |
| `THROTTLE_PRICES` | `20/min` | Live price lookups |
| `SECURE_SSL_REDIRECT` | `true` | Production only |
| `SECURE_HSTS_SECONDS` | `31536000` | Production only |
| `DJANGO_LOG_LEVEL` | `INFO` | |

---

## Tests

```bash
cd backend  && python manage.py test        # 146 tests
cd frontend && npm test                     # 31 tests
```

**Backend — 146 tests.** Authentication (login by username and email, wrong password, disabled
account, hashing, anonymous access, logout). Authorisation, including every write route probed
with someone else's id, `?owner=` escalation attempts and an `owner_id` planted in a create
payload. Admin endpoints and self-lockout protection. The full investment lifecycle: create,
edit, add units, partial sale, full sale, delete rules, re-marking a price, FD-specific
behaviour. Calculation unit tests for weighted-average cost, charge handling, holding-period
labels, FD compounding, payout FDs, value not growing past maturity, and the snapshotted-gain
guarantee. A query-count test asserts the list endpoint stays at a fixed number of queries as
rows grow — the N+1 guard. Live pricing is covered with the network mocked (the suite must not
depend on Yahoo being reachable): ticker mapping, decimal precision, previous-close fallback,
404/429/outage handling, currency-mismatch refusal, partial success, and the ownership check.

The family boundary has 57 of its own (`investments/tests/test_families.py`,
`accounts/test_migration.py`): two households with holdings on both sides, then every detail and
write route probed across the line; `?family=` and `?owner=` escalation attempts from a family
admin and from a member; family-scoped user lists, user reports and dashboards; the role and
family assignment rules (no self-promotion, no planting a user elsewhere, no minting a super
admin, no moving your own account out); family creation and the refusal to delete a populated one;
member search, including that searching another family's name or email address finds nothing; and
the data migration that carries a single-household install forward.

**Frontend — 31 tests.** INR digit grouping (₹1,25,000, not ₹125,000), signed amounts,
percentages, timezone-safe date rendering. Form validation: future dates, non-positive amounts,
an FD maturing before it starts, out-of-range rates, selling more than is held. Payload
construction. Component behaviour: an investment row renders the gain with a sign and the word
"Loss" (not colour alone), the "No price yet" warning appears, the owner shows only for admins,
and the login form surfaces the server's message while keeping the username and clearing the
password.

---

## Production deployment

1. `DJANGO_DEBUG=false` and a real `DJANGO_SECRET_KEY` — the app refuses to start without one.
2. Set `DJANGO_ALLOWED_HOSTS` to your actual hostname.
3. Serve behind TLS. With `DEBUG` off, the app already sets `SECURE_SSL_REDIRECT`, HSTS
   (1 year, preload, subdomains), and `Secure` on the session and CSRF cookies. If you terminate
   TLS at a proxy, forward `X-Forwarded-Proto`.
4. **Serve the built frontend from the same origin as the API.** Then `SameSite=Lax` cookies do
   their job and CORS is not needed at all:
   ```bash
   cd frontend && npm run build       # -> dist/
   ```
   Point your web server at `dist/`, proxy `/api` and `/django-admin` to Gunicorn, and fall back
   to `index.html` for client-side routes.
5. `python manage.py collectstatic` for the Django admin's assets.
6. Run under Gunicorn/uvicorn behind nginx — never `runserver`.
7. `python manage.py check --deploy` should come back clean.
8. Back up PostgreSQL. This is financial history; it does not regenerate.
9. Sessions default to the database. Add Redis if you want them to survive differently.

---

## Security notes

- Passwords: Django PBKDF2, 10-character minimum, similarity/common/numeric validators. Never
  logged, never serialised.
- Sessions: httpOnly, `SameSite=Lax`, `Secure` in production, key rotated on login (session
  fixation), 12-hour default lifetime.
- CSRF enforced on every unsafe method; verified in the integration check that a POST without the
  token is rejected with 403.
- IDOR: every investment read and write resolves through an ownership-scoped queryset. Tested by
  attempting each route with another user's id.
- Throttling on login and on investment writes.
- SQL injection: all access via the Django ORM; no raw SQL anywhere.
- XSS: React escapes by default. There is no `dangerouslySetInnerHTML` in the codebase.
- Clickjacking: `X-Frame-Options: DENY`. Plus `nosniff` and a same-origin referrer policy.
- Error handling: unexpected exceptions are logged server-side and returned as a generic message.
- Secrets: environment variables only. `.env` is gitignored and `.env.example` carries no real
  values.
- Frontend route guards are labelled in the source as UX, not security. Every one of them has a
  server-side counterpart.

---

## What version 1 does not do

Deliberate omissions. The architecture makes each one an addition rather than a rewrite.

- **Scheduled/automatic refresh.** Prices update only when you press the button. A nightly
  refresh would be a management command calling the same `refresh_prices()`.
- **A domestic retail gold rate.** Physical gold uses an international reference (see
  [Live prices](#live-prices)); a duty- and GST-inclusive Indian rate would need a paid feed.
- **BSE listings.** The model carries the exchange and the `.BO` suffix is handled; only NSE's
  master file is imported today.
- **XIRR and CAGR.** The dated cashflows they need are already in the ledger. Absolute return is
  what's reported today, which is honest for a single-date holding; for a SIP it understates the
  annualised picture, so treat it as a total return rather than a rate.
- **A capital-gains tax report.** The lot-level data it needs is now recorded; the report,
  holding-period classification and tax rules are not.
- **Dividends and interest credits** as ledger entries. FD interest is projected, not posted.
- Multi-currency (the field exists and everything is INR), CSV/PDF export, notifications,
  portfolio snapshots.
