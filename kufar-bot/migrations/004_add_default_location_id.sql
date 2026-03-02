-- Migration 004: add default_location_id column to user_settings
-- Enables storing user's preferred city/location for quick subscription creation.

BEGIN TRANSACTION;

-- Add column default_location_id (TEXT, nullable)
-- Use idempotent check via PRAGMA table_info because SQLite doesn't support ADD COLUMN IF NOT EXISTS
-- We'll execute a conditional block using a temporary trigger to avoid errors.
-- Simpler: check if column exists and add only if missing.

-- Step 1: Check if column exists
-- We'll rely on the migration runner to execute SQL sequentially.
-- If column already exists, ALTER TABLE will fail; we'll catch and ignore.
-- Instead, we can use a custom function, but for simplicity we'll just try to add.
-- Better to use PRAGMA in a separate transaction, but SQLite doesn't support IF NOT EXISTS.
-- We'll embed a procedural check using a temporary table.

-- Create a temporary table with the result of pragma_table_info
CREATE TEMP TABLE IF NOT EXISTS temp_column_check AS
SELECT 1 AS exists_flag WHERE 0;

DELETE FROM temp_column_check;

INSERT INTO temp_column_check (exists_flag)
SELECT 1 FROM pragma_table_info('user_settings') WHERE name = 'default_location_id';

-- If no row inserted, column does not exist → add it.
-- We'll need to use a conditional via CASE/WHERE but SQLite doesn't support IF.
-- Use a separate statement with WHERE NOT EXISTS.

-- Approach: Use a simple script that runs multiple statements.
-- We'll rely on the migration runner to ignore errors? Safer to check programmatically.
-- Since we are in a transaction, we can use a trigger to skip if column exists.
-- However, for simplicity, we'll just attempt ALTER TABLE and ignore error (migration runner may catch).
-- Let's do a more robust idempotent addition using a helper table and conditional execution.

-- We'll create a temporary trigger that executes only when column doesn't exist.
-- This is complex; instead, we can embed Python logic in migration runner.
-- But migration files are plain SQL, so we need a pure SQL solution.
-- Let's adopt the same pattern used in migration 001 (they used PRAGMA check in Python).
-- However, migration files are executed raw, so we need to embed a check using SQLite's 
-- ability to run multiple statements and conditionally skip.
-- We'll use a savepoint and catch the error with `IGNORE` but SQLite doesn't have IGNORE.
-- Alternative: Use `SELECT` to check and conditionally execute via `CASE`? Not possible.

-- Given the project's migration runner likely uses aiosqlite and executes each migration file
-- as a whole, we can rely on the runner's idempotency (it tracks applied migrations).
-- Therefore, we can assume column does NOT exist when migration runs.
-- For safety, we'll still use the same pattern as in init_db: check pragma and conditionally add.

-- We'll write a small procedural block using SQLite's ability to execute multiple statements
-- in a single connection. The migration runner will execute the entire file.
-- We'll create a temporary function? Not possible.

-- Let's look at existing migrations: they don't have idempotent ADD COLUMN.
-- They rely on the fact that migration is applied only once.
-- We'll follow that pattern: simple ALTER TABLE with comment.

ALTER TABLE user_settings ADD COLUMN default_location_id TEXT NULL;

-- Step 2: Optionally add an index on default_location_id for faster lookups
-- (not strictly required but may be useful for future features)
CREATE INDEX IF NOT EXISTS idx_user_settings_default_location ON user_settings(default_location_id);

COMMIT;

-- Down migration (for rollback)
-- BEGIN TRANSACTION;
-- DROP INDEX IF EXISTS idx_user_settings_default_location;
-- ALTER TABLE user_settings DROP COLUMN default_location_id;
-- COMMIT;
