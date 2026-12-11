# Axiom: Financial Ledger & Analytics

[![CI](https://github.com/Caravaleer/finance-analysis-tool/actions/workflows/ci.yml/badge.svg)](https://github.com/Caravaleer/finance-analysis-tool/actions/workflows/ci.yml)

**Live demo:** https://finance-analysis-tool.vercel.app (click **Open demo sandbox**; no sign-up needed)

Axiom is a personal finance ledger with cashflow analytics. You record income and expenses by hand or by
importing bank statements (CSV/XLS/XLSX), and the dashboard shows monthly cashflow, category breakdowns, a
running balance, period-over-period changes, and a burn-rate projection for the rest of the month.

All amounts are Indian rupees (₹), shown with Indian digit grouping (₹12,34,567.89).

**Stack:** FastAPI · SQLAlchemy 2 · Pydantic v2 · PostgreSQL (Supabase) · React 18 + Vite + Recharts · Vercel

## Engineering highlights

| Problem | What Axiom does | Where |
| --- | --- | --- |
| Floats can't represent `0.10` exactly | Money is `Decimal` end to end: `NUMERIC(12,2)` in PostgreSQL, integer paise in SQLite, 2-dp strings in JSON. Totals are `SUM()`ed in the database, exactly. | [`api/money.py`](api/money.py), [`api/models.py`](api/models.py) |
| A retried POST creates a duplicate transaction | `Idempotency-Key` header: same key + same body replays the stored response; same key + different body is a `409`. The web client keeps one key per submission and retries transient failures with it. | [`api/idempotency.py`](api/idempotency.py), [`frontend/src/api.js`](frontend/src/api.js) |
| Overlapping bank statements double-count rows | Each imported row gets a SHA-256 fingerprint that includes its occurrence index, so re-uploads are skipped but two genuine identical purchases on one day are both kept. | [`api/statements.py`](api/statements.py) |
| A public demo account gets vandalized | Every demo click provisions a private, seeded sandbox user that is deleted after 24 hours, with a cap on live sandboxes. | [`api/auth.py`](api/auth.py) |
| Session theft and weak deploy config | HttpOnly `SameSite=Lax` JWT cookie (never readable by JS); bcrypt; the API refuses to start in production without a 32-byte `SECRET_KEY`. | [`api/auth.py`](api/auth.py), [`api/config.py`](api/config.py) |

Design rationale, failure modes and known limitations are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Architecture

```mermaid
flowchart LR
    SPA["React SPA<br/>(Vite build)"] -->|same-origin /api/*| API["FastAPI app<br/>api/index.py"]
    API --> Auth["auth.py<br/>JWT cookie, sandboxes"]
    API --> Idem["idempotency.py"]
    API --> Stmt["statements.py<br/>import / export"]
    API --> Analytics["analytics.py<br/>KPIs, projection"]
    Auth & Idem & Stmt & Analytics --> DB[("PostgreSQL (Supabase)<br/>SQLite for local dev")]
```

On Vercel, `vercel.json` routes `/api/*` to the Python function and everything else to the static SPA.

## API

Interactive docs are served at [`/api/docs`](https://finance-analysis-tool.vercel.app/api/docs). Every response
carries an `X-Request-Id` header, and every error has the same shape:

```json
{
  "error": {
    "type": "idempotency_error",
    "code": "idempotency_key_conflict",
    "message": "The provided Idempotency-Key was already used for a different request payload or endpoint.",
    "param": "Idempotency-Key",
    "request_id": "req_a1b2c3d4e5f60718"
  }
}
```

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/api/healthz` | `503` if the database is unreachable |
| `POST` | `/api/v1/auth/register` · `/login` · `/logout` | Sets / clears the session cookie |
| `GET` | `/api/v1/auth/me` | Current user, including `is_demo` |
| `POST` | `/api/v1/auth/demo` | Creates a private seeded sandbox and signs into it (`201`) |
| `GET` | `/api/v1/transactions` | Paginated; filters: `search`, `type`, `category`, `start_date`, `end_date` |
| `POST` | `/api/v1/transactions` | Accepts `Idempotency-Key` |
| `POST` | `/api/v1/transactions/batch` | Up to 500 rows in one DB transaction; accepts `Idempotency-Key` |
| `GET` / `PATCH` / `DELETE` | `/api/v1/transactions/{id}` | Owner-scoped; other users get `404` |
| `POST` | `/api/v1/transactions/import` | Multipart upload; returns `inserted_count`, `skipped_duplicates`, `skipped_invalid` |
| `GET` | `/api/v1/transactions/export?format=csv\|xlsx` | Formula-injection-safe export |
| `GET` | `/api/v1/analytics` | KPIs, monthly series, categories, running balance, month-over-month, insights |
| `GET` | `/api/v1/analytics/categories` | Distinct categories |
| `POST` | `/api/v1/analytics/projection` | Burn rate and safe daily spend for the rest of the period |

## Run locally

Requires Python 3.11+ and Node 20+.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

uvicorn api.index:app --reload --port 8000     # API on :8000, uses ./finances.db
npm --prefix frontend install
npm --prefix frontend run dev                  # UI on :5173, proxies /api to :8000
```

No configuration is needed for local development. To point at PostgreSQL, copy `.env.example` to `.env` and set
`DATABASE_URL`. To create a regular account with sample data: `python seed_demo_data.py --username alice`.

## Tests

```bash
ruff check . && ruff format --check .
python -m pytest                                   # SQLite, one fresh database per test
AXIOM_TEST_DATABASE_URL=postgresql://... pytest    # same suite against PostgreSQL
```

CI runs lint, the suite on SQLite, the suite on PostgreSQL 16 after applying `supabase_migrations.sql`
(which checks the hand-written SQL and the ORM agree), and the frontend build.

## Deploy (Vercel + Supabase)

1. Run [`supabase_migrations.sql`](supabase_migrations.sql) in the Supabase SQL editor. It is safe to re-run and
   upgrades the original float-based schema in place.
2. In Vercel project settings, set `DATABASE_URL` and `SECRET_KEY` (32+ bytes). Without `SECRET_KEY` the API will
   not start in production.

## Layout

```
api/            FastAPI app: index.py (routes), auth, idempotency, statements, analytics, money, models, schemas
frontend/       React SPA (Vite)
tests/          pytest suite
docs/           Architecture notes
supabase_migrations.sql
```
