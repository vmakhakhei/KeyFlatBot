# tests/test_notifier.py
import asyncio
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from notifier import (  # noqa: E402
    DELIVERY_MODE_ALL,
    DELIVERY_MODE_ONLY_NEW,
    NotifyConfig,
    _process_user_subscriptions,
    _select_only_new_candidates,
)


class FakeBot:
    def __init__(self):
        self.messages = []

    async def send_message(self, chat_id: int, text: str):
        self.messages.append((chat_id, text))


def test_only_new_candidate_selection():
    ads = [
        {"ad_id": "new-1"},
        {"ad_id": "new-2"},
        {"ad_id": "anchor"},
        {"ad_id": "old-1"},
    ]
    selected = _select_only_new_candidates(ads, "anchor")
    assert [a["ad_id"] for a in selected] == ["new-1", "new-2"]

    selected_missing_anchor = _select_only_new_candidates(ads, "missing")
    assert [a["ad_id"] for a in selected_missing_anchor] == ["new-1", "new-2", "anchor", "old-1"]


def test_process_user_subscriptions_global_dedupe_and_batch_limit():
    async def run():
        bot = FakeBot()
        subscriptions = [
            {"id": 1, "location_id": "336", "rooms": "1", "price_min": None, "price_max": None},
            {"id": 2, "location_id": "337", "rooms": "1", "price_min": None, "price_max": None},
        ]
        ads_by_sub = {
            1: [
                {"ad_id": "a1", "subject": "A1", "ad_link": "https://example.com/a1"},
                {"ad_id": "a2", "subject": "A2", "ad_link": "https://example.com/a2"},
            ],
            2: [
                {"ad_id": "a1", "subject": "A1 again", "ad_link": "https://example.com/a1"},
                {"ad_id": "a3", "subject": "A3", "ad_link": "https://example.com/a3"},
            ],
        }
        sent_ads = set()
        anchors = {}

        async def fake_fetch(client, subscription, scan_pages, page_size):
            return ads_by_sub[int(subscription["id"])]

        async def fake_was_sent(telegram_id, ad_id):
            return ad_id in sent_ads

        async def fake_mark_sent(telegram_id, ad_id, source_subscription_id):
            sent_ads.add(ad_id)

        async def fake_get_anchor(subscription_id):
            return anchors.get(subscription_id)

        async def fake_set_anchor(subscription_id, anchor_ad_id):
            anchors[subscription_id] = anchor_ad_id

        async def fake_touch(subscription_id):
            return None

        with (
            patch("notifier._fetch_filtered_ads_for_subscription", side_effect=fake_fetch),
            patch("notifier.was_ad_sent", side_effect=fake_was_sent),
            patch("notifier.mark_ad_sent", side_effect=fake_mark_sent),
            patch("notifier.get_subscription_anchor", side_effect=fake_get_anchor),
            patch("notifier.set_subscription_anchor", side_effect=fake_set_anchor),
            patch("notifier.touch_subscription_scan", side_effect=fake_touch),
        ):
            sent_count = await _process_user_subscriptions(
                bot=bot,
                telegram_id=123,
                subscriptions=subscriptions,
                mode=DELIVERY_MODE_ALL,
                config=NotifyConfig(batch_limit=2, scan_pages=3, page_size=30),
            )

        assert sent_count == 2
        assert len(bot.messages) == 2
        # Batch limit=2, but duplicates are still avoided in candidate sequence.
        assert len(sent_ads) == 2

        # Run in only_new mode with anchor -> sends only ads before anchor.
        sent_ads.clear()
        bot.messages.clear()
        anchors = {1: "a2", 2: "a3"}

        with (
            patch("notifier._fetch_filtered_ads_for_subscription", side_effect=fake_fetch),
            patch("notifier.was_ad_sent", side_effect=fake_was_sent),
            patch("notifier.mark_ad_sent", side_effect=fake_mark_sent),
            patch("notifier.get_subscription_anchor", side_effect=fake_get_anchor),
            patch("notifier.set_subscription_anchor", side_effect=fake_set_anchor),
            patch("notifier.touch_subscription_scan", side_effect=fake_touch),
        ):
            sent_count_only_new = await _process_user_subscriptions(
                bot=bot,
                telegram_id=123,
                subscriptions=subscriptions,
                mode=DELIVERY_MODE_ONLY_NEW,
                config=NotifyConfig(batch_limit=20, scan_pages=3, page_size=30),
            )

        assert sent_count_only_new == 1
        assert len(bot.messages) == 1

    asyncio.run(run())
