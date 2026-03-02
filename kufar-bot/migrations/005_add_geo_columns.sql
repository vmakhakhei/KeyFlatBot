-- Migration 005: add last_known_lat and last_known_lon columns to user_settings
-- Enables storing user's last known geographic coordinates for location‑based search.

BEGIN TRANSACTION;

-- Add column last_known_lat (REAL, nullable)
ALTER TABLE user_settings ADD COLUMN last_known_lat REAL NULL;

-- Add column last_known_lon (REAL, nullable)
ALTER TABLE user_settings ADD COLUMN last_known_lon REAL NULL;

COMMIT;

-- Down migration (for rollback)
-- BEGIN TRANSACTION;
-- ALTER TABLE user_settings DROP COLUMN last_known_lon;
-- ALTER TABLE user_settings DROP COLUMN last_known_lat;
-- COMMIT;