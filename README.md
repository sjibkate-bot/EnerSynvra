# Enervelo

**Everything Connected. Business Accelerated.**
ERP · EPC · AI · IoT · Predictive Maintenance
*An Iniksa Technologies Product*

One platform, from lead generation to lifetime energy asset management.

## What is in this branch

| Part | Where | Status |
| --- | --- | --- |
| Posting engine (versioned rules, maker-checker, idempotency, reversals, simulator) | `src/enersynvra/posting/` | Built, 39 tests |
| PostgreSQL ledger: journals, lines and event markers in one transaction; posted rows immutable | `src/enersynvra/posting/pg_ledger.py`, `migrations/` | Built |
| Tenant isolation with PostgreSQL row-level security; app connects as a non-owner role | `migrations/001_init.sql`, `src/enersynvra/platform/db.py` | Built, tested |
| Login: argon2 password hashes, signed access tokens (JWT); role-based module access; Admin-only Settings | `src/enersynvra/platform/auth.py`, `src/enersynvra/api/deps.py` | Built (OIDC/Keycloak in Phase 1) |
| API: dashboard, CRM, projects, finance (journals, trial balance, simulate, post), energy alerts | `src/enersynvra/api/` | Built, 13 API tests |
| Web app: landing page, login, dashboard, CRM, projects, ledger, energy preview | `apps/web/` | Built |
| Survey & engineering: site surveys with maker-checker approval and photos; sales-stage design with live engineering checks, yield estimate and bill of materials; locked approved revisions | `src/enersynvra/engineering/`, `src/enersynvra/api/engineering.py`, `apps/web/src/pages/engineering/` | Built, 20 tests |
| Commercial: quotations priced from the approved design; live margin; margin floor with manager approval (maker-checker); locked revisions; one-page customer proposal (print to PDF) with IGST or CGST+SGST by place of supply | `src/enersynvra/commercial/`, `src/enersynvra/api/commercial.py`, `apps/web/src/pages/commercial/` | Built, 15 tests |
| Approval chain: duties (Purchase head, Finance head, CEO) with stand-ins; configurable rules; steps in order, each a different person; approvals inbox; business-rule changes take effect only after the CEO approves | `src/enersynvra/platform/approvals.py`, `src/enersynvra/api/approvals.py`, `apps/web/src/pages/Approvals.tsx` | Built, 13 tests |
| Configurable survey checklist (reword, add, reorder, switch off; required, N/A, note on No); each survey keeps the checklist it was scheduled with | `src/enersynvra/engineering/checklist.py` | Built, 4 tests |
| Cost and margin visibility per role (costs and margins / margin only / prices only), masked on the server; approvers always see all | `src/enersynvra/commercial/visibility.py` | Built, 2 tests |
| Branding: logo, colour (checked readable on white), address, PAN/CIN, bank, signatory, footer; one shared letterhead for every printed document | `src/enersynvra/platform/branding.py`, `apps/web/src/components/Letterhead.tsx` | Built, 5 tests |
| Bill to / Ship to on quotations (billing address remembered per customer); place of supply from the site; freight included, as a line, or at actuals with a per-kWp estimate | `src/enersynvra/api/commercial.py`, `src/enersynvra/platform/india.py` | Built, 2 tests |
| Procurement, asset lifecycle screens | `apps/web` placeholders | Planned (see build plan) |

## Run everything in Docker

```bash
docker compose up --build -d      # db, one-off setup (migrate + demo data), api, web
```

Open http://localhost:8080. The API is also on http://localhost:8000 (docs at `/docs`).
Change ports with `WEB_PORT`, `API_PORT` or `DB_PORT`; set `ENERSYNVRA_JWT_SECRET` before any shared use.
`docker compose down` stops it; `docker compose down -v` also deletes the database.

## Run it locally from source

Requirements: Python 3.12+, Node 20+, and PostgreSQL 16 (or Docker).

```bash
# 1. Database
docker compose up -d db                 # or use your own PostgreSQL 16 (user postgres / postgres)

# 2. Backend
pip install -e ".[dev]"
python scripts/db.py reset              # create database, apply migrations, load the demo company
uvicorn enersynvra.api.app:app --reload --port 8000

# 3. Web app (in another terminal)
cd apps/web
npm install
npm run dev                             # http://localhost:5173  (proxies /api to port 8000)
```

Sign in with **demo@iniksa.com** / **EnerSynvra@2026** (Admin, the only role that sees Settings).
Other demo users, same password, one per role:

| Email | Role | What they see |
|---|---|---|
| `sales@iniksa.com` | Sales | Leads and pipeline (edit); projects (view); no finance |
| `vikram@iniksa.com` | Sales | As Sales, plus Finance raised to View for him only |
| `rahul@iniksa.com` | Branch manager (custom) | A company-defined role: sales, engineering and projects (edit) |
| `projects@iniksa.com` | Projects | Survey, procurement and projects (edit); sales (view) |
| `service@iniksa.com` | Service | Energy and assets (edit) |
| `finance@iniksa.com` | Finance | Ledger and reports (manage); sales and projects (view) |
| `owner@iniksa.com` | Viewer | Everything, read-only |

Access is one role per user (a built-in role or a custom role the company defines in Settings, Roles)
plus optional per-module overrides (No access / View / Edit / Manage),
set by an Admin under Settings and checked by the server on every request.

The demo company, its customers, projects and alerts are fictional sample data.

### Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `ENERSYNVRA_DATABASE_URL` | `postgresql+psycopg://enersynvra_app:enersynvra_app@localhost:5432/enersynvra` | App connection (non-owner role, RLS applies) |
| `ENERSYNVRA_ADMIN_DATABASE_URL` | `postgresql+psycopg://postgres:postgres@localhost:5432/enersynvra` | Migrations and seeding only |
| `ENERSYNVRA_JWT_SECRET` | development value | **Set a long random secret in every real environment** |
| `ENERSYNVRA_JWT_TTL_MINUTES` | `480` | Access-token lifetime |
| `ENERSYNVRA_CORS_ORIGINS` | `http://localhost:5173` | Allowed browser origins |

Change the `enersynvra_app` role password in `migrations/001_init.sql` (or with `ALTER ROLE`) outside local development.

## Tests and checks

```bash
pytest                      # 52 tests: engine, golden ledger, property tests, API + tenant isolation
mypy src                    # strict type check
cd apps/web && npm run build   # TypeScript check + production build
```

API tests need a reachable PostgreSQL and use a separate `enersynvra_test` database; they are skipped otherwise.

## Layout

```
src/enersynvra/
  platform/     config, database sessions with tenant scoping, authentication
  posting/      posting engine, rules, in-memory and PostgreSQL ledgers, simulator, India EPC template
  api/          FastAPI app: auth, dashboard, CRM, projects, finance, energy
migrations/     SQL migrations (schema, row-level security, immutability triggers, app role)
scripts/db.py   migrate / seed / reset
apps/web/       React + TypeScript web app (Vite)
tests/          engine, golden ledger, property tests, API tests
docs/adr/       architecture decision records
```

## Known limits of this version

- Posting rules come from the illustrative India EPC template in code; rule storage and the rule editor come in Phase 1.
- The exception queue for refused postings is returned in the API response, not yet stored.
- Energy alerts are sample data; live inverter connections arrive in release 2.
- Account codes and tax treatment are illustrative and must be confirmed by a CA before customer use.
