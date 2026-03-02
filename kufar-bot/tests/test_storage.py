# tests/test_storage.py
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from storage import (  # noqa: E402
    DEFAULT_DELIVERY_MODE,
    DELIVERY_MODE_ALL,
    USER_STATUS_UNREGISTERED,
    USER_STATUS_CONFIGURED_ACTIVE,
    USER_STATUS_CONFIGURED_PAUSED,
    USER_STATUS_IN_SETUP,
    add_subscription,
    add_user,
    ensure_seen_ad,
    get_subscription_anchor,
    get_user_delivery_mode,
    get_user_status,
    set_user_status,
    archive_user_settings,
    get_archived_settings,
    log_consent,
    has_seen_ad,
    init_db,
    list_subscription_user_ids,
    mark_ad_sent,
    set_subscription_anchor,
    set_user_delivery_mode,
    was_ad_sent,
    save_draft,
    get_draft,
    clear_draft,
)


def test_storage_migrations_and_modes(tmp_path):
    db_path = tmp_path / "db.sqlite"

    async def run():
        await init_db(db_path)
        await add_user(1, db_path)
        assert await get_user_delivery_mode(1, db_path) == DEFAULT_DELIVERY_MODE

        await set_user_delivery_mode(1, DELIVERY_MODE_ALL, db_path)
        assert await get_user_delivery_mode(1, db_path) == DELIVERY_MODE_ALL

        sub_id = await add_subscription(
            telegram_id=1,
            location_id="336",
            rooms="1,2",
            price_min=100,
            price_max=500,
            db_path=db_path,
        )
        assert sub_id > 0
        assert await list_subscription_user_ids(db_path) == [1]

        assert await get_subscription_anchor(sub_id, db_path) is None
        await set_subscription_anchor(sub_id, "ad-anchor-1", db_path)
        assert await get_subscription_anchor(sub_id, db_path) == "ad-anchor-1"

        assert not await has_seen_ad(1, "ad-1", db_path)
        await ensure_seen_ad(1, "ad-1", sub_id, db_path)
        assert await has_seen_ad(1, "ad-1", db_path)
        assert not await was_ad_sent(1, "ad-1", db_path)

        await mark_ad_sent(1, "ad-1", sub_id, db_path)
        assert await was_ad_sent(1, "ad-1", db_path)

    asyncio.run(run())


def test_draft_functions(tmp_path):
    db_path = tmp_path / "db.sqlite"

    async def run():
        await init_db(db_path)
        await add_user(1, db_path)

        # Test 1: Save and retrieve draft
        draft1 = {"location_id": "154", "rooms": "1", "step": "price"}
        await save_draft(1, draft1, db_path)
        retrieved = await get_draft(1, db_path)
        assert retrieved == draft1

        # Test 2: Update draft
        draft2 = {"location_id": "336", "rooms": "2", "step": "confirm", "price_min": 50000}
        await save_draft(1, draft2, db_path)
        retrieved = await get_draft(1, db_path)
        assert retrieved == draft2

        # Test 3: Clear draft
        await clear_draft(1, db_path)
        retrieved = await get_draft(1, db_path)
        assert retrieved is None

        # Test 4: Draft for non-existent user (should work - draft table independent)
        await save_draft(999, {"test": "data"}, db_path)
        retrieved = await get_draft(999, db_path)
        assert retrieved == {"test": "data"}

        # Test 5: JSON serialization/deserialization
        complex_draft = {
            "location_id": "152",
            "rooms": "3+",
            "price_min": 100000,
            "price_max": 200000,
            "step": "confirm",
            "extra": {"nested": True}
        }
        await save_draft(1, complex_draft, db_path)
        retrieved = await get_draft(1, db_path)
        assert retrieved == complex_draft

    asyncio.run(run())


def test_user_status_and_archive(tmp_path):
    db_path = tmp_path / "db.sqlite"

    async def run():
        await init_db(db_path)
        # New user should have unregistered status
        await add_user(1, db_path)
        status = await get_user_status(1, db_path)
        assert status == USER_STATUS_UNREGISTERED

        # Set status
        await set_user_status(1, USER_STATUS_CONFIGURED_ACTIVE, db_path)
        assert await get_user_status(1, db_path) == USER_STATUS_CONFIGURED_ACTIVE

        # Archive settings
        settings = {"delivery_mode": "all", "subscriptions": []}
        archive_id = await archive_user_settings(1, settings, db_path)
        assert archive_id > 0

        # Retrieve archived settings
        archived = await get_archived_settings(1, db_path=db_path)
        assert len(archived) == 1
        assert archived[0]["settings"] == settings
        assert archived[0]["id"] == archive_id

        # Log consent
        log_id = await log_consent(1, "test_action", {"foo": "bar"}, db_path)
        assert log_id > 0

        # Status transitions
        await set_user_status(1, USER_STATUS_CONFIGURED_PAUSED, db_path)
        assert await get_user_status(1, db_path) == USER_STATUS_CONFIGURED_PAUSED

        await set_user_status(1, USER_STATUS_IN_SETUP, db_path)
        assert await get_user_status(1, db_path) == USER_STATUS_IN_SETUP

    asyncio.run(run())
