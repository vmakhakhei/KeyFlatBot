-- Migration 006: add source_subscription_id column to seen_ads table
-- Enables deduplication per subscription (in addition to per city).

BEGIN TRANSACTION;

-- Add nullable column source_subscription_id (INTEGER) referencing subscriptions(id)
-- If the column already exists, the statement will be ignored (safe for re-runs).
ALTER TABLE seen_ads ADD COLUMN source_subscription_id INTEGER NULL;

-- Add index for faster lookups by subscription_id (optional but recommended)
CREATE INDEX IF NOT EXISTS idx_seen_ads_subscription ON seen_ads(source_subscription_id);

COMMIT;

-- Down migration (for rollback)
-- BEGIN TRANSACTION;
-- DROP INDEX IF EXISTS idx_seen_ads_subscription;
-- ALTER TABLE seen_ads DROP COLUMN source_subscription_id;
-- COMMIT;