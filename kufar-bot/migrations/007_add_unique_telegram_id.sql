-- Migration 007: add UNIQUE constraint on telegram_id in subscriptions table
-- Ensures each user can have at most one subscription.

BEGIN TRANSACTION;

-- Drop existing indexes that might conflict (if any)
DROP INDEX IF EXISTS idx_subscriptions_telegram_id;

-- Add UNIQUE constraint (SQLite does not support ADD CONSTRAINT, so we recreate table)
-- Since SQLite's ALTER TABLE doesn't support ADD UNIQUE, we need a more complex migration.
-- However, we can create a unique index, which will enforce uniqueness.
CREATE UNIQUE INDEX IF NOT EXISTS idx_subscriptions_telegram_id_unique ON subscriptions(telegram_id);

COMMIT;

-- Down migration (for rollback)
-- BEGIN TRANSACTION;
-- DROP INDEX IF EXISTS idx_subscriptions_telegram_id_unique;
-- CREATE INDEX IF NOT EXISTS idx_subscriptions_telegram_id ON subscriptions(telegram_id);
-- COMMIT;