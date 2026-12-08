CREATE TABLE IF NOT EXISTS billing_ledger (
    transaction_id UUID PRIMARY KEY,
    user_id BIGINT NOT NULL CHECK (user_id > 0),
    amount_inr NUMERIC(14, 2) NOT NULL CHECK (amount_inr > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_billing_ledger_user_created
    ON billing_ledger (user_id, created_at, transaction_id);
