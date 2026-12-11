-- ============================================================================
-- Axiom Financial Ledger & Analytics — Supabase / PostgreSQL Schema & Migrations
-- ============================================================================

-- 0. Drop derived objects first. PostgreSQL cannot ALTER a column's type while a
--    view depends on it, and both are recreated (with NUMERIC types) below.
DROP VIEW IF EXISTS view_monthly_user_summary;
DROP FUNCTION IF EXISTS get_user_running_balance(INT);

-- 1. Core Users Table (compatible with legacy table name "user")
CREATE TABLE IF NOT EXISTS "user" (
    id SERIAL PRIMARY KEY,
    username VARCHAR(50) NOT NULL UNIQUE,
    password VARCHAR(255) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_username ON "user" (username);

-- 2. Transactions Ledger with Exact Fixed-Point NUMERIC(12, 2)
CREATE TABLE IF NOT EXISTS transactions (
    id SERIAL PRIMARY KEY,
    date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    category VARCHAR(50) NOT NULL,
    amount NUMERIC(12, 2) NOT NULL CONSTRAINT ck_transactions_amount_positive CHECK (amount > 0),
    type VARCHAR(10) NOT NULL CONSTRAINT ck_transactions_type CHECK (type IN ('income', 'expense')),
    user_id INTEGER NOT NULL REFERENCES "user"(id) ON DELETE CASCADE
);

-- Upgrade the legacy Flask schema (DOUBLE PRECISION amount, no constraints) in place.
-- Every statement is guarded, so this file is safe to re-run.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'transactions'
          AND column_name = 'amount'
          AND data_type IN ('double precision', 'real')
    ) THEN
        ALTER TABLE transactions
            ALTER COLUMN amount TYPE NUMERIC(12, 2)
            USING ROUND(amount::numeric, 2);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'ck_transactions_amount_positive'
    ) THEN
        ALTER TABLE transactions
            ADD CONSTRAINT ck_transactions_amount_positive CHECK (amount > 0) NOT VALID;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'ck_transactions_type'
    ) THEN
        ALTER TABLE transactions
            ADD CONSTRAINT ck_transactions_type CHECK (type IN ('income', 'expense')) NOT VALID;
    END IF;
END $$;

-- 3. Performance Composite Indexes for Pagination & Analytics
CREATE INDEX IF NOT EXISTS idx_transactions_user_date
    ON transactions (user_id, date DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_transactions_user_cat
    ON transactions (user_id, category);
CREATE INDEX IF NOT EXISTS idx_transactions_user_type
    ON transactions (user_id, type);
CREATE INDEX IF NOT EXISTS idx_transactions_user_date_type
    ON transactions (user_id, date DESC, type);

-- 4. Statement Row Deduplication Fingerprints (SHA-256)
CREATE TABLE IF NOT EXISTS transaction_fingerprints (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES "user"(id) ON DELETE CASCADE,
    fingerprint VARCHAR(64) NOT NULL,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE CASCADE,
    CONSTRAINT uq_tx_fingerprint_user_hash UNIQUE (user_id, fingerprint)
);

CREATE INDEX IF NOT EXISTS idx_tx_fingerprints_user
    ON transaction_fingerprints (user_id);
CREATE INDEX IF NOT EXISTS idx_tx_fingerprints_tx
    ON transaction_fingerprints (transaction_id);

-- 5. Idempotency records for mutating ledger endpoints (24h retention, enforced in api/idempotency.py)
CREATE TABLE IF NOT EXISTS idempotency_records (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES "user"(id) ON DELETE CASCADE,
    idempotency_key VARCHAR(255) NOT NULL,
    endpoint VARCHAR(128) NOT NULL,
    payload_hash VARCHAR(64) NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_idempotency_user_key UNIQUE (user_id, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_idempotency_user_created
    ON idempotency_records (user_id, created_at DESC);

-- 6. Demo sandboxes: one row per throwaway "Try the demo" user, purged after 24h
CREATE TABLE IF NOT EXISTS demo_sandboxes (
    user_id INTEGER PRIMARY KEY REFERENCES "user"(id) ON DELETE CASCADE,
    created_at TIMESTAMP NOT NULL DEFAULT (NOW() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS ix_demo_sandboxes_created_at
    ON demo_sandboxes (created_at);

-- 7. Postgres View for Monthly User Cashflow Aggregates (Exact NUMERIC)
CREATE OR REPLACE VIEW view_monthly_user_summary AS
SELECT
    user_id,
    date_trunc('month', date) AS month,
    COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0)::NUMERIC(18, 2) AS total_income,
    COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0)::NUMERIC(18, 2) AS total_expense,
    COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE -amount END), 0)::NUMERIC(18, 2) AS net_savings,
    COUNT(*) AS transaction_count
FROM transactions
GROUP BY user_id, date_trunc('month', date);

-- 8. SQL Function for Exact Running Balance Trajectory
CREATE OR REPLACE FUNCTION get_user_running_balance(p_user_id INT)
RETURNS TABLE (
    id INT,
    tx_date TIMESTAMP,
    category VARCHAR,
    amount NUMERIC(12, 2),
    tx_type VARCHAR,
    running_balance NUMERIC(18, 2)
) LANGUAGE sql STABLE AS $$
    SELECT
        id,
        date AS tx_date,
        category,
        amount::NUMERIC(12, 2),
        type AS tx_type,
        SUM(CASE WHEN type = 'income' THEN amount ELSE -amount END)
            OVER (ORDER BY date ASC, id ASC)::NUMERIC(18, 2) AS running_balance
    FROM transactions
    WHERE user_id = p_user_id
    ORDER BY date ASC, id ASC;
$$;
