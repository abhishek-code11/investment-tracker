# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

`dev.cmd` at the repo root starts both servers (Django :8000, Vite :5173) and runs migrations
first. It bootstraps the venv / `npm install` / `.env` only if missing.

Backend (from `backend/`, venv at `backend/.venv`):

```bash
.venv/Scripts/python.exe manage.py test                                   # whole suite (146 tests)
.venv/Scripts/python.exe manage.py test investments.tests.test_families   # the family boundary
.venv/Scripts/python.exe manage.py test investments.tests.test_metrics    # one module
.venv/Scripts/python.exe manage.py test investments.tests.test_api.SellTests.test_partial_sale
.venv/Scripts/python.exe manage.py runserver
.venv/Scripts/python.exe manage.py migrate
.venv/Scripts/python.exe manage.py import_securities   # populates Security; needed for name search + prices
.venv/Scripts/python.exe manage.py seed_demo           # 2 families + all 3 roles, demo-password-123
.venv/Scripts/python.exe manage.py catch_up_sips       # post SIP instalments that have fallen due
.venv/Scripts/python.exe manage.py check --deploy
```

Frontend (from `frontend/`):

```bash
npm run dev                      # :5173, /api proxied to :8000 (VITE_API_TARGET overrides)
npm test                         # vitest run, 31 tests
npx vitest run src/utils/format.test.js
npx vitest run -t "renders the gain"
npm run build
```

The test suite runs on the sqlite fallback (`backend/local.sqlite3`, `DATABASE_URL=sqlite:///local.sqlite3`);
PostgreSQL is the supported target for anything real.

## Architecture

React 18 SPA (Vite, plain JS — no TypeScript) → Django 5 + DRF → PostgreSQL. Two rules shape
everything:

**The backend owns every number.** The frontend never computes a gain, return % or holding
period; it renders what the API sends. Amounts cross the wire as decimal *strings*
(`config/renderers.py` forces `Decimal` → string, `COERCE_DECIMAL_TO_STRING=True`) because a
JSON float is the wrong shape for money. Client-supplied computed figures are never trusted —
`serializers.transaction_amount()` re-derives every amount server-side, and sale cost basis /
realised gain are always recomputed from the facts.

**Money is a ledger, not a column.** `Investment` has no `current_amount`. Positions are derived
by replaying an append-only `Transaction` log. This is what makes partial sales, SIPs and
non-destructive edits work without a schema change.

### Backend layout

- `config/` — settings (all env-driven via `.env`, see `.env.example`), the single error envelope
  (`exceptions.py`: `{"detail": str, "errors": {field: [msg]}}`; unrecognised exceptions are
  logged and returned generic), the money JSON renderer.
- `accounts/` — `Family`, custom `User` (`AUTH_USER_MODEL`) with `role` and `family`,
  `IsAdminRole` / `IsSuperAdmin`, and `scoping.py` (see Authorisation below).
- `investments/`
  - `models.py` — `Investment` + one 1:1 detail model per category (`StockDetail`,
    `MutualFundDetail`, `FixedDepositDetail`, `GoldDetail`), `Transaction`, `Valuation`,
    `Security`. Adding a fifth asset class = one detail model + one serializer entry.
  - `metrics.py` — the calculation engine. **No I/O, unit-tested in isolation.** Every number the
    UI shows originates here. `build_lots` / `realise` / `rebook_sales` / `ledger_problem` /
    `summarise`. Cost basis is **per-lot FIFO** (`build_lots`, `Transaction.source_lot`), and a
    sale only ever consumes lots that already existed on its own date — that date check is what
    makes `ledger_problem()` able to refuse a correction that would orphan a booked sale.
  - `reports.py` — aggregation, plus `visible_investments()` (see Authorisation) and `loaded()`,
    the prefetch that keeps the list endpoint at a fixed query count (there is an N+1 guard test).
  - `prices.py` — live prices via stdlib HTTP only (no `yfinance`/pandas): Yahoo chart endpoint
    for stocks/ETFs/SGBs, mfapi.in for NAV, gold spot × USD-INR for physical/digital gold.
  - `sip.py` — a SIP is not a special investment; it is a schedule that produces ordinary `BUY`
    rows, each its own lot. Idempotent: an instalment already recorded for a date is never
    re-added. Each is priced at the NAV published on *its own* date.
  - `churn.py` — holding-period/tax-timing/concentration analysis.
  - `ledger.py` — the only writer. `record_buy` / `record_sell` / `sync_opened_on` /
    `sync_status`; the buy and sell endpoints and the broker import all post through it, so a
    trade typed in and a trade imported book the same FIFO basis and leave the same status.
  - `brokers.py` — reading a broker's own export. **Adapters are data, not classes**: a
    `BrokerSpec` is column spellings, side words and date formats, so a third broker is a dict
    entry and there is one parser to get right. Detection reads the workbook's headers, never
    the filename; below `CONFIDENCE_THRESHOLD`, or with two specs inside `AMBIGUOUS_MARGIN`, it
    returns no broker and the UI asks instead of guessing.
  - `importing.py` — reconciliation, and the only place that decides anything about an import:
    which holding a trade belongs to (ISIN first, ticker second), which trades are already on
    file (`Transaction.external_ref`, so re-uploading the same tradebook is a no-op), and
    whether the merged ledger holds together — simulated through `build_lots` before a row is
    written. A sale whose purchase is not in the file is refused, never given an invented cost.
    `POST /api/imports/` previews and commits with the same code; `confirm` is the only
    difference, and nothing is staged in between.

### Authorisation is a queryset filter, not a per-view check

Three roles (`accounts.Role`): `SUPER_ADMIN` sees every family, `FAMILY_ADMIN` sees their own
family, `MEMBER` sees only their own holdings. `User.family` is a nullable FK to `Family`
(a super admin need not belong to one). Read the properties before writing a check:
`is_super_admin`, `is_family_admin`, `administers_family_id` (None unless they are a family admin
*with* a family), and `is_admin` = "administers somebody", which is what gates admin endpoints.

Two scoping helpers are the *only* boundary, and they have the same shape:

- `investments.reports.visible_investments(user, owner_id=None, family_id=None)`
- `accounts.scoping.visible_users(user, family_id=None)` / `visible_families(user)`

**The rule: scope comes from who the caller is, and anything in the request can only narrow it.**
Filters (`owner`, `family`, `search`) are applied *after* the scoping helper, never before.
The caller's scope is established first, then `owner_id` is applied last — so asking for an owner
in another family yields an empty queryset (**404, not 403** — no existence leak). A family
admin's `?family=` is *ignored*, not honoured, so it can never step sideways; only a super
admin's is read (`_family_filter` in `investments/views.py` enforces that).

Every investment route (detail, PATCH, DELETE, `buy/`, `sell/`, `valuations/`, `refresh-price/`)
resolves through `InvestmentViewSet.get_queryset()`. Put new routes inside these querysets rather
than adding `if` checks. Two places that must go through them and are easy to miss:
`UserReportView` (do not reach for `.objects.all()`) and the `owner_id` on investment create in
`investments/serializers.py`, which resolves through `visible_users` so a family admin cannot
create a holding for another family. `ImportView` is the third: the owner it imports into comes
from `visible_users`, and the holdings it reconciles against from `visible_investments`. `owner` is otherwise set from `request.user` and read-only.

Role/family assignment is guarded in `accounts.serializers.check_assignment`: a family admin
cannot mint a super admin, plant a user in another family, promote themselves, or move their own
account out; nobody can drop their own admin role or deactivate themselves; a `FAMILY_ADMIN`
must have a family. `Family` deletion is refused while it has members (`on_delete=PROTECT`).

Auth is a Django session in an httpOnly cookie with CSRF — no JWT in `localStorage`. In dev the
Vite proxy makes the browser see one origin so cookies behave as they will in production.

### Frontend layout

- `api/client.js` — the only place that talks to Django. Wraps fetch, manages the CSRF cookie
  (`ensureCsrf`, `X-CSRFToken`), normalises errors into `ApiError` with `.fieldErrors`.
- `api/endpoints.js` — the endpoint map; add new calls here, not inline `fetch`.
- `hooks/useResource.js` — `useResource` (fetch + abort on input change; `loader` must be
  `useCallback`-stable), `useDebounced`, `useSubmit` (pending / error / field errors).
- `features/investments/categorySchema.js` — declarative per-category form definitions. Four
  near-identical JSX forms would drift, so a new asset class is a data change here, not a new
  component. `validation.js` is client-side UX; the server validates independently.
- `components/Ui.jsx` — Card, Button, `StatePanel` (loading/empty/error). `layouts/AppLayout.jsx`
  — bottom nav on phones, sidebar from 900px.
- `styles.css` — the whole design system: one `:root` token block (colour, spacing, type scale,
  elevation, `--chart-1..5`) and a hand-built dark palette under `:root[data-theme='dark']`.
  **Style with tokens and existing class names, never literal colours** — that is what makes both
  themes work without touching a page. Inline `style` is for geometry only.
- `features/imports/ImportPage.jsx` — upload → detect → preview → confirm. The file is posted
  twice (once to preview, once with `confirm`) rather than staged server-side, so an abandoned
  import leaves nothing behind. `api/client.js` sends a `FormData` body untouched.
- `features/theme/` — Light/Dark/System. The *choice* is persisted in `localStorage` under
  `it-theme`; the *resolved* value ("system" read through `matchMedia`) is stamped on
  `<html data-theme>`. `index.html` runs the same resolution inline before first paint to avoid a
  flash, so keep that script and `ThemeContext.jsx` in step.
- Route guards in `App.jsx` (`RequireAuth`, `RequireAdmin`) are labelled UX, not security; every
  one has a server-side counterpart.

## Conventions

- Money: `Decimal` server-side, strings on the wire, `metrics.money()` for rounding to paise.
  Never introduce a float into a money path. INR display formatting (₹1,25,000 grouping) lives in
  `frontend/src/utils/format.js`.
- Every figure carries provenance: `valuation_source` is `MANUAL` | `API` | `REFERENCE` |
  `ESTIMATED` (FDs) | `COST` (no price yet). A missing price is never rendered as a 0% return.
- Corrections re-book: editing or deleting a transaction recomputes every dependent sale in the
  same request, and `ledger_problem()` validates the whole ledger *before* saving. A new purchase
  entered later never rewrites an already-booked gain.
- Database check constraints enforce the invariants (positive quantities, one valuation per day,
  `closed_on >= opened_on`, `maturity_date > start_date`, rate 0–100), so they hold even if
  something writes outside the API. Keep them in step with serializer validation.
- `ponytail:` comments mark deliberate simplifications with their ceiling and upgrade path.
- Colour is never the only signal: a gain carries a sign and the word "Gain"/"Loss", a state
  carries text. Both palettes are contrast-audited — text pairs clear WCAG AA (4.5:1) and
  interactive borders clear 3:1, which is why `--border-strong` is heavier than fashion suggests.
