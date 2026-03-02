-- Migration 002: add draft_subscriptions table for storing subscription drafts
-- Enables step-by-step subscription creation/editing flow.

BEGIN TRANSACTION;

-- Create draft_subscriptions table (one draft per user)
CREATE TABLE draft_subscriptions (
    user_id INTEGER PRIMARY KEY,
    draft_json TEXT NOT NULL DEFAULT '{}',
    updated_at TIMESTAMP NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
);

-- Index for faster lookups (optional, but good practice)
CREATE INDEX idx_draft_subscriptions_user_id ON draft_subscriptions(user_id);

COMMIT;

-- Down migration (for rollback)
-- BEGIN TRANSACTION;
-- DROP INDEX idx_draft_subscriptions_user_id;
-- DROP TABLE draft_subscriptions;
-- COMMIT;
