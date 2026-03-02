# src/storage.py
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import aiosqlite

LOGGER = logging.getLogger("kufar")

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "db.sqlite"
DELIVERY_MODE_ALL = "all"
DELIVERY_MODE_ONLY_NEW = "only_new"
DEFAULT_DELIVERY_MODE = DELIVERY_MODE_ONLY_NEW
VALID_DELIVERY_MODES = {DELIVERY_MODE_ALL, DELIVERY_MODE_ONLY_NEW}

# User statuses
USER_STATUS_UNREGISTERED = "unregistered"
USER_STATUS_CONFIGURED_ACTIVE = "configured_active"
USER_STATUS_CONFIGURED_PAUSED = "configured_paused"
USER_STATUS_IN_SETUP = "in_setup"
VALID_USER_STATUSES = {
    USER_STATUS_UNREGISTERED,
    USER_STATUS_CONFIGURED_ACTIVE,
    USER_STATUS_CONFIGURED_PAUSED,
    USER_STATUS_IN_SETUP,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


async def init_db(db_path: Path | str = DB_PATH) -> None:
    """Initialize SQLite schema if it doesn't exist."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    async with aiosqlite.connect(str(path)) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                created_at TEXT NOT NULL
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                location_id TEXT NOT NULL,
                rooms TEXT,
                price_min INTEGER,
                price_max INTEGER,
                created_at TEXT NOT NULL,
                FOREIGN KEY (telegram_id) REFERENCES users(telegram_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_settings (
                telegram_id INTEGER PRIMARY KEY,
                delivery_mode TEXT NOT NULL DEFAULT 'only_new',
                default_location_id TEXT DEFAULT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (telegram_id) REFERENCES users(telegram_id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS user_seen_ads (
                telegram_id INTEGER NOT NULL,
                ad_id TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                first_sent_at TEXT,
                source_subscription_id INTEGER,
                PRIMARY KEY (telegram_id, ad_id),
                FOREIGN KEY (telegram_id) REFERENCES users(telegram_id),
                FOREIGN KEY (source_subscription_id) REFERENCES subscriptions(id)
            )
            """
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS subscription_state (
                subscription_id INTEGER PRIMARY KEY,
                anchor_ad_id TEXT,
                last_scan_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (subscription_id) REFERENCES subscriptions(id)
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_user_seen_ads_telegram ON user_seen_ads(telegram_id)"
        )
        # Add status column to users if not exists (SQLite doesn't support ALTER ADD COLUMN IF NOT EXISTS)
        # We'll use a try-catch approach via executing a separate statement.
        # Instead, we can check pragma table_info.
        # For simplicity, we'll just run the migration SQL from file.
        # We'll embed the migration logic here.
        # Check if status column exists
        cursor = await db.execute("PRAGMA table_info(users)")
        rows = await cursor.fetchall()
        columns = {row[1] for row in rows}
        if "status" not in columns:
            await db.execute(
                """
                ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'unregistered'
                    CHECK (status IN ('unregistered', 'configured_active', 'configured_paused', 'in_setup'))
                """
            )
            # Backfill status for existing users
            await db.execute("""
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
                END
            """)
        # Add default_location_id column to user_settings if not exists
        cursor = await db.execute("PRAGMA table_info(user_settings)")
        rows = await cursor.fetchall()
        columns = {row[1] for row in rows}
        if "default_location_id" not in columns:
            await db.execute(
                """
                ALTER TABLE user_settings ADD COLUMN default_location_id TEXT DEFAULT NULL
                """
            )
        # Add last_known_lat and last_known_lon columns to user_settings if not exists
        if "last_known_lat" not in columns:
            await db.execute(
                """
                ALTER TABLE user_settings ADD COLUMN last_known_lat REAL DEFAULT NULL
                """
            )
        if "last_known_lon" not in columns:
            await db.execute(
                """
                ALTER TABLE user_settings ADD COLUMN last_known_lon REAL DEFAULT NULL
                """
            )
        # Create archived_settings table if not exists
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS archived_settings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                settings TEXT NOT NULL,
                archived_at TIMESTAMP NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_archived_settings_user_id ON archived_settings(user_id)"
        )
        # Create consent_log table if not exists
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS consent_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                metadata TEXT,
                ts TIMESTAMP NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_consent_log_user_id ON consent_log(user_id)"
        )
        # Create draft_subscriptions table if not exists
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS draft_subscriptions (
                user_id INTEGER PRIMARY KEY,
                draft_json TEXT NOT NULL DEFAULT '{}',
                updated_at TIMESTAMP NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_draft_subscriptions_user_id ON draft_subscriptions(user_id)"
        )
        await _migrate_subscriptions_gtsy_to_location_id(db)
        await _backfill_user_settings(db)
        await _backfill_subscription_state(db)
        
        # GBX system tables (migration 003)
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_ads (
                ad_id BIGINT PRIMARY KEY,
                city TEXT NOT NULL,
                list_time TIMESTAMP NOT NULL,
                detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_seen_ads_city ON seen_ads(city)"
        )
        await db.execute(
            """
            CREATE TABLE IF NOT EXISTS city_poll_state (
                city TEXT PRIMARY KEY,
                last_poll_timestamp TIMESTAMP NOT NULL
            )
            """
        )
        
        await db.commit()

    LOGGER.info("db_initialized", extra={"event": "db_initialized", "path": str(path)})


async def add_user(telegram_id: int, db_path: Path | str = DB_PATH) -> None:
    """Insert user if not exists."""
    now = _utc_now()
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (telegram_id, created_at, status) VALUES (?, ?, ?)",
            (telegram_id, now, USER_STATUS_UNREGISTERED),
        )
        await db.execute(
            """
            INSERT OR IGNORE INTO user_settings (telegram_id, delivery_mode, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (telegram_id, DEFAULT_DELIVERY_MODE, now, now),
        )
        await db.commit()


async def get_user_status(telegram_id: int, db_path: Path | str = DB_PATH) -> str:
    """Get user status, defaulting to unregistered."""
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        cursor = await db.execute(
            "SELECT status FROM users WHERE telegram_id = ?",
            (telegram_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return USER_STATUS_UNREGISTERED
        status = str(row[0])
        if status not in VALID_USER_STATUSES:
            return USER_STATUS_UNREGISTERED
        return status


async def set_user_status(
    telegram_id: int,
    status: str,
    db_path: Path | str = DB_PATH,
) -> None:
    """Update user status."""
    if status not in VALID_USER_STATUSES:
        raise ValueError(f"Invalid status: {status}")
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        await db.execute(
            "UPDATE users SET status = ? WHERE telegram_id = ?",
            (status, telegram_id),
        )
        await db.commit()


async def update_user_status_based_on_subscriptions(
    telegram_id: int,
    db_path: Path | str = DB_PATH,
) -> None:
    """
    Recalculate user status based on subscriptions and delivery mode.
    Rules:
    - If user has at least one subscription and delivery_mode in ('all', 'only_new'): configured_active
    - If user has at least one subscription but delivery_mode not in ('all', 'only_new'): configured_paused
    - If user has no subscriptions: unregistered
    """
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        # Check if user has any subscriptions
        cursor = await db.execute(
            "SELECT COUNT(*) FROM subscriptions WHERE telegram_id = ?",
            (telegram_id,),
        )
        sub_count = (await cursor.fetchone())[0]
        await cursor.close()
        
        if sub_count == 0:
            new_status = USER_STATUS_UNREGISTERED
        else:
            # Check delivery_mode
            cursor = await db.execute(
                "SELECT delivery_mode FROM user_settings WHERE telegram_id = ?",
                (telegram_id,),
            )
            row = await cursor.fetchone()
            await cursor.close()
            mode = row[0] if row else DEFAULT_DELIVERY_MODE
            if mode in (DELIVERY_MODE_ALL, DELIVERY_MODE_ONLY_NEW):
                new_status = USER_STATUS_CONFIGURED_ACTIVE
            else:
                new_status = USER_STATUS_CONFIGURED_PAUSED
        
        # Update status if different
        cursor = await db.execute(
            "SELECT status FROM users WHERE telegram_id = ?",
            (telegram_id,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        current_status = row[0] if row else USER_STATUS_UNREGISTERED
        if current_status != new_status:
            await db.execute(
                "UPDATE users SET status = ? WHERE telegram_id = ?",
                (new_status, telegram_id),
            )
            await db.commit()


async def archive_user_settings(
    telegram_id: int,
    settings: dict,
    db_path: Path | str = DB_PATH,
) -> int:
    """Archive user settings into archived_settings table, returns archive id."""
    import json
    now = _utc_now()
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        cursor = await db.execute(
            """
            INSERT INTO archived_settings (user_id, settings, archived_at)
            VALUES (?, ?, ?)
            """,
            (telegram_id, json.dumps(settings), now),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def get_archived_settings(
    user_id: int,
    limit: int = 10,
    db_path: Path | str = DB_PATH,
) -> list[dict]:
    """Retrieve archived settings for a user, most recent first."""
    import json
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT id, settings, archived_at
            FROM archived_settings
            WHERE user_id = ?
            ORDER BY archived_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        )
        rows = await cursor.fetchall()
        result = []
        for row in rows:
            result.append({
                "id": row["id"],
                "settings": json.loads(row["settings"]),
                "archived_at": row["archived_at"],
            })
        return result


async def log_consent(
    user_id: int,
    action: str,
    metadata: dict | None = None,
    db_path: Path | str = DB_PATH,
) -> int:
    """Log a consent action, returns log id."""
    import json
    now = _utc_now()
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        cursor = await db.execute(
            """
            INSERT INTO consent_log (user_id, action, metadata, ts)
            VALUES (?, ?, ?, ?)
            """,
            (user_id, action, json.dumps(metadata) if metadata else None, now),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def add_subscription(
    telegram_id: int,
    location_id: str,
    rooms: Optional[str],
    price_min: Optional[int],
    price_max: Optional[int],
    db_path: Path | str = DB_PATH,
) -> int:
    """Create or update a subscription and return its id."""
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        # Check if subscription already exists
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT id FROM subscriptions WHERE telegram_id = ?",
            (telegram_id,),
        )
        row = await cursor.fetchone()
        if row:
            subscription_id = row["id"]
            # Update existing subscription
            await db.execute(
                """
                UPDATE subscriptions
                SET location_id = ?, rooms = ?, price_min = ?, price_max = ?, created_at = ?
                WHERE id = ?
                """,
                (location_id, rooms, price_min, price_max, now, subscription_id),
            )
            # Ensure subscription_state exists (should already exist)
            await db.execute(
                """
                INSERT OR IGNORE INTO subscription_state (subscription_id, anchor_ad_id, last_scan_at, created_at, updated_at)
                VALUES (?, NULL, NULL, ?, ?)
                """,
                (subscription_id, now, now),
            )
        else:
            # Insert new subscription
            cursor = await db.execute(
                """
                INSERT INTO subscriptions (telegram_id, location_id, rooms, price_min, price_max, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (telegram_id, location_id, rooms, price_min, price_max, now),
            )
            subscription_id = int(cursor.lastrowid)
            await db.execute(
                """
                INSERT OR IGNORE INTO subscription_state (subscription_id, anchor_ad_id, last_scan_at, created_at, updated_at)
                VALUES (?, NULL, NULL, ?, ?)
                """,
                (subscription_id, now, now),
            )
        await db.commit()
        # Update user status based on subscriptions
        await update_user_status_based_on_subscriptions(telegram_id, db_path)
        return subscription_id


async def list_subscriptions(telegram_id: int, db_path: Path | str = DB_PATH) -> List[Dict[str, Any]]:
    """List subscriptions for a user."""
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT id, location_id, rooms, price_min, price_max, created_at
            FROM subscriptions
            WHERE telegram_id = ?
            ORDER BY id
            """,
            (telegram_id,),
        )
        rows = await cursor.fetchall()
        return [dict(row) for row in rows]


async def list_subscription_user_ids(db_path: Path | str = DB_PATH) -> List[int]:
    """List distinct telegram ids that have at least one subscription."""
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT DISTINCT telegram_id
            FROM subscriptions
            ORDER BY telegram_id
            """
        )
        rows = await cursor.fetchall()
        return [int(row[0]) for row in rows]


async def remove_subscription(
    telegram_id: int,
    subscription_id: int,
    db_path: Path | str = DB_PATH,
) -> bool:
    """Remove a subscription by id for a user."""
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            "DELETE FROM subscriptions WHERE id = ? AND telegram_id = ?",
            (subscription_id, telegram_id),
        )
        await db.commit()
        # Update user status based on subscriptions
        await update_user_status_based_on_subscriptions(telegram_id, db_path)
        return cursor.rowcount > 0


def _validate_delivery_mode(mode: str) -> str:
    normalized = (mode or "").strip().lower()
    if normalized not in VALID_DELIVERY_MODES:
        raise ValueError(f"Invalid delivery_mode: {mode}")
    return normalized


async def get_user_delivery_mode(telegram_id: int, db_path: Path | str = DB_PATH) -> str:
    """Get user delivery mode, creating default settings row if missing."""
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO user_settings (telegram_id, delivery_mode, default_location_id, created_at, updated_at)
            VALUES (?, ?, NULL, ?, ?)
            """,
            (telegram_id, DEFAULT_DELIVERY_MODE, now, now),
        )
        cursor = await db.execute(
            "SELECT delivery_mode FROM user_settings WHERE telegram_id = ?",
            (telegram_id,),
        )
        row = await cursor.fetchone()
        await db.commit()
        if not row:
            return DEFAULT_DELIVERY_MODE
        return str(row[0])


async def set_user_delivery_mode(telegram_id: int, mode: str, db_path: Path | str = DB_PATH) -> str:
    """Set user delivery mode and return normalized mode."""
    normalized = _validate_delivery_mode(mode)
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO user_settings (telegram_id, delivery_mode, created_at, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                delivery_mode = excluded.delivery_mode,
                updated_at = excluded.updated_at
            """,
            (telegram_id, normalized, now, now),
        )
        await db.commit()
        # Update user status based on subscriptions
        await update_user_status_based_on_subscriptions(telegram_id, db_path)
    return normalized


async def get_user_settings(telegram_id: int, db_path: Path | str = DB_PATH) -> dict:
    """Get user settings (delivery_mode, default_location_id, last_known_lat, last_known_lon)."""
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT delivery_mode, default_location_id, last_known_lat, last_known_lon
            FROM user_settings
            WHERE telegram_id = ?
            """,
            (telegram_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            # create default row
            now = _utc_now()
            await db.execute(
                """
                INSERT OR IGNORE INTO user_settings (
                    telegram_id, delivery_mode, default_location_id,
                    last_known_lat, last_known_lon,
                    created_at, updated_at
                )
                VALUES (?, ?, NULL, NULL, NULL, ?, ?)
                """,
                (telegram_id, DEFAULT_DELIVERY_MODE, now, now),
            )
            await db.commit()
            return {
                "delivery_mode": DEFAULT_DELIVERY_MODE,
                "default_location_id": None,
                "last_known_lat": None,
                "last_known_lon": None,
            }
        return {
            "delivery_mode": str(row["delivery_mode"]),
            "default_location_id": row["default_location_id"],
            "last_known_lat": row["last_known_lat"],
            "last_known_lon": row["last_known_lon"],
        }


async def set_user_settings(
    telegram_id: int,
    delivery_mode: Optional[str] = None,
    default_location_id: Optional[str] = None,
    db_path: Path | str = DB_PATH,
) -> None:
    """Update user settings (delivery_mode and/or default_location_id)."""
    updates = []
    params = []
    now = _utc_now()
    if delivery_mode is not None:
        normalized = _validate_delivery_mode(delivery_mode)
        updates.append("delivery_mode = ?")
        params.append(normalized)
    updates.append("default_location_id = ?")
    params.append(default_location_id)
    if not updates:
        return
    updates.append("updated_at = ?")
    params.append(now)
    async with aiosqlite.connect(db_path) as db:
        # Determine values for insert (used only if row missing)
        insert_delivery = delivery_mode if delivery_mode is not None else DEFAULT_DELIVERY_MODE
        insert_location = default_location_id
        await db.execute(
            """
            INSERT INTO user_settings (telegram_id, delivery_mode, default_location_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
            """ + ", ".join(updates),
            (telegram_id, insert_delivery, insert_location, now, now, *params),
        )
        await db.commit()
        # Update user status based on subscriptions if delivery_mode changed
        if delivery_mode is not None:
            await update_user_status_based_on_subscriptions(telegram_id, db_path)


async def set_user_geo(
    user_id: int,
    lat: float,
    lon: float,
    db_path: Path | str = DB_PATH,
) -> None:
    """Update user's last known geographic coordinates."""
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO user_settings (telegram_id, last_known_lat, last_known_lon, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                last_known_lat = excluded.last_known_lat,
                last_known_lon = excluded.last_known_lon,
                updated_at = excluded.updated_at
            """,
            (user_id, lat, lon, now, now),
        )
        await db.commit()


async def get_user_geo(
    user_id: int,
    db_path: Path | str = DB_PATH,
) -> tuple[float, float] | None:
    """Retrieve user's last known geographic coordinates, if any."""
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT last_known_lat, last_known_lon
            FROM user_settings
            WHERE telegram_id = ?
            """,
            (user_id,),
        )
        row = await cursor.fetchone()
        if not row or row[0] is None or row[1] is None:
            return None
        return (float(row[0]), float(row[1]))


async def get_subscription_anchor(subscription_id: int, db_path: Path | str = DB_PATH) -> str | None:
    """Get anchor ad id for a subscription."""
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            "SELECT anchor_ad_id FROM subscription_state WHERE subscription_id = ?",
            (subscription_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return None
        value = row[0]
        return str(value) if value is not None else None


async def set_subscription_anchor(subscription_id: int, anchor_ad_id: str | None, db_path: Path | str = DB_PATH) -> None:
    """Upsert subscription anchor and touch last_scan_at."""
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO subscription_state (subscription_id, anchor_ad_id, last_scan_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(subscription_id) DO UPDATE SET
                anchor_ad_id = excluded.anchor_ad_id,
                last_scan_at = excluded.last_scan_at,
                updated_at = excluded.updated_at
            """,
            (subscription_id, anchor_ad_id, now, now, now),
        )
        await db.commit()


async def touch_subscription_scan(subscription_id: int, db_path: Path | str = DB_PATH) -> None:
    """Update only last_scan_at timestamp for a subscription state row."""
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO subscription_state (subscription_id, anchor_ad_id, last_scan_at, created_at, updated_at)
            VALUES (?, NULL, ?, ?, ?)
            ON CONFLICT(subscription_id) DO UPDATE SET
                last_scan_at = excluded.last_scan_at,
                updated_at = excluded.updated_at
            """,
            (subscription_id, now, now, now),
        )
        await db.commit()


async def has_seen_ad(telegram_id: int, ad_id: str, db_path: Path | str = DB_PATH) -> bool:
    """Return True if ad exists in user_seen_ads (sent or baseline)."""
    async with aiosqlite.connect(db_path) as db:
        cursor = await db.execute(
            """
            SELECT 1
            FROM user_seen_ads
            WHERE telegram_id = ? AND ad_id = ?
            LIMIT 1
            """,
            (telegram_id, ad_id),
        )
        return await cursor.fetchone() is not None


async def was_ad_sent(
    telegram_id: int,
    ad_id: str,
    subscription_id: int | None = None,
    db_path: Path | str = DB_PATH,
) -> bool:
    """Return True if ad was already sent to user (optionally for a specific subscription)."""
    async with aiosqlite.connect(db_path) as db:
        query = """
            SELECT 1
            FROM user_seen_ads
            WHERE telegram_id = ? AND ad_id = ? AND first_sent_at IS NOT NULL
        """
        params = [telegram_id, ad_id]
        if subscription_id is not None:
            query += " AND source_subscription_id = ?"
            params.append(subscription_id)
        else:
            # Если subscription_id не указан, проверяем любую запись (включая NULL)
            pass
        query += " LIMIT 1"
        cursor = await db.execute(query, params)
        return await cursor.fetchone() is not None


async def ensure_seen_ad(
    telegram_id: int,
    ad_id: str,
    source_subscription_id: int | None = None,
    db_path: Path | str = DB_PATH,
) -> None:
    """Insert baseline seen ad row if missing (without sent timestamp)."""
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT OR IGNORE INTO user_seen_ads
                (telegram_id, ad_id, first_seen_at, first_sent_at, source_subscription_id)
            VALUES (?, ?, ?, NULL, ?)
            """,
            (telegram_id, ad_id, now, source_subscription_id),
        )
        await db.commit()


async def mark_ad_sent(
    telegram_id: int,
    ad_id: str,
    source_subscription_id: int | None = None,
    db_path: Path | str = DB_PATH,
) -> None:
    """Mark ad as sent for user, preserving original first_sent_at."""
    now = _utc_now()
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            """
            INSERT INTO user_seen_ads
                (telegram_id, ad_id, first_seen_at, first_sent_at, source_subscription_id)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(telegram_id, ad_id) DO UPDATE SET
                first_sent_at = COALESCE(user_seen_ads.first_sent_at, excluded.first_sent_at),
                source_subscription_id = COALESCE(user_seen_ads.source_subscription_id, excluded.source_subscription_id)
            """,
            (telegram_id, ad_id, now, now, source_subscription_id),
        )
        await db.commit()


async def _add_status_column(db: aiosqlite.Connection) -> None:
    """Add status column to users table if not exists."""
    cursor = await db.execute("PRAGMA table_info(users)")
    rows = await cursor.fetchall()
    columns = {row[1] for row in rows}
    if "status" in columns:
        return
    # SQLite doesn't support ADD COLUMN IF NOT EXISTS, but we can ALTER TABLE
    await db.execute(
        """
        ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'unregistered'
            CHECK (status IN ('unregistered', 'configured_active', 'configured_paused', 'in_setup'))
        """
    )
    # Backfill status for existing users
    await db.execute("""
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
        END
    """)


async def _create_archived_settings_table(db: aiosqlite.Connection) -> None:
    """Create archived_settings table if not exists."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS archived_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            settings JSON NOT NULL,
            archived_at TIMESTAMP NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_archived_settings_user_id ON archived_settings(user_id)"
    )


async def _create_consent_log_table(db: aiosqlite.Connection) -> None:
    """Create consent_log table if not exists."""
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS consent_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            metadata JSON,
            ts TIMESTAMP NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_consent_log_user_id ON consent_log(user_id)"
    )


async def _migrate_subscriptions_gtsy_to_location_id(db: aiosqlite.Connection) -> None:
    """Migrate legacy subscriptions.gtsy column to subscriptions.location_id."""
    cursor = await db.execute("PRAGMA table_info(subscriptions)")
    rows = await cursor.fetchall()
    columns = {row[1] for row in rows}

    if "location_id" in columns or "gtsy" not in columns:
        return

    await db.execute("PRAGMA foreign_keys = OFF")
    await db.execute("ALTER TABLE subscriptions RENAME TO subscriptions_old")
    await db.execute(
        """
        CREATE TABLE subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            location_id TEXT NOT NULL,
            rooms TEXT,
            price_min INTEGER,
            price_max INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY (telegram_id) REFERENCES users(telegram_id)
        )
        """
    )
    await db.execute(
        """
        INSERT INTO subscriptions (id, telegram_id, location_id, rooms, price_min, price_max, created_at)
        SELECT id, telegram_id, gtsy, rooms, price_min, price_max, created_at
        FROM subscriptions_old
        """
    )
    await db.execute("DROP TABLE subscriptions_old")
    await db.execute("PRAGMA foreign_keys = ON")


async def _backfill_user_settings(db: aiosqlite.Connection) -> None:
    now = _utc_now()
    await db.execute(
        """
        INSERT OR IGNORE INTO user_settings (telegram_id, delivery_mode, default_location_id, created_at, updated_at)
        SELECT telegram_id, ?, NULL, ?, ?
        FROM users
        """,
        (DEFAULT_DELIVERY_MODE, now, now),
    )


async def _backfill_subscription_state(db: aiosqlite.Connection) -> None:
    now = _utc_now()
    await db.execute(
        """
        INSERT OR IGNORE INTO subscription_state (subscription_id, anchor_ad_id, last_scan_at, created_at, updated_at)
        SELECT id, NULL, NULL, ?, ?
        FROM subscriptions
        """,
        (now, now),
    )


async def save_draft(user_id: int, draft: dict, db_path: Path | str = DB_PATH) -> None:
    """Save or update draft subscription for a user."""
    import json
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        await db.execute(
            """
            INSERT INTO draft_subscriptions (user_id, draft_json, updated_at)
            VALUES (?, ?, datetime('now'))
            ON CONFLICT(user_id) DO UPDATE SET
                draft_json = excluded.draft_json,
                updated_at = excluded.updated_at
            """,
            (user_id, json.dumps(draft, ensure_ascii=False)),
        )
        await db.commit()


async def get_draft(user_id: int, db_path: Path | str = DB_PATH) -> dict | None:
    """Retrieve draft subscription for a user, if any."""
    import json
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        cursor = await db.execute(
            "SELECT draft_json FROM draft_subscriptions WHERE user_id = ?",
            (user_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            return None
        try:
            return json.loads(row[0])
        except json.JSONDecodeError:
            LOGGER.warning(
                "draft_json_decode_error",
                extra={"user_id": user_id, "raw": row[0]},
            )
            return {}


async def clear_draft(user_id: int, db_path: Path | str = DB_PATH) -> None:
    """Remove draft subscription for a user."""
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        await db.execute(
            "DELETE FROM draft_subscriptions WHERE user_id = ?",
            (user_id,),
        )
        await db.commit()


async def get_subscribers_by_location(location_id: str, db_path: Path | str = DB_PATH) -> list[int]:
    """Получить список telegram_id пользователей, подписанных на указанную локацию."""
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        cursor = await db.execute(
            """
            SELECT DISTINCT telegram_id
            FROM subscriptions
            WHERE location_id = ?
            """,
            (location_id,),
        )
        rows = await cursor.fetchall()
        return [row[0] for row in rows]


async def get_active_subscriptions_by_location(db_path: Path | str = DB_PATH) -> Dict[str, List[Dict[str, Any]]]:
    """
    Получить все активные подписки, сгруппированные по location_id.
    
    Возвращает словарь: location_id -> список подписок, где каждая подписка содержит:
        - telegram_id
        - subscription_id
        - rooms
        - price_min
        - price_max
    """
    from typing import Dict, List, Any
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT s.id as subscription_id, s.telegram_id, s.location_id, s.rooms, s.price_min, s.price_max
            FROM subscriptions s
            JOIN users u ON s.telegram_id = u.telegram_id
            WHERE u.status = 'configured_active'
            ORDER BY s.location_id
            """
        )
        rows = await cursor.fetchall()
        result: Dict[str, List[Dict[str, Any]]] = {}
        for row in rows:
            location_id = row["location_id"]
            if location_id not in result:
                result[location_id] = []
            result[location_id].append({
                "telegram_id": row["telegram_id"],
                "subscription_id": row["subscription_id"],
                "rooms": row["rooms"],
                "price_min": row["price_min"],
                "price_max": row["price_max"],
            })
        return result


async def get_subscriptions_with_filters_by_location(location_id: str, db_path: Path | str = DB_PATH) -> List[Dict[str, Any]]:
    """
    Получить все подписки для указанного location_id с фильтрами.
    
    Возвращает список подписок, где каждая подписка содержит:
        - telegram_id
        - subscription_id
        - rooms
        - price_min
        - price_max
    """
    from typing import List, Any
    path_str = str(db_path)
    async with aiosqlite.connect(path_str) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            """
            SELECT s.id as subscription_id, s.telegram_id, s.location_id, s.rooms, s.price_min, s.price_max
            FROM subscriptions s
            JOIN users u ON s.telegram_id = u.telegram_id
            WHERE u.status = 'configured_active' AND s.location_id = ?
            ORDER BY s.telegram_id
            """,
            (location_id,)
        )
        rows = await cursor.fetchall()
        return [
            {
                "telegram_id": row["telegram_id"],
                "subscription_id": row["subscription_id"],
                "rooms": row["rooms"],
                "price_min": row["price_min"],
                "price_max": row["price_max"],
            }
            for row in rows
        ]
