# Axiom architecture

**Status:** implemented in v2.0.0
**Scope:** how Axiom keeps money exact, makes writes retry-safe, deduplicates statement imports, and isolates users;
what it deliberately does not do yet.

## 1. Goals

Axiom v2 replaced a Flask/Jinja app that stored amounts as `FLOAT`, exposed an unauthenticated `/init-db`, deleted
rows on `GET`, and created duplicates whenever a form or upload was retried. The rewrite is built around five
invariants:

1. A stored amount is exactly what the user entered, and every total is exact.
2. Retrying any create request never writes twice.
3. Importing overlapping statements never double-counts, and never drops a real transaction.
4. No query can read or change another user's rows.
5. The app runs statelessly on Vercel serverless functions against Supabase PostgreSQL.

## 2. Money representation

`0.1 + 0.2 != 0.3` in binary floating point, and the drift compounds across thousands of rows. Axiom never puts
an amount in a float on the server:

| Layer | Representation |
| --- | --- |
| Arithmetic (`api/money.py`) | `decimal.Decimal`, quantized to `0.01` with `ROUND_HALF_UP` |
| PostgreSQL | `NUMERIC(12, 2)` with `CHECK (amount > 0)` |
| SQLite (dev/test) | `BIGINT` minor units (paise) |
| JSON | 2-dp string (`"1234.50"`) plus integer `*_cents` (minor units, i.e. paise) |
| UI | formatted digit-by-digit from the string as ₹ with Indian grouping (`frontend/src/format.js`) |

**Why integer paise on SQLite instead of TEXT.** SQLite has no fixed-point type. `REAL` drifts; `TEXT` sorts
lexicographically (`"9.00" > "10.00"`) and `SUM()` silently coerces it to float. Integers keep `ORDER BY`,
comparisons and `SUM()` exact inside the database. The `MoneyNumeric` type decorator hides the difference, and
because `func.sum(Transaction.amount)` inherits that type, aggregates come back as `Decimal` on both dialects.
The ledger's global totals are therefore a single `GROUP BY type` query rather than a scan in Python.

**Input validation.** Pydantic rejects booleans, `NaN`/`Infinity`, values `<= 0`, more than 2 decimal places,
and anything above `₹9,99,99,99,999.99` (the `NUMERIC(12,2)` ceiling) with a `422`.

## 3. Idempotent writes

`POST /transactions` and `POST /transactions/batch` accept an `Idempotency-Key` header.

```mermaid
stateDiagram-v2
    [*] --> Lookup: hash canonical JSON body (SHA-256)
    Lookup --> Execute: key unseen, or older than 24h
    Lookup --> Replay: key seen, same endpoint and hash
    Lookup --> Conflict: key seen, different endpoint or hash
    Execute --> Commit: INSERT rows + INSERT idempotency_records (one DB transaction)
    Commit --> Created: 201
    Commit --> Race: unique violation on (user_id, key)
    Race --> Replay: concurrent twin committed first
    Replay --> [*]: stored status + body, X-Idempotent-Replayed: true
    Conflict --> [*]: 409 idempotency_key_conflict
    Created --> [*]
```

- **Atomicity.** The idempotency record and the ledger rows commit in the same transaction, so a crash can't
  leave one without the other.
- **Scope.** `UNIQUE (user_id, idempotency_key)`: keys are per user, so one tenant can't probe or block another.
- **Expiry.** Records older than 24 hours (`IDEMPOTENCY_TTL_HOURS`) are released on lookup, matching Stripe's
  documented retention window.
- **Client side.** A key only helps if the retry reuses it. The ledger form keeps one key per logical submission:
  it survives a failed attempt and is discarded on success or when the user edits the form. `api.js` also resends
  keyed requests on network errors and 502/503/504, with full-jitter backoff. Requests without a key are never
  retried automatically.

## 4. Statement import and deduplication

Uploads are parsed in memory (`io.BytesIO`, since Vercel's filesystem is read-only). Two layouts are accepted:
bank exports (`Date, Narration, Withdrawal Amt., Deposit Amt.`) and Axiom's own export
(`Date, Category, Amount, Type`), so an export can be re-imported.

Each row is fingerprinted:

```text
sha256(user_id | YYYY-MM-DD | lower(description) | amount:.2f | type | occurrence)
```

`occurrence` is the 1-based index of the row among identical `(date, description, amount, type)` rows **in the
same file**. Without it, two genuine ₹45 coffees on the same day would collapse into one and the ledger would
silently lose money. With it:

| Upload | Rows | Fingerprints | Result |
| --- | --- | --- | --- |
| Week 1 | coffee, coffee | `…|1`, `…|2` | 2 inserted |
| Week 1 again | coffee, coffee | `…|1`, `…|2` | 2 skipped |
| Overlapping statement | coffee ×3 | `…|1`, `…|2`, `…|3` | 2 skipped, 1 inserted |

Fingerprints live in `transaction_fingerprints` with `UNIQUE (user_id, fingerprint)` and `ON DELETE CASCADE` to
the transaction, so deleting an imported row lets a later import restore it. (SQLite only enforces cascades with
`PRAGMA foreign_keys=ON`, which the engine sets on every connection.) The whole file commits as one transaction;
if a concurrent upload wins the race on the unique constraint, nothing from this request is written and the
client gets a retryable `409 concurrent_import`. Rows with an unparseable date or no amount are reported as
`skipped_invalid` rather than dropped silently.

Exports prefix cells that start with `=`, `+`, `-` or `@` with `'`, so a category like `=HYPERLINK(...)` is not
executed when the file is opened in a spreadsheet.

## 5. Authentication and tenant isolation

- Passwords: bcrypt (cost 12), 8–72 bytes. Over 72 bytes is rejected rather than silently truncated.
- Sessions: HS256 JWT in an `HttpOnly`, `SameSite=Lax`, `Secure` (in production) cookie. The SPA is same-origin,
  so it never handles the token; `Authorization: Bearer` remains available for API clients.
- Login runs a bcrypt comparison even when the username doesn't exist, so response time doesn't reveal which
  usernames are registered.
- In production the app refuses to start without a `SECRET_KEY` of at least 32 bytes. The Flask version fell
  back to a hardcoded string, which let anyone mint sessions.
- Every query filters on `user_id` from the verified token. Reads, updates and deletes of another user's row
  return `404`, not `403`, so IDs can't be enumerated.

### Demo sandboxes

The public demo has to be one click, but a single shared demo account would be overwritten by every visitor.
`POST /auth/demo` creates a fresh user `demo_<8 hex>` with an unusable password hash, seeds 12 months of
deterministic transactions, and records it in `demo_sandboxes`, all in one transaction. Each call first deletes
sandboxes older than `DEMO_SANDBOX_TTL_HOURS` (24) with everything they own, and returns `503` with `Retry-After`
once `DEMO_SANDBOX_MAX_ACTIVE` (200) are live, which bounds how much the public endpoint can write. The `demo_`
prefix is reserved at registration. `demo_sandboxes` is a side table rather than a column on `user`, so existing
deployments pick it up through `create_all` without an `ALTER TABLE`.

## 6. Schema and indexes

Every ledger query starts with `user_id`, so the composite indexes lead with it:

| Index | Serves |
| --- | --- |
| `(user_id, date DESC, id DESC)` | paginated ledger, date-windowed analytics |
| `(user_id, category)` | category filter |
| `(user_id, type)` | income/expense filter, global totals |
| `(user_id, date DESC, type)` | date-windowed expense aggregation |
| `UNIQUE (user_id, fingerprint)` | import dedup |
| `UNIQUE (user_id, idempotency_key)` | idempotency lookup |

`supabase_migrations.sql` is hand-written and re-runnable. It upgrades the original schema in place (`FLOAT`
→ `NUMERIC(12,2)` via `ROUND`, adds the check constraints as `NOT VALID`), and drops/recreates the dependent view
first because PostgreSQL can't change a column's type under a view. CI applies it to PostgreSQL 16 and runs the
full test suite against the result.

## 7. Serverless considerations

- **Connections.** `api/config.py` normalizes `postgres://` URLs to the installed psycopg driver, forces
  `sslmode=require` for remote hosts, and sets `pool_pre_ping` and `pool_recycle=300` so connections dropped
  while a function is frozen are replaced, not reused. For high concurrency, point `DATABASE_URL` at
  Supabase's transaction pooler (port 6543).
- **Schema bootstrap.** Tables are created at import time because serverless runtimes don't reliably run ASGI
  lifespan hooks. `create_all` is a no-op once the schema exists.
- **Observability.** Each request gets an `X-Request-Id` (or keeps the caller's), echoed in the response header
  and in every error body, and logged with unhandled exceptions.

## 8. Known limitations and next steps

- **Analytics loads the filtered rows into Python.** This is fine for a personal ledger (thousands of rows) and keeps
  the logic easy to test. Past roughly 10^5 rows per user, the monthly, category and running-balance series should
  move to SQL (`date_trunc` + window functions; the migration already ships a `get_user_running_balance` function).
- **No rate limiting** on login or registration. On Vercel this belongs at the edge (WAF rules) or in a shared
  store like Redis, not in-process.
- **Single currency (INR), naive dates.** Every amount is in rupees and carries no currency code; dates have no timezone. Multi-currency
  would need a currency column and per-currency aggregation, never summing across currencies.
- **Single signing key.** There is no key rotation; rotating `SECRET_KEY` signs everyone out. A `kid` header and
  a key ring would fix this.
- **Edited imports keep their original fingerprint.** If you fix the category of an imported row, re-importing
  the statement still (correctly) skips it, but the fingerprint no longer matches the row's current fields.
