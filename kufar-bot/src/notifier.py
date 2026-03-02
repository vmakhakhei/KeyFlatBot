from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from aiogram import Bot

from kufar.client import KufarClient
from kufar.parser import filter_ads_by_rooms, parse_list_ads, parse_rooms_input
from storage import (
    DELIVERY_MODE_ALL,
    DELIVERY_MODE_ONLY_NEW,
    ensure_seen_ad,
    get_subscription_anchor,
    get_user_delivery_mode,
    list_subscription_user_ids,
    list_subscriptions,
    mark_ad_sent,
    set_subscription_anchor,
    touch_subscription_scan,
    was_ad_sent,
)

LOGGER = logging.getLogger("kufar")


@dataclass(frozen=True)
class NotifyConfig:
    batch_limit: int = 20
    scan_pages: int = 3
    page_size: int = 30
    backfill_limit: int = 20


def _get_int_env(name: str, default: int) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        return default
    if value <= 0:
        return default
    return value


def get_notify_config_from_env() -> NotifyConfig:
    return NotifyConfig(
        batch_limit=_get_int_env("NOTIFY_BATCH_LIMIT", 20),
        scan_pages=_get_int_env("NOTIFY_SCAN_PAGES", 3),
        page_size=_get_int_env("NOTIFY_PAGE_SIZE", 30),
        backfill_limit=_get_int_env("BACKFILL_LIMIT_PER_SUBSCRIPTION", 20),
    )


def _ad_id(ad: dict[str, Any]) -> str | None:
    value = ad.get("ad_id")
    if not value:
        return None
    return str(value)


def _first_ad_id(ads: list[dict[str, Any]]) -> str | None:
    for ad in ads:
        value = _ad_id(ad)
        if value:
            return value
    return None


def _filter_ads_by_price(
    ads: list[dict[str, Any]],
    price_min: int | None,
    price_max: int | None,
) -> list[dict[str, Any]]:
    if price_min is None and price_max is None:
        return ads

    result: list[dict[str, Any]] = []
    for ad in ads:
        value = ad.get("price_num")
        if value is None:
            continue
        try:
            price = int(value)
        except (TypeError, ValueError):
            continue
        if price_min is not None and price < price_min:
            continue
        if price_max is not None and price > price_max:
            continue
        result.append(ad)
    return result


def _dedupe_ads_by_id(ads: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ad in ads:
        ad_id = _ad_id(ad)
        if not ad_id or ad_id in seen:
            continue
        seen.add(ad_id)
        result.append(ad)
    return result


def _select_only_new_candidates(
    ads: list[dict[str, Any]],
    anchor_ad_id: str | None,
) -> list[dict[str, Any]]:
    if not anchor_ad_id:
        return ads
    for idx, ad in enumerate(ads):
        if _ad_id(ad) == anchor_ad_id:
            return ads[:idx]
    return ads


def _format_ad_message(ad: dict[str, Any]) -> str:
    title = ad.get("subject") or "Объявление на Kufar"
    price_raw = ad.get("price_raw")
    price_num = ad.get("price_num")
    link = ad.get("ad_link") or ""

    lines = [str(title)]
    if price_raw:
        lines.append(f"Цена: {price_raw}")
    elif price_num is not None:
        lines.append(f"Цена: {price_num}")
    if link:
        lines.append(str(link))
    return "\n".join(lines)


async def _fetch_filtered_ads_for_subscription(
    client: KufarClient,
    subscription: dict[str, Any],
    scan_pages: int,
    page_size: int,
) -> list[dict[str, Any]]:
    location_id = str(subscription["location_id"])
    rooms_raw = str(subscription.get("rooms") or "")
    rooms = parse_rooms_input(rooms_raw)
    price_min = subscription.get("price_min")
    price_max = subscription.get("price_max")

    ads: list[dict[str, Any]] = []
    for page in range(1, scan_pages + 1):
        raw = await client.search(location_id=location_id, page=page, size=page_size)
        page_ads = parse_list_ads(raw)
        if not page_ads:
            break
        ads.extend(page_ads)

    if rooms:
        ads = filter_ads_by_rooms(ads, rooms, fetch_detail=False)
    ads = _filter_ads_by_price(ads, price_min=price_min, price_max=price_max)
    return _dedupe_ads_by_id(ads)


async def initialize_subscription_only_new_baseline(
    telegram_id: int,
    subscription: dict[str, Any],
    page_size: int = 30,
) -> str | None:
    """Set only_new anchor from top matching ad and do not send messages."""
    client = KufarClient()
    ads = await _fetch_filtered_ads_for_subscription(client, subscription, scan_pages=1, page_size=page_size)
    anchor = _first_ad_id(ads)
    await set_subscription_anchor(int(subscription["id"]), anchor)
    if anchor:
        await ensure_seen_ad(telegram_id=telegram_id, ad_id=anchor, source_subscription_id=int(subscription["id"]))
    return anchor


async def _process_user_subscriptions(
    bot: Bot,
    telegram_id: int,
    subscriptions: list[dict[str, Any]],
    mode: str,
    config: NotifyConfig,
) -> int:
    sent_count = 0
    sent_in_this_tick: set[str] = set()
    client = KufarClient()

    for subscription in subscriptions:
        if sent_count >= config.batch_limit:
            break

        subscription_id = int(subscription["id"])
        try:
            ads = await _fetch_filtered_ads_for_subscription(
                client=client,
                subscription=subscription,
                scan_pages=config.scan_pages,
                page_size=config.page_size,
            )
        except Exception as exc:  # pragma: no cover - network/runtime safety
            LOGGER.warning(
                "subscription_scan_failed",
                extra={"event": "subscription_scan_failed", "subscription_id": subscription_id, "error": str(exc)},
            )
            continue

        top_ad_id = _first_ad_id(ads)
        anchor_ad_id = await get_subscription_anchor(subscription_id)
        if mode == DELIVERY_MODE_ONLY_NEW:
            candidates = _select_only_new_candidates(ads, anchor_ad_id)
        else:
            candidates = ads

        for ad in candidates:
            if sent_count >= config.batch_limit:
                break

            ad_id = _ad_id(ad)
            if not ad_id or ad_id in sent_in_this_tick:
                continue
            if await was_ad_sent(telegram_id=telegram_id, ad_id=ad_id):
                continue

            text = _format_ad_message(ad)
            try:
                await bot.send_message(chat_id=telegram_id, text=text)
            except Exception as exc:  # pragma: no cover - network/runtime safety
                LOGGER.warning(
                    "ad_send_failed",
                    extra={
                        "event": "ad_send_failed",
                        "telegram_id": telegram_id,
                        "subscription_id": subscription_id,
                        "ad_id": ad_id,
                        "error": str(exc),
                    },
                )
                continue

            await mark_ad_sent(
                telegram_id=telegram_id,
                ad_id=ad_id,
                source_subscription_id=subscription_id,
            )
            sent_in_this_tick.add(ad_id)
            sent_count += 1

        if top_ad_id is not None:
            await set_subscription_anchor(subscription_id, top_ad_id)
        else:
            await touch_subscription_scan(subscription_id)

    return sent_count


async def run_notification_tick(bot: Bot, config: NotifyConfig) -> None:
    """Process one scheduler tick for all subscribed users."""
    user_ids = await list_subscription_user_ids()
    for telegram_id in user_ids:
        try:
            mode = await get_user_delivery_mode(telegram_id)
            subscriptions = await list_subscriptions(telegram_id)
            if not subscriptions:
                continue
            sent_count = await _process_user_subscriptions(
                bot=bot,
                telegram_id=telegram_id,
                subscriptions=subscriptions,
                mode=mode,
                config=config,
            )
            LOGGER.info(
                "notification_tick_user_done",
                extra={
                    "event": "notification_tick_user_done",
                    "telegram_id": telegram_id,
                    "mode": mode,
                    "sent_count": sent_count,
                },
            )
        except Exception as exc:  # pragma: no cover - scheduler safety
            LOGGER.warning(
                "notification_tick_user_failed",
                extra={"event": "notification_tick_user_failed", "telegram_id": telegram_id, "error": str(exc)},
            )


async def send_catchup_for_user(bot: Bot, telegram_id: int, config: NotifyConfig) -> int:
    """Immediately send current (not yet sent) ads for all user subscriptions."""
    subscriptions = await list_subscriptions(telegram_id)
    if not subscriptions:
        return 0
    return await _process_user_subscriptions(
        bot=bot,
        telegram_id=telegram_id,
        subscriptions=subscriptions,
        mode=DELIVERY_MODE_ALL,
        config=config,
    )


async def send_catchup_for_user_subscription(
    bot: Bot,
    telegram_id: int,
    subscription: dict[str, Any],
    config: NotifyConfig,
) -> int:
    """Immediately send current (not yet sent) ads for one subscription."""
    return await _process_user_subscriptions(
        bot=bot,
        telegram_id=telegram_id,
        subscriptions=[subscription],
        mode=DELIVERY_MODE_ALL,
        config=config,
    )


async def notify_user_about_ad(
    bot: Bot,
    telegram_id: int,
    ad_detail: dict[str, Any],
    subscription_id: int | None = None,
) -> bool:
    """
    Отправить уведомление о конкретном объявлении пользователю,
    если оно ещё не было отправлено (дедупликация).

    Возвращает True, если уведомление отправлено, False если было пропущено (дубликат).
    """
    from storage import was_ad_sent, mark_ad_sent

    ad_id = _ad_id(ad_detail)
    if not ad_id:
        LOGGER.warning(
            "notify_user_about_ad_no_id",
            extra={"event": "ad_missing_id", "telegram_id": telegram_id}
        )
        return False

    if await was_ad_sent(telegram_id=telegram_id, ad_id=ad_id, subscription_id=subscription_id):
        LOGGER.info(
            "duplicate_skipped",
            extra={
                "event": "duplicate_skipped",
                "telegram_id": telegram_id,
                "ad_id": ad_id,
                "subscription_id": subscription_id,
            }
        )
        return False

    text = _format_ad_message(ad_detail)
    try:
        await bot.send_message(chat_id=telegram_id, text=text)
    except Exception as exc:
        LOGGER.warning(
            "ad_send_failed",
            extra={
                "event": "ad_send_failed",
                "telegram_id": telegram_id,
                "ad_id": ad_id,
                "error": str(exc),
            }
        )
        return False

    await mark_ad_sent(
        telegram_id=telegram_id,
        ad_id=ad_id,
        source_subscription_id=subscription_id,
    )
    LOGGER.info(
        "notification_sent",
        extra={
            "event": "notification_sent",
            "telegram_id": telegram_id,
            "ad_id": ad_id,
            "subscription_id": subscription_id,
        }
    )
    return True
