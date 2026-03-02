-- Migration 001: add user status, archived_settings, consent_log
-- Upgrades the schema to support notification management for existing users.

BEGIN TRANSACTION;

-- Step 1: Add status column to users table
-- We'll use a TEXT column with CHECK constraint for simplicity (SQLite doesn't have native ENUM)
ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'unregistered'
    CHECK (status IN ('unregistered', 'configured_active', 'configured_paused', 'in_setup'));

-- Step 2: Create archived_settings table
CREATE TABLE archived_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    settings JSON NOT NULL,
    archived_at TIMESTAMP NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
);

-- Step 3: Create consent_log table
CREATE TABLE consent_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    metadata JSON,
    ts TIMESTAMP NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
);

-- Step 4: Backfill status for existing users
-- If a user has any subscription and delivery_mode = 'all' or 'only_new' -> configured_active
-- If a user has any subscription but delivery_mode is not set or unknown -> configured_paused
-- If a user has no subscriptions -> unregistered (already default)
UPDATE users
SET status = CASE
    WHEN EXISTS (
        SELECT 1 FROM user_settings us
        WHERE us.telegram_id = users.telegram_id
        AND us.delivery_mode IN ('all', 'only_new')
    ) THEN 'configured_active'
    WHEN EXISTS (
        SELECT 1 FROM subscriptions s
        WHERE s.telegram_id = users.telegram_id
    ) THEN 'configured_paused'
    ELSE 'unregistered'
END;

-- Step 5: Create indexes for performance
CREATE INDEX idx_users_status ON users(status);
CREATE INDEX idx_archived_settings_user_id ON archived_settings(user_id);
CREATE INDEX idx_consent_log_user_id ON consent_log(user_id);

COMMIT;

-- Down migration (for rollback)
-- BEGIN TRANSACTION;
-- DROP INDEX idx_consent_log_user_id;
-- DROP INDEX idx_archived_settings_user_id;
-- DROP INDEX idx_users_status;
-- DROP TABLE consent_log;
-- DROP TABLE archived_settings;
-- ALTER TABLE users DROP COLUMN status;
-- COMMIT;