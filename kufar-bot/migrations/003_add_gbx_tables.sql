-- Migration 003: add GBX-based subscription system tables
-- Creates tables for storing seen ads and city poll state for the new GBX system.
-- This migration is backward compatible and does not affect existing functionality.

BEGIN TRANSACTION;

-- Table for storing seen advertisements (global deduplication)
-- Used to track which ads have already been processed across all users
CREATE TABLE IF NOT EXISTS seen_ads (
    ad_id BIGINT PRIMARY KEY,
    city TEXT NOT NULL,
    list_time TIMESTAMP NOT NULL,
    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Index for faster lookups by city (common query pattern)
CREATE INDEX IF NOT EXISTS idx_seen_ads_city ON seen_ads(city);

-- Table for storing city poll state (last processed timestamp per city)
-- Used by the GBX scheduler to know where to resume polling
CREATE TABLE IF NOT EXISTS city_poll_state (
    city TEXT PRIMARY KEY,
    last_poll_timestamp TIMESTAMP NOT NULL
);

-- Optional: Add any missing columns to existing subscriptions table if needed
-- Currently no changes required to subscriptions table for GBX system

COMMIT;

-- Down migration (for rollback)
-- BEGIN TRANSACTION;
-- DROP INDEX idx_seen_ads_city;
-- DROP TABLE city_poll_state;
-- DROP TABLE seen_ads;
-- COMMIT;