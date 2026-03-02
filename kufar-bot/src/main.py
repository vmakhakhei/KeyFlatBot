# src/main.py
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import suppress
from pathlib import Path
from typing import Optional, Tuple

import httpx
from aiogram import Bot, Dispatcher, Router, F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.filters.command import CommandObject
from aiogram.types import Message, Update, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove

from kufar.parser import parse_rooms_input
from kufar.seotools import SeoTools, refresh_locations_file, resolve_locations_path, should_refresh_locations, get_location_name, title_case_ru
from notifier import (
    NotifyConfig,
    get_notify_config_from_env,
    initialize_subscription_only_new_baseline,
    run_notification_tick,
    send_catchup_for_user,
    send_catchup_for_user_subscription,
)
from services.poller import start_subscription_based_poller
from services.location import get_all_cities, get_geo_for_city
from storage import (
    DELIVERY_MODE_ALL,
    DELIVERY_MODE_ONLY_NEW,
    USER_STATUS_UNREGISTERED,
    USER_STATUS_CONFIGURED_ACTIVE,
    USER_STATUS_CONFIGURED_PAUSED,
    USER_STATUS_IN_SETUP,
    add_subscription,
    add_user,
    get_user_delivery_mode,
    get_user_status,
    set_user_status,
    archive_user_settings,
    log_consent,
    init_db,
    list_subscriptions,
    remove_subscription,
    set_user_delivery_mode,
    set_user_settings,
    save_draft,
    get_draft,
    clear_draft,
)

from keyboards import (
    get_inline_main_menu,
    get_inline_mode_selection,
    get_inline_location_selection,
    get_inline_rooms_selection,
    get_inline_price_selection,
    get_inline_subscription_confirmation,
    get_inline_subscription_list,
    get_inline_subscription_details,
    get_inline_delete_confirmation,
    get_inline_stop_confirmation,
    get_inline_reset_confirmation,
    get_inline_after_subscription_created,
    get_inline_city_selection,
)

# Основные областные центры Беларуси для быстрого выбора
POPULAR_CITIES = {
    "минск": "240",
    "брест": "332",
    "витебск": "433",
    "гомель": "533",
    "гродно": "633",
    "могилёв": "743",
    "минская область": "2",
    "брестская область": "3",
    "витебская область": "4",
    "гомельская область": "5",
    "гродненская область": "6",
    "могилёвская область": "7",
}

LOGGER = logging.getLogger("kufar")


def _load_env(path: str = ".env") -> None:
    """Load environment variables from a .env file if it exists."""
    env_path = Path(path)
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def _configure_logging() -> None:
    import os
    import logging
    level_name = os.getenv("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(level=level, format="%(levelname)s:%(name)s:%(message)s")

def _is_polling_enabled() -> bool:
    raw = os.getenv("USE_POLLING", "1").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _parse_add_input(text: str) -> Tuple[str, str, str]:
    """Parse input in format: City; rooms; price_min-price_max."""
    parts = [p.strip() for p in text.split(";")]
    if len(parts) != 3:
        raise ValueError("Неверный формат. Пример: Baranovichi; 1,2; 30000-50000")
    return parts[0], parts[1], parts[2]


def _parse_price_range(value: str) -> Tuple[Optional[int], Optional[int]]:
    """Parse price range like 30000-50000 into two ints."""
    if not value:
        return None, None
    if "-" not in value:
        raise ValueError("Неверный формат цены. Пример: 30000-50000")
    left, right = value.split("-", 1)
    left = left.strip()
    right = right.strip()
    if not left.isdigit() or not right.isdigit():
        raise ValueError("Цена должна быть числом. Пример: 30000-50000")
    return int(left), int(right)


def _get_scheduler_interval_seconds() -> int:
    """Get scheduler interval in seconds (default 600)."""
    raw = os.getenv("SCHEDULER_INTERVAL_SECONDS", "600")
    try:
        return int(raw)
    except ValueError:
        return 600


def _is_locations_auto_refresh_enabled() -> bool:
    raw = os.getenv("LOCATIONS_AUTO_REFRESH", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _get_locations_max_age_days() -> int:
    raw = os.getenv("LOCATIONS_REFRESH_DAYS", "30")
    try:
        value = int(raw)
    except ValueError:
        return 30
    return value if value > 0 else 30


def _get_locations_refresh_timeout_seconds() -> float:
    raw = os.getenv("LOCATIONS_REFRESH_TIMEOUT_SECONDS", "20")
    try:
        value = float(raw)
    except ValueError:
        return 20.0
    return value if value > 0 else 20.0


def _normalize_route_path(path: str, fallback: str) -> str:
    value = (path or "").strip()
    if not value:
        value = fallback
    if not value.startswith("/"):
        value = f"/{value}"
    return value


def _get_webhook_route_path() -> str:
    return _normalize_route_path(os.getenv("TELEGRAM_WEBHOOK_ROUTE", "/telegram/webhook"), "/telegram/webhook")


def _get_webhook_public_path(route_path: str) -> str:
    raw = os.getenv("TELEGRAM_WEBHOOK_PUBLIC_PATH", "").strip()
    if raw:
        return _normalize_route_path(raw, f"/api{route_path}")
    if os.getenv("VERCEL"):
        return _normalize_route_path(f"/api{route_path}", f"/api{route_path}")
    return route_path


def _get_webhook_base_url() -> str | None:
    value = os.getenv("WEBHOOK_BASE_URL", "").strip()
    return value.rstrip("/") if value else None


def _get_webhook_secret_token() -> str | None:
    token = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
    return token or None


async def _refresh_locations_if_needed(
    max_age_days: int,
    timeout_seconds: float,
    force: bool = False,
) -> None:
    path = resolve_locations_path(None, must_exist=False)
    if not force and not should_refresh_locations(path, max_age_days=max_age_days):
        return
    try:
        count = await refresh_locations_file(path, timeout=timeout_seconds)
        LOGGER.info(
            "locations_refreshed",
            extra={"event": "locations_refreshed", "path": str(path), "count": count},
        )
    except (httpx.RequestError, httpx.HTTPStatusError) as exc:
        LOGGER.warning(
            "locations_refresh_failed",
            extra={"event": "locations_refresh_failed", "path": str(path), "error": str(exc)},
        )


async def _resolve_city_to_id(city: str) -> str:
    """Resolve city to numeric location ID using locations.json."""
    resolver = SeoTools()
    location_id = resolver.resolve_id(city)
    if location_id:
        return location_id
    raise ValueError("Город не найден в locations.json. Попробуйте другое название.")


def _build_router(bot: Bot, notify_config: NotifyConfig, notifications_enabled: bool) -> Router:
    router = Router()

    @router.message(Command("start"))
    async def handle_start(message: Message) -> None:
        user_id = message.from_user.id
        LOGGER.info("start_command_received", extra={"user_id": user_id})
        LOGGER.info("handle_start_debug", extra={"user_id": user_id, "text": message.text})
        
        # Проверить статус пользователя
        status = await get_user_status(user_id)
        LOGGER.info("user_status_checked", extra={"user_id": user_id, "status": status})
        
        if status == USER_STATUS_UNREGISTERED:
            await add_user(user_id)
            # Кнопка "Начать настройку" для новых пользователей
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Начать настройку", callback_data="notif_setup"),
                    ]
                ]
            )
            LOGGER.info("start_keyboard_created", extra={"user_id": user_id, "status": status, "rows": len(keyboard.inline_keyboard)})
            await message.answer(
                "Привет! Я бот для мониторинга недвижимости на Kufar.\n"
                "Нажмите кнопку ниже, чтобы начать настройку:",
                reply_markup=keyboard
            )
        elif status == USER_STATUS_CONFIGURED_ACTIVE:
            # Меню для активных пользователей (каждая кнопка на отдельной строке)
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Остановить", callback_data="notif_stop"),
                    ],
                    [
                        InlineKeyboardButton(text="Изменить", callback_data="notif_change"),
                    ],
                    [
                        InlineKeyboardButton(text="Режим", callback_data="open_mode"),
                    ],
                    [
                        InlineKeyboardButton(text="Мои подписки", callback_data="show_subs"),
                    ],
                ]
            )
            LOGGER.info("start_keyboard_created", extra={"user_id": user_id, "status": status, "rows": len(keyboard.inline_keyboard)})
            await message.answer(
                "Управление уведомлениями (активный режим):",
                reply_markup=keyboard
            )
        elif status == USER_STATUS_CONFIGURED_PAUSED:
            # Меню для пользователей на паузе (каждая кнопка на отдельной строке)
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Возобновить", callback_data="notif_resume"),
                    ],
                    [
                        InlineKeyboardButton(text="Изменить", callback_data="notif_change"),
                    ],
                    [
                        InlineKeyboardButton(text="Мои подписки", callback_data="show_subs"),
                    ],
                ]
            )
            LOGGER.info("start_keyboard_created", extra={"user_id": user_id, "status": status, "rows": len(keyboard.inline_keyboard)})
            await message.answer(
                "Управление уведомлениями (режим паузы):",
                reply_markup=keyboard
            )
        elif status == USER_STATUS_IN_SETUP:
            # Пользователь в процессе настройки (каждая кнопка на отдельной строке)
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Добавить подписку", callback_data="add_sub"),
                    ],
                    [
                        InlineKeyboardButton(text="Мои подписки", callback_data="show_subs"),
                    ],
                ]
            )
            LOGGER.info("start_keyboard_created", extra={"user_id": user_id, "status": status, "rows": len(keyboard.inline_keyboard)})
            await message.answer(
                "Вы находитесь в режиме настройки. Используйте команды:\n"
                "/add - добавить подписку\n"
                "/list - список подписок\n"
                "/remove - удалить подписку\n"
                "Или используйте кнопки ниже:",
                reply_markup=keyboard
            )
        else:
            # Fallback для неизвестных статусов (каждая кнопка на отдельной строке)
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Возобновить", callback_data="notif_resume"),
                    ],
                    [
                        InlineKeyboardButton(text="Стоп", callback_data="notif_stop"),
                    ],
                    [
                        InlineKeyboardButton(text="Изменить", callback_data="notif_change"),
                    ],
                    [
                        InlineKeyboardButton(text="Сбросить и начать", callback_data="notif_reset"),
                    ],
                ]
            )
            LOGGER.info("start_keyboard_created", extra={"user_id": user_id, "status": status, "rows": len(keyboard.inline_keyboard)})
            await message.answer(
                "Управление уведомлениями:",
                reply_markup=keyboard
            )

    @router.message(Command("add"))
    async def handle_add(message: Message, command: CommandObject) -> None:
        await add_user(message.from_user.id)
        if not command.args:
            await message.answer("Формат: Город; комнаты; цена_от-цена_до")
            return
        try:
            city, rooms_raw, price_raw = _parse_add_input(command.args)
            rooms_set = parse_rooms_input(rooms_raw)
            if not rooms_set:
                raise ValueError("Комнаты не распознаны. Пример: 1,2")
            price_min, price_max = _parse_price_range(price_raw)
            location_id = await _resolve_city_to_id(city)
        except ValueError as exc:
            await message.answer(str(exc))
            return

        sub_id = await add_subscription(
            telegram_id=message.from_user.id,
            location_id=location_id,
            rooms=rooms_raw,
            price_min=price_min,
            price_max=price_max,
        )
        mode = await get_user_delivery_mode(message.from_user.id)
        subs = await list_subscriptions(message.from_user.id)
        created = next((s for s in subs if int(s["id"]) == sub_id), None)
        
        # Получаем название города для отображения
        city_name = get_location_name(location_id)

        if mode == DELIVERY_MODE_ONLY_NEW and created:
            await initialize_subscription_only_new_baseline(
                telegram_id=message.from_user.id,
                subscription=created,
                page_size=notify_config.page_size,
            )
            await message.answer(
                f"Подписка добавлена. ID: {sub_id}\n"
                f"Город: {city_name}\n"
                "Режим only_new: текущие объявления зафиксированы, буду присылать только новые."
            )
            return

        if mode == DELIVERY_MODE_ALL and created:
            if notifications_enabled:
                sent_count = await send_catchup_for_user_subscription(
                    bot=bot,
                    telegram_id=message.from_user.id,
                    subscription=created,
                    config=notify_config,
                )
                await message.answer(
                    f"Подписка добавлена. ID: {sub_id}\n"
                    f"Город: {city_name}\n"
                    f"Режим all: отправлено объявлений сейчас: {sent_count}."
                )
            else:
                await message.answer(
                    f"Подписка добавлена. ID: {sub_id}\n"
                    f"Город: {city_name}\n"
                    "Режим all установлен, но отправка уведомлений сейчас отключена (USE_POLLING=0)."
                )
            return

        await message.answer(f"Подписка добавлена. ID: {sub_id}\nГород: {city_name}")

    @router.message(Command("list"))
    async def handle_list(message: Message) -> None:
        LOGGER.info(
            "User requested subscription list",
            extra={"telegram_id": message.from_user.id},
        )
        await add_user(message.from_user.id)
        all_subs = await list_subscriptions(message.from_user.id)
        if not all_subs:
            # Экран "Нет активных подписок" с кнопкой для добавления
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Добавить подписку", callback_data="add_sub")]
            ])
            await message.answer(
                "У вас пока нет активных подписок.\n"
                "Нажмите кнопку ниже, чтобы создать первую подписку.",
                reply_markup=keyboard
            )
            return

        # Пагинация: показываем первые 5 подписок
        PAGE_SIZE = 5
        offset = 0
        subs = all_subs[offset:offset + PAGE_SIZE]
        has_more = len(all_subs) > offset + PAGE_SIZE

        # Формируем текст списка
        lines = ["Ваши подписки (нажмите кнопку для действий):"]
        for s in subs:
            loc_name = get_location_name(s['location_id'])
            line = (
                f"#{s['id']}: город: {loc_name} | комнаты: {s['rooms']} | "
                f"цена: {s['price_min']}-{s['price_max']}"
            )
            lines.append(line)
        text = "\n".join(lines)

        # Создаём inline-кнопки для каждой подписки (каждая кнопка на отдельной строке)
        keyboard = InlineKeyboardMarkup(inline_keyboard=[])
        for s in subs:
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Подробнее",
                    callback_data=f"sub_view:{s['id']}",
                ),
            ])
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Редактировать",
                    callback_data=f"sub_edit:{s['id']}",
                ),
            ])
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Пауза",
                    callback_data=f"sub_pause:{s['id']}",
                ),
            ])
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Удалить",
                    callback_data=f"sub_delete:{s['id']}",
                ),
            ])

        # Если есть ещё подписки, добавляем кнопку "Ещё"
        if has_more:
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Ещё →",
                    callback_data=f"list_more:{offset + PAGE_SIZE}",
                ),
            ])

        await message.answer(text, reply_markup=keyboard)

    @router.message(Command("remove"))
    async def handle_remove(message: Message, command: CommandObject) -> None:
        await add_user(message.from_user.id)
        if not command.args or not command.args.strip().isdigit():
            await message.answer("Формат: /remove <id>")
            return
        sub_id = int(command.args.strip())
        removed = await remove_subscription(message.from_user.id, sub_id)
        if removed:
            await message.answer("Подписка удалена.")
        else:
            await message.answer("Подписка не найдена.")

    @router.message(Command("mode"))
    async def handle_mode(message: Message, command: CommandObject) -> None:
        await add_user(message.from_user.id)
        current = await get_user_delivery_mode(message.from_user.id)
        args = (command.args or "").strip()

        if not args:
            await message.answer(
                "Текущий режим: "
                f"{current}\n"
                "Команды:\n"
                "/mode all\n"
                "/mode all confirm\n"
                "/mode only_new\n"
                "/mode only_new confirm"
            )
            return

        parts = args.split()
        if len(parts) > 2:
            await message.answer("Неверный формат. Используйте: /mode <all|only_new> [confirm]")
            return

        target = parts[0].strip().lower()
        if target not in {DELIVERY_MODE_ALL, DELIVERY_MODE_ONLY_NEW}:
            await message.answer("Неизвестный режим. Доступно: all | only_new")
            return

        wants_confirm = len(parts) == 2
        if wants_confirm and parts[1].strip().lower() != "confirm":
            await message.answer("Для подтверждения используйте слово confirm: /mode all confirm")
            return

        if target == current:
            await message.answer(f"Режим уже установлен: {current}")
            return

        if not wants_confirm:
            await message.answer(
                f"Вы хотите переключить режим на {target}.\n"
                f"Подтвердите: /mode {target} confirm"
            )
            return

        await set_user_delivery_mode(message.from_user.id, target)

        if target == DELIVERY_MODE_ALL:
            if notifications_enabled:
                sent_count = await send_catchup_for_user(
                    bot=bot,
                    telegram_id=message.from_user.id,
                    config=notify_config,
                )
                await message.answer(
                    f"Режим переключен на all.\n"
                    f"Отправлено объявлений сейчас: {sent_count}."
                )
            else:
                await message.answer(
                    "Режим переключен на all.\n"
                    "Отправка уведомлений отключена (USE_POLLING=0)."
                )
            return

        subs = await list_subscriptions(message.from_user.id)
        for sub in subs:
            await initialize_subscription_only_new_baseline(
                telegram_id=message.from_user.id,
                subscription=sub,
                page_size=notify_config.page_size,
            )
        await message.answer(
            "Режим переключен на only_new.\n"
            "Зафиксирована новая точка отсчета, буду присылать только новые объявления."
        )

    @router.message(Command("sync_my_subscription"))
    async def handle_sync(message: Message, command: CommandObject) -> None:
        """Ручная синхронизация подписки."""
        await add_user(message.from_user.id)
        subscription_id = None
        if command.args and command.args.strip().isdigit():
            subscription_id = int(command.args.strip())
        if subscription_id:
            # найти подписку
            subs = await list_subscriptions(message.from_user.id)
            sub = next((s for s in subs if s["id"] == subscription_id), None)
            if not sub:
                await message.answer(f"Подписка с ID {subscription_id} не найдена.")
                return
            sent = await send_catchup_for_user_subscription(
                bot=bot,
                telegram_id=message.from_user.id,
                subscription=sub,
                config=notify_config,
            )
        else:
            sent = await send_catchup_for_user(
                bot=bot,
                telegram_id=message.from_user.id,
                config=notify_config,
            )
        if sent > 0:
            await message.answer(f"Синхронизация завершена. Отправлено {sent} объявлений.")
        else:
            await message.answer("Новых объявлений не найдено.")

    @router.message(Command("search"))
    async def handle_search_command(message: Message) -> None:
        await add_user(message.from_user.id)
        await message.answer(
            "Для поиска объявлений добавьте подписку с нужными параметрами.\n"
            "Используйте команду /add или кнопку 'Поиск' в меню."
        )

    @router.message(Command("subscriptions"))
    async def handle_subscriptions_command(message: Message) -> None:
        await handle_list(message)

    @router.callback_query(lambda c: c.data.startswith("notif_"))
    async def handle_notification_callback(callback_query: CallbackQuery) -> None:
        user_id = callback_query.from_user.id
        action = callback_query.data
        LOGGER.info("notification_callback_received", extra={"user_id": user_id, "action": action})
        await callback_query.answer()  # acknowledge the click

        if action == "notif_resume":
            await set_user_status(user_id, USER_STATUS_CONFIGURED_ACTIVE)
            await set_user_delivery_mode(user_id, DELIVERY_MODE_ALL)  # or keep previous mode
            await log_consent(user_id, "resume", {"previous_status": await get_user_status(user_id)})
            await callback_query.message.edit_text(
                "Уведомления возобновлены. Вы будете получать новые объявления."
            )
        elif action == "notif_stop":
            # Show confirmation keyboard (каждая кнопка на отдельной строке)
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Подтвердить", callback_data="confirm_stop"),
                    ],
                    [
                        InlineKeyboardButton(text="Отмена", callback_data="cancel_stop"),
                    ],
                ]
            )
            await callback_query.message.edit_text(
                "Вы уверены, что хотите временно отключить уведомления?",
                reply_markup=keyboard,
            )
            # Store state for confirmation (could use Redis, but for simplicity we'll handle in next callback)
        elif action == "notif_setup":
            await set_user_status(user_id, USER_STATUS_IN_SETUP)
            await log_consent(user_id, "setup", {})
            await callback_query.message.edit_text(
                "Режим настройки активирован. Используйте команды:\n"
                "/add - добавить подписку\n"
                "/list - список подписок\n"
                "/remove - удалить подписку\n"
                "Или используйте кнопки в меню."
            )
        elif action == "notif_change":
            await set_user_status(user_id, USER_STATUS_IN_SETUP)
            await log_consent(user_id, "change", {})
            await callback_query.message.edit_text(
                "Режим изменения настроек. Используйте команды /add, /list, /remove для управления подписками."
            )
        elif action == "notif_reset":
            # Show confirmation keyboard for reset (каждая кнопка на отдельной строке)
            keyboard = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="Подтвердить сброс", callback_data="confirm_reset"),
                    ],
                    [
                        InlineKeyboardButton(text="Отмена", callback_data="cancel_reset"),
                    ],
                ]
            )
            await callback_query.message.edit_text(
                "Вы уверены, что хотите сбросить все настройки и начать заново?\n"
                "Текущие настройки будут сохранены в архиве.",
                reply_markup=keyboard,
            )
        else:
            await callback_query.message.edit_text("Неизвестное действие.")

    @router.callback_query(lambda c: c.data in ("conf_stop", "conf_cancel_stop"))
    async def handle_stop_confirmation(callback_query: CallbackQuery) -> None:
        user_id = callback_query.from_user.id
        action = callback_query.data
        await callback_query.answer()
        if action == "conf_stop":
            await set_user_status(user_id, USER_STATUS_CONFIGURED_PAUSED)
            await set_user_delivery_mode(user_id, DELIVERY_MODE_ONLY_NEW)  # or keep mode but paused
            await log_consent(user_id, "stop_confirmed", {})
            await callback_query.message.edit_text(
                "Уведомления остановлены. Вы не будетете получать новые объявления до возобновления."
            )
        else:
            await callback_query.message.edit_text(
                "Действие отменено. Уведомления остаются активными."
            )

    @router.callback_query(lambda c: c.data in ("conf_reset", "conf_cancel_reset"))
    async def handle_reset_confirmation(callback_query: CallbackQuery) -> None:
        user_id = callback_query.from_user.id
        action = callback_query.data
        await callback_query.answer()
        
        if action == "conf_reset":
            # Archive current settings
            settings = {
                "delivery_mode": await get_user_delivery_mode(user_id),
                "subscriptions": await list_subscriptions(user_id),
            }
            await archive_user_settings(user_id, settings)
            await set_user_status(user_id, USER_STATUS_IN_SETUP)
            await log_consent(user_id, "reset_confirmed", {"archived_settings": settings})
            await callback_query.message.edit_text(
                "Настройки сброшены и сохранены в архиве. Теперь вы можете начать настройку заново."
            )
        else:
            # Cancel - вернуть пользователя в главное меню
            status = await get_user_status(user_id)
            if status == USER_STATUS_CONFIGURED_ACTIVE:
                keyboard = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(text="Остановить", callback_data="notif_stop"),
                        ],
                        [
                            InlineKeyboardButton(text="Изменить", callback_data="notif_change"),
                        ],
                        [
                            InlineKeyboardButton(text="Режим", callback_data="open_mode"),
                        ],
                        [
                            InlineKeyboardButton(text="Мои подписки", callback_data="show_subs"),
                        ],
                    ]
                )
                await callback_query.message.edit_text(
                    "Сброс отменен. Управление уведомлениями (активный режим):",
                    reply_markup=keyboard
                )
            elif status == USER_STATUS_CONFIGURED_PAUSED:
                keyboard = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(text="Возобновить", callback_data="notif_resume"),
                        ],
                        [
                            InlineKeyboardButton(text="Изменить", callback_data="notif_change"),
                        ],
                        [
                            InlineKeyboardButton(text="Мои подписки", callback_data="show_subs"),
                        ],
                    ]
                )
                await callback_query.message.edit_text(
                    "Сброс отменен. Управление уведомлениями (режим паузы):",
                    reply_markup=keyboard
                )
            else:
                await callback_query.message.edit_text(
                    "Сброс отменен. Используйте команды /add, /list, /remove для управления подписками."
                )

    @router.callback_query(lambda c: c.data == "settings")
    async def handle_settings_back(callback_query: CallbackQuery) -> None:
        """Обработчик возврата в меню настроек."""
        user_id = callback_query.from_user.id
        await callback_query.answer()
        status = await get_user_status(user_id)
        keyboard = get_inline_main_menu(status)
        await callback_query.message.edit_text(
            "Возврат в меню:",
            reply_markup=keyboard
        )

    @router.callback_query(lambda c: c.data == "settings_city")
    async def handle_settings_city(callback_query: CallbackQuery) -> None:
        """Обработчик открытия выбора города."""
        user_id = callback_query.from_user.id
        await callback_query.answer()
        cities = get_all_cities()
        if not cities:
            LOGGER.error(f"Файл локаций недоступен, пользователь {user_id}")
            await callback_query.message.edit_text(
                "Файл с локациями временно недоступен. Попробуйте позже."
            )
            return
        keyboard = get_inline_city_selection(page=0)
        await callback_query.message.edit_text(
            "Выберите город:",
            reply_markup=keyboard
        )

    @router.callback_query(lambda c: c.data.startswith("city_"))
    async def handle_city_callback(callback_query: CallbackQuery) -> None:
        """Обработчик выбора города и пагинации."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        await callback_query.answer()
        
        if data.startswith("city_select:"):
            # Выбор города
            _, city_name = data.split(":", 1)
            location_param = get_geo_for_city(city_name)
            if not location_param:
                LOGGER.warning(f"Город '{city_name}' не найден для пользователя {user_id}")
                await callback_query.message.edit_text(
                    "Город не найден. Пожалуйста, выберите другой город."
                )
                return
            # Из location_param вида "rgn=1000" извлекаем location_id
            location_id = location_param.split("=")[1] if "=" in location_param else ""
            await set_user_settings(user_id, default_location_id=location_id)
            LOGGER.info(f"Пользователь {user_id} выбрал город {city_name} (location_id={location_id})")
            await callback_query.message.edit_text(
                f"Город изменён на {city_name}. Новый поиск будет учитывать это местоположение."
            )
            # Возврат в главное меню
            status = await get_user_status(user_id)
            keyboard = get_inline_main_menu(status)
            await callback_query.message.edit_reply_markup(reply_markup=keyboard)
        
        elif data.startswith("city_page:"):
            # Пагинация
            _, page_str = data.split(":", 1)
            try:
                page = int(page_str)
            except ValueError:
                page = 0
            keyboard = get_inline_city_selection(page=page)
            await callback_query.message.edit_reply_markup(reply_markup=keyboard)
        
        else:
            LOGGER.warning(f"Неизвестный city callback: {data}")
            await callback_query.answer("Неизвестное действие", show_alert=True)

    @router.callback_query(lambda c: c.data.startswith("conf_delete:"))
    async def handle_sub_delete_confirm(callback_query: CallbackQuery) -> None:
        """Обработчик подтверждения удаления подписки."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        await callback_query.answer()

        try:
            _, payload = data.split(":", 1)
            subscription_id = int(payload)
        except (ValueError, IndexError):
            await callback_query.message.edit_text("Некорректный формат.")
            return

        removed = await remove_subscription(user_id, subscription_id)
        if removed:
            await callback_query.message.edit_text(f"Подписка #{subscription_id} удалена.")
            LOGGER.info(
                "Subscription deleted",
                extra={"telegram_id": user_id, "subscription_id": subscription_id},
            )
        else:
            await callback_query.message.edit_text("Подписка не найдена или уже удалена.")

    @router.callback_query(lambda c: c.data == "sub_list")
    async def handle_show_subs(callback_query: CallbackQuery) -> None:
        """Обработчик кнопки 'Мои подписки' - показывает единственную подписку."""
        user_id = callback_query.from_user.id
        await callback_query.answer()
        
        LOGGER.info(
            "Show subscription requested",
            extra={"telegram_id": user_id},
        )
        
        all_subs = await list_subscriptions(user_id)
        if not all_subs:
            # Экран "Нет активных подписок" с кнопкой для добавления
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Добавить подписку", callback_data="add_sub")]
            ])
            await callback_query.message.edit_text(
                "У вас пока нет активных подписок.\n"
                "Нажмите кнопку ниже, чтобы создать первую подписку.",
                reply_markup=keyboard
            )
            return
        
        # Берем первую (и единственную) подписку
        sub = all_subs[0]
        from keyboards import get_inline_subscription_details
        keyboard = get_inline_subscription_details(sub["id"], sub)
        # Формируем текст подписки
        location_name = get_location_name(sub["location_id"])
        text = (
            f"📌 Ваша подписка:\n"
            f"📍 Город: {location_name}\n"
            f"🏠 Комнаты: {sub.get('rooms', 'любые')}\n"
            f"💰 Цена: {sub.get('price_min', '0')} – {sub.get('price_max', '∞')}\n"
            f"🔔 Режим: {sub.get('delivery_mode', 'only_new')}\n"
            f"⏱️ Создана: {sub.get('created_at', '')}"
        )
        await callback_query.message.edit_text(text, reply_markup=keyboard)

    @router.callback_query(lambda c: c.data.startswith("sub_") or c.data.startswith("list_more:"))
    async def handle_subscription_callback(callback_query: CallbackQuery) -> None:
        """Универсальный обработчик для действий с подписками и пагинации списка."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        LOGGER.info("add_loc_callback_received", extra={"user_id": user_id, "data": data})
        await callback_query.answer()

        LOGGER.info(
            "Subscription callback received",
            extra={"telegram_id": user_id, "callback_data": data},
        )

        # Обработка пагинации списка
        if data.startswith("list_more:"):
            # Пагинация больше не поддерживается, показываем единственную подписку
            all_subs = await list_subscriptions(user_id)
            if not all_subs:
                await callback_query.message.edit_text("У вас нет подписок.")
                return
            sub = all_subs[0]
            from keyboards import get_inline_subscription_details
            from aiogram.exceptions import TelegramBadRequest
            keyboard = get_inline_subscription_details(sub["id"], sub)
            location_name = get_location_name(sub["location_id"])
            text = (
                f"📌 Ваша подписка:\n"
                f"📍 Город: {location_name}\n"
                f"🏠 Комнаты: {sub.get('rooms', 'любые')}\n"
                f"💰 Цена: {sub.get('price_min', '0')} – {sub.get('price_max', '∞')}\n"
                f"🔔 Режим: {sub.get('delivery_mode', 'only_new')}"
            )
            try:
                await callback_query.message.edit_text(text, reply_markup=keyboard)
            except TelegramBadRequest as exc:
                if "message is not modified" in str(exc):
                    LOGGER.debug("edit_text skipped (message not modified)", extra={"user_id": user_id})
                else:
                    raise
            return

        # Обработка действий с подписками
        try:
            action, payload = data.split(":", 1)
            subscription_id = int(payload)
        except (ValueError, IndexError):
            await callback_query.message.edit_text("Некорректный формат callback.")
            return

        # Получаем подписку для проверки принадлежности пользователю
        all_subs = await list_subscriptions(user_id)
        target_sub = None
        for sub in all_subs:
            if sub["id"] == subscription_id:
                target_sub = sub
                break

        if target_sub is None:
            await callback_query.message.edit_text("Подписка не найдена или у вас нет доступа.")
            return

        # Диспетчеризация действий
        if action == "sub_view":
            await _handle_sub_view(user_id, subscription_id, target_sub, callback_query.message)
        elif action == "sub_edit":
            await _handle_sub_edit(user_id, subscription_id, target_sub, callback_query.message)
        elif action == "sub_pause":
            await _handle_sub_pause(user_id, subscription_id, target_sub, callback_query.message)
        elif action == "sub_delete":
            await _handle_sub_delete(user_id, subscription_id, target_sub, callback_query.message)
        else:
            await callback_query.message.edit_text("Неизвестное действие.")

    async def _send_subscription_list_page(user_id: int, offset: int, message: Message) -> None:
        """Отправляет страницу списка подписок с заданным offset."""
        all_subs = await list_subscriptions(user_id)
        PAGE_SIZE = 5
        subs = all_subs[offset:offset + PAGE_SIZE]
        has_more = len(all_subs) > offset + PAGE_SIZE

        if not subs:
            await message.edit_text("Больше подписок нет.")
            return

        lines = ["Ваши подписки (нажмите кнопку для действий):"]
        for s in subs:
            loc_name = get_location_name(s['location_id'])
            line = (
                f"#{s['id']}: город: {loc_name} | комнаты: {s['rooms']} | "
                f"цена: {s['price_min']}-{s['price_max']}"
            )
            lines.append(line)
        text = "\n".join(lines)

        keyboard = InlineKeyboardMarkup(inline_keyboard=[])
        for s in subs:
            # Каждая кнопка на отдельной строке
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Подробнее",
                    callback_data=f"sub_view:{s['id']}",
                ),
            ])
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Редактировать",
                    callback_data=f"sub_edit:{s['id']}",
                ),
            ])
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Пауза",
                    callback_data=f"sub_pause:{s['id']}",
                ),
            ])
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Удалить",
                    callback_data=f"sub_delete:{s['id']}",
                ),
            ])

        if has_more:
            keyboard.inline_keyboard.append([
                InlineKeyboardButton(
                    text="Ещё →",
                    callback_data=f"list_more:{offset + PAGE_SIZE}",
                ),
            ])

        await message.edit_text(text, reply_markup=keyboard)

    async def _handle_sub_view(user_id: int, sub_id: int, sub: dict, message: Message) -> None:
        """Показать детали подписки."""
        loc_name = get_location_name(sub['location_id'])
        text = (
            f"Подписка #{sub['id']}\n"
            f"• Город: {loc_name}\n"
            f"• Комнаты: {sub['rooms']}\n"
            f"• Цена: {sub['price_min']}-{sub['price_max']}\n"
            f"• Создана: {sub['created_at']}"
        )
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="Редактировать", callback_data=f"sub_edit:{sub_id}"),
                ],
                [
                    InlineKeyboardButton(text="Пауза", callback_data=f"sub_pause:{sub_id}"),
                ],
                [
                    InlineKeyboardButton(text="Удалить", callback_data=f"sub_delete:{sub_id}"),
                ],
                [
                    InlineKeyboardButton(text="Назад к списку", callback_data="list_more:0"),
                ],
            ]
        )
        await message.edit_text(text, reply_markup=keyboard)
        LOGGER.info(
            "Subscription view",
            extra={"telegram_id": user_id, "subscription_id": sub_id},
        )

    async def _handle_sub_edit(user_id: int, sub_id: int, sub: dict, message: Message) -> None:
        """Редактирование подписки (заглушка — можно расширить)."""
        await message.edit_text(
            f"Редактирование подписки #{sub_id} пока не реализовано.\n"
            "Используйте команду /add для создания новой подписки или /remove для удаления."
        )
        LOGGER.info(
            "Subscription edit requested",
            extra={"telegram_id": user_id, "subscription_id": sub_id},
        )

    async def _handle_sub_pause(user_id: int, sub_id: int, sub: dict, message: Message) -> None:
        """Пауза подписки (заглушка — можно расширить)."""
        await message.edit_text(
            f"Пауза подписки #{sub_id} пока не реализована.\n"
            "Используйте команду /mode для изменения режима доставки."
        )
        LOGGER.info(
            "Subscription pause requested",
            extra={"telegram_id": user_id, "subscription_id": sub_id},
        )

    async def _handle_sub_delete(user_id: int, sub_id: int, sub: dict, message: Message) -> None:
        """Удаление подписки с подтверждением."""
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="Да, удалить", callback_data=f"sub_delete_confirm:{sub_id}"),
                ],
                [
                    InlineKeyboardButton(text="Отмена", callback_data=f"sub_view:{sub_id}"),
                ],
            ]
        )
        loc_name = get_location_name(sub['location_id'])
        await message.edit_text(
            f"Вы уверены, что хотите удалить подписку #{sub_id}?\n"
            f"Город: {loc_name}, комнаты: {sub['rooms']}",
            reply_markup=keyboard,
        )
        LOGGER.info(
            "Subscription delete confirmation requested",
            extra={"telegram_id": user_id, "subscription_id": sub_id},
        )

    # ==================== Subscription creation/editing flow ====================
    @router.callback_query(lambda c: c.data == "add_sub")
    async def handle_add_sub(callback_query: CallbackQuery) -> None:
        """Начало добавления подписки: шаг 1 - выбор локации."""
        user_id = callback_query.from_user.id
        await callback_query.answer()
        await clear_draft(user_id)  # очистить предыдущий draft
        await log_consent(user_id, "add_sub_start", {})
        # Покажем список популярных городов (областные центры)
        keyboard_rows = []
        for city_name, city_id in POPULAR_CITIES.items():
            # Используем title_case_ru для красивого отображения
            display_name = title_case_ru(city_name)
            keyboard_rows.append([
                InlineKeyboardButton(text=display_name, callback_data=f"add_loc:{city_id}")
            ])
        
        # Добавляем кнопку поиска по городу
        keyboard_rows.append([
            InlineKeyboardButton(text="🔍 Поиск по городу", callback_data="add_search_city")
        ])
        keyboard_rows.append([
            InlineKeyboardButton(text="Отмена", callback_data="cancel_add")
        ])
        
        keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_rows)
        await callback_query.message.edit_text(
            "Добавление подписки — шаг 1/4.\nВыберите город из списка или найдите другой:",
            reply_markup=keyboard,
        )

    @router.callback_query(lambda c: c.data == "add_search_city")
    async def handle_search_city(callback_query: CallbackQuery) -> None:
        """Обработчик поиска города по названию."""
        user_id = callback_query.from_user.id
        LOGGER.info("search_city_callback_received", extra={"user_id": user_id})
        await callback_query.answer()
        await callback_query.message.edit_text(
            "Введите название города для поиска (например, 'Барановичи', 'Солигорск'):\n"
            "Я найду подходящие варианты в базе локаций."
        )
        # Сохраним состояние, что пользователь ожидает ввода города
        draft = await get_draft(user_id) or {}
        draft["step"] = "search_city"
        await save_draft(user_id, draft)

    @router.callback_query(lambda c: c.data.startswith("add_loc:"))
    async def handle_add_loc(callback_query: CallbackQuery) -> None:
        """Шаг 1: сохранение локации и переход к выбору комнат."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        LOGGER.info("add_loc_callback_received", extra={"user_id": user_id, "data": data})
        await callback_query.answer()

        try:
            _, location_id = data.split(":", 1)
            location_id = location_id.strip()
        except ValueError:
            await callback_query.message.edit_text("Ошибка формата локации.")
            return

        draft = await get_draft(user_id) or {}
        draft["location_id"] = location_id
        draft["step"] = "rooms"
        await save_draft(user_id, draft)
        await log_consent(user_id, "add_loc", {"location_id": location_id})

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="1", callback_data="add_rooms:1")],
            [InlineKeyboardButton(text="2", callback_data="add_rooms:2")],
            [InlineKeyboardButton(text="3+", callback_data="add_rooms:3+")],
            [InlineKeyboardButton(text="Указать вручную", callback_data="add_rooms_custom")],
            [InlineKeyboardButton(text="Назад", callback_data="add_sub")],
            [InlineKeyboardButton(text="Отмена", callback_data="cancel_add")],
        ])
        await callback_query.message.edit_text(
            "Шаг 2/4. Выберите количество комнат:",
            reply_markup=keyboard,
        )

    @router.callback_query(lambda c: c.data.startswith("add_rooms:"))
    async def handle_add_rooms(callback_query: CallbackQuery) -> None:
        """Шаг 2: сохранение комнат и переход к выбору цены."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        await callback_query.answer()

        try:
            _, rooms = data.split(":", 1)
        except ValueError:
            await callback_query.message.edit_text("Ошибка формата.")
            return

        draft = await get_draft(user_id) or {}
        draft["rooms"] = rooms
        draft["step"] = "price"
        await save_draft(user_id, draft)
        await log_consent(user_id, "add_rooms", {"rooms": rooms})

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="до 50k", callback_data="add_price_preset:0-50000")],
            [InlineKeyboardButton(text="50k-100k", callback_data="add_price_preset:50000-100000")],
            [InlineKeyboardButton(text="100k+", callback_data="add_price_preset:100000-0")],
            [InlineKeyboardButton(text="Указать вручную", callback_data="add_price_custom")],
            [InlineKeyboardButton(text="Назад", callback_data=f"add_loc:{draft.get('location_id', '')}")],
            [InlineKeyboardButton(text="Отмена", callback_data="cancel_add")],
        ])
        await callback_query.message.edit_text(
            "Шаг 3/4. Укажите цену (минимум - максимум) или выберите диапазон:",
            reply_markup=keyboard,
        )

    @router.callback_query(lambda c: c.data == "add_rooms_custom")
    async def handle_add_rooms_custom(callback_query: CallbackQuery) -> None:
        """Запрос ручного ввода комнат."""
        user_id = callback_query.from_user.id
        await callback_query.answer()
        draft = await get_draft(user_id) or {}
        draft["step"] = "rooms_custom"
        await save_draft(user_id, draft)
        await callback_query.message.edit_text(
            "Введите количество комнат текстом (например, '1,2' или '3+'):"
        )

    @router.callback_query(lambda c: c.data.startswith("add_price_preset:"))
    async def handle_add_price_preset(callback_query: CallbackQuery) -> None:
        """Шаг 3: сохранение пресета цены и переход к подтверждению."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        await callback_query.answer()

        try:
            _, preset = data.split(":", 1)
            price_min_str, price_max_str = preset.split("-")
            price_min = int(price_min_str) if price_min_str != "0" else None
            price_max = int(price_max_str) if price_max_str != "0" else None
        except (ValueError, IndexError):
            await callback_query.message.edit_text("Ошибка формата пресета.")
            return

        draft = await get_draft(user_id) or {}
        draft["price_min"] = price_min
        draft["price_max"] = price_max
        draft["step"] = "confirm"
        await save_draft(user_id, draft)
        await log_consent(user_id, "add_price_preset", {"price_min": price_min, "price_max": price_max})

        await _show_confirmation_step(user_id, callback_query.message)

    @router.callback_query(lambda c: c.data == "add_price_custom")
    async def handle_add_price_custom(callback_query: CallbackQuery) -> None:
        """Запрос ручного ввода цены."""
        user_id = callback_query.from_user.id
        await callback_query.answer()
        draft = await get_draft(user_id) or {}
        draft["step"] = "price_custom"
        await save_draft(user_id, draft)
        await callback_query.message.edit_text(
            "Введите диапазон цен в формате 'цена_от-цена_до' (например, '50000-150000'):"
        )

    @router.callback_query(lambda c: c.data == "confirm_add")
    async def handle_confirm_add(callback_query: CallbackQuery) -> None:
        """Подтверждение создания подписки."""
        user_id = callback_query.from_user.id
        await callback_query.answer()

        draft = await get_draft(user_id)
        if not draft:
            await callback_query.message.edit_text("Черновик не найден. Начните заново.")
            return

        # Проверяем, что все обязательные поля есть
        required = ["location_id", "rooms"]
        for field in required:
            if field not in draft:
                await callback_query.message.edit_text(f"Не заполнено поле {field}. Начните заново.")
                return

        # Создаём подписку
        sub_id = await add_subscription(
            user_id,
            draft["location_id"],
            draft["rooms"],
            draft.get("price_min"),
            draft.get("price_max"),
        )
        await clear_draft(user_id)
        await log_consent(user_id, "confirm_add", {"subscription_id": sub_id, "draft": draft})

        # Получаем режим доставки пользователя
        mode = await get_user_delivery_mode(user_id)
        subs = await list_subscriptions(user_id)
        created = next((s for s in subs if int(s["id"]) == sub_id), None)
        
        # Получаем название города для отображения
        loc_name = get_location_name(draft['location_id'])

        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Мои подписки", callback_data="list_more:0")],
            [InlineKeyboardButton(text="Добавить ещё", callback_data="add_sub")],
        ])

        # Логика для режима only_new
        if mode == DELIVERY_MODE_ONLY_NEW and created:
            await initialize_subscription_only_new_baseline(
                telegram_id=user_id,
                subscription=created,
                page_size=notify_config.page_size,
            )
            await callback_query.message.edit_text(
                f"Подписка создана! ID: {sub_id}\n"
                f"Город: {loc_name}, комнаты: {draft['rooms']}, "
                f"цена: {draft.get('price_min', '?')}-{draft.get('price_max', '?')}\n"
                "Режим only_new: текущие объявления зафиксированы, буду присылать только новые.",
                reply_markup=keyboard,
            )
            return

        # Логика для режима all
        if mode == DELIVERY_MODE_ALL and created:
            if notifications_enabled:
                sent_count = await send_catchup_for_user_subscription(
                    bot=bot,
                    telegram_id=user_id,
                    subscription=created,
                    config=notify_config,
                )
                await callback_query.message.edit_text(
                    f"Подписка создана! ID: {sub_id}\n"
                    f"Город: {loc_name}, комнаты: {draft['rooms']}, "
                    f"цена: {draft.get('price_min', '?')}-{draft.get('price_max', '?')}\n"
                    f"Режим all: отправлено объявлений сейчас: {sent_count}.",
                    reply_markup=keyboard,
                )
            else:
                await callback_query.message.edit_text(
                    f"Подписка создана! ID: {sub_id}\n"
                    f"Город: {loc_name}, комнаты: {draft['rooms']}, "
                    f"цена: {draft.get('price_min', '?')}-{draft.get('price_max', '?')}\n"
                    "Режим all установлен, но отправка уведомлений сейчас отключена (USE_POLLING=0).",
                    reply_markup=keyboard,
                )
            return

        # Fallback для других случаев (например, неизвестный режим)
        await callback_query.message.edit_text(
            f"Подписка создана! ID: {sub_id}\n"
            f"Город: {loc_name}, комнаты: {draft['rooms']}, "
            f"цена: {draft.get('price_min', '?')}-{draft.get('price_max', '?')}",
            reply_markup=keyboard,
        )

    @router.callback_query(lambda c: c.data == "cancel_add")
    async def handle_cancel_add(callback_query: CallbackQuery) -> None:
        """Отмена добавления подписки."""
        user_id = callback_query.from_user.id
        await callback_query.answer()
        await clear_draft(user_id)
        await log_consent(user_id, "cancel_add", {})
        
        try:
            await callback_query.message.edit_text("Добавление подписки отменено.")
        except TelegramBadRequest as e:
            if "message can't be edited" in str(e):
                # Если сообщение нельзя отредактировать, отправляем новое
                await callback_query.message.answer("Добавление подписки отменено.")
            else:
                raise

    async def _show_confirmation_step(user_id: int, message: Message) -> None:
        """Показать шаг подтверждения с данными из draft."""
        draft = await get_draft(user_id)
        if not draft:
            # Используем answer вместо edit_text для случая, когда сообщение нельзя редактировать
            await message.answer("Черновик не найден.")
            return

        location_id = draft.get('location_id')
        if location_id:
            city_display = get_location_name(location_id)
        else:
            city_display = "не указан"
        
        text = (
            "Шаг 4/4. Проверьте данные подписки:\n"
            f"• Город: {city_display}\n"
            f"• Комнаты: {draft.get('rooms', 'не указано')}\n"
            f"• Цена: {draft.get('price_min', '?')}-{draft.get('price_max', '?')}\n"
            "\nВсё верно?"
        )
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Подтвердить", callback_data="confirm_add")],
            [InlineKeyboardButton(text="Изменить параметры", callback_data="edit_field:all")],
            [InlineKeyboardButton(text="Отмена", callback_data="cancel_add")],
        ])
        
        try:
            await message.edit_text(text, reply_markup=keyboard)
        except TelegramBadRequest as e:
            if "message can't be edited" in str(e):
                # Если сообщение нельзя отредактировать (слишком старое или удалено),
                # отправляем новое сообщение
                await message.answer(text, reply_markup=keyboard)
            else:
                # Пробрасываем другие ошибки TelegramBadRequest
                raise

    # Обработчик для редактирования поля (заглушка)
    @router.callback_query(lambda c: c.data.startswith("edit_field:"))
    async def handle_edit_field(callback_query: CallbackQuery) -> None:
        """Редактирование конкретного поля."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        await callback_query.answer()
        # Пока просто возвращаем на шаг 1
        try:
            await callback_query.message.edit_text("Редактирование пока не реализовано. Начните заново.")
        except TelegramBadRequest as e:
            if "message can't be edited" in str(e):
                # Если сообщение нельзя отредактировать, отправляем новое
                await callback_query.message.answer("Редактирование пока не реализовано. Начните заново.")
            else:
                raise
        await log_consent(user_id, "edit_field", {"field": data})

    # ==================== Text input handlers ====================
    @router.message(lambda m: m.text and not m.text.startswith("/"))
    async def handle_text_input(message: Message) -> None:
        """Обработка текстового ввода для custom комнат и цены."""
        user_id = message.from_user.id
        draft = await get_draft(user_id)
        if not draft:
            return  # не наш draft, игнорируем

        step = draft.get("step")
        text = message.text.strip()

        if step == "rooms_custom":
            # Валидация ввода комнат
            if not text:
                await message.answer("Введите количество комнат.")
                return
            draft["rooms"] = text
            draft["step"] = "price"
            await save_draft(user_id, draft)
            await log_consent(user_id, "add_rooms_custom", {"rooms": text})
            # Показать шаг выбора цены
            keyboard = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="до 50k", callback_data="add_price_preset:0-50000")],
                [InlineKeyboardButton(text="50k-100k", callback_data="add_price_preset:50000-100000")],
                [InlineKeyboardButton(text="100k+", callback_data="add_price_preset:100000-0")],
                [InlineKeyboardButton(text="Указать вручную", callback_data="add_price_custom")],
                [InlineKeyboardButton(text="Назад", callback_data=f"add_loc:{draft.get('location_id', '')}")],
                [InlineKeyboardButton(text="Отмена", callback_data="cancel_add")],
            ])
            await message.answer(
                "Шаг 3/4. Укажите цену (минимум - максимум) или выберите диапазон:",
                reply_markup=keyboard,
            )
        elif step == "price_custom":
            # Парсинг цены
            try:
                parts = text.split("-")
                if len(parts) != 2:
                    raise ValueError
                price_min = int(parts[0].strip()) if parts[0].strip() else None
                price_max = int(parts[1].strip()) if parts[1].strip() else None
                if price_min is not None and price_max is not None and price_min > price_max:
                    raise ValueError
            except ValueError:
                await message.answer("Неверный формат. Введите 'цена_от-цена_до' (например, '50000-150000').")
                return
            draft["price_min"] = price_min
            draft["price_max"] = price_max
            draft["step"] = "confirm"
            await save_draft(user_id, draft)
            await log_consent(user_id, "add_price_custom", {"price_min": price_min, "price_max": price_max})
            await _show_confirmation_step(user_id, message)
        elif step == "search_city":
            LOGGER.info("search_city_text_received", extra={"user_id": user_id, "text": text})
            # Поиск города по введенному тексту
            if not text:
                await message.answer("Введите название города для поиска.")
                return
            
            # Используем SeoTools для поиска
            seo = SeoTools()
            matches = []
            
            # Ищем совпадения в названиях городов
            for city_name, city_id in seo.locations.items():
                if text.lower() in city_name.lower():
                    matches.append((city_name, city_id))
            
            if not matches:
                await message.answer(f"Город '{text}' не найден. Попробуйте другое название.")
                return
            
            # Ограничиваем количество результатов для удобства
            matches = matches[:10]
            
            # Создаем кнопки для найденных городов
            keyboard_buttons = []
            for city_name, city_id in matches:
                display_name = title_case_ru(city_name)
                keyboard_buttons.append(
                    [InlineKeyboardButton(text=display_name, callback_data=f"add_loc:{city_id}")]
                )
            
            # Добавляем кнопку "Назад"
            keyboard_buttons.append(
                [InlineKeyboardButton(text="Назад к выбору города", callback_data="add_sub")]
            )
            
            keyboard = InlineKeyboardMarkup(inline_keyboard=keyboard_buttons)
            
            await message.answer(
                f"Найдено {len(matches)} городов по запросу '{text}':",
                reply_markup=keyboard,
            )
            await log_consent(user_id, "search_city", {"query": text, "matches": len(matches)})
        else:
            # Игнорируем
            pass

    @router.message(F.location)
    async def handle_location(message: Message) -> None:
        """Обработка геолокации от пользователя."""
        user_id = message.from_user.id
        location = message.location
        lat = location.latitude
        lon = location.longitude
        logger = logging.getLogger("kufar")
        logger.info(f"Получена геолокация от user {user_id}: {lat}, {lon}")
        from storage import set_user_geo, get_user_settings
        from services.geo import get_city_from_coordinates
        from kufar.seotools import SeoTools

        await set_user_geo(user_id, lat, lon)
        city = await get_city_from_coordinates(lat, lon)
        if city:
            seo = SeoTools()
            location_id = seo.resolve_id(city)
            if location_id:
                # Проверяем, есть ли уже default_location_id
                settings = await get_user_settings(user_id)
                default_location_id = settings.get('default_location_id')
                if default_location_id and default_location_id.strip():
                    # Уже есть ручной выбор, не перезаписываем, но уведомляем
                    await message.answer(
                        f"Ваша геолокация сохранена. Определён город {city}, "
                        f"но поиск будет использовать ранее выбранный город (ID: {default_location_id})."
                    )
                else:
                    # Сохраняем как default_location_id
                    from storage import set_user_settings
                    await set_user_settings(user_id, default_location_id=location_id)
                    await message.answer(
                        f"Геолокация сохранена. Теперь поиск будет учитывать город {city}."
                    )
            else:
                await message.answer(
                    f"Геолокация сохранена, но город {city} не найден в базе. Поиск будет производиться по всей стране."
                )
        else:
            await message.answer(
                "Геолокация сохранена, но не удалось определить город. Поиск будет производиться по всей стране."
            )

    # Обработчики reply-кнопок основной клавиатуры
    @router.message(lambda m: m.text == "🔍 Поиск")
    async def handle_search_button(message: Message) -> None:
        await add_user(message.from_user.id)
        # Вызываем callback добавления подписки (шаг 1)
        from aiogram.types import CallbackQuery
        # Эмулируем callback "add_sub"
        # Просто отправляем сообщение с инструкцией
        await message.answer("Чтобы добавить подписку, используйте команду /add или нажмите кнопку 'Добавить подписку' в меню.")

    @router.message(lambda m: m.text == "📋 Мои подписки")
    async def handle_subscriptions_button(message: Message) -> None:
        user_id = message.from_user.id
        await add_user(user_id)
        # Показать список подписок (аналогично callback "show_subs")
        from storage import list_subscriptions
        subs = await list_subscriptions(user_id)
        if not subs:
            await message.answer("У вас пока нет подписок.")
        else:
            text = "Ваши подписки:\n" + "\n".join(
                f"{i+1}. Город: {sub['location_id']}, комнаты: {sub['rooms']}, цена: {sub.get('price_min', '?')}-{sub.get('price_max', '?')}"
                for i, sub in enumerate(subs)
            )
            await message.answer(text)

    @router.message(lambda m: m.text == "⚙️ Режим уведомлений")
    async def handle_mode_button(message: Message) -> None:
        user_id = message.from_user.id
        await add_user(user_id)
        # Показать inline-клавиатуру выбора режима (аналогично callback "open_mode")
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="Все объявления", callback_data="mode_all")],
                [InlineKeyboardButton(text="Только новые", callback_data="mode_only_new")],
            ]
        )
        await message.answer("Выберите режим уведомлений:", reply_markup=keyboard)

    @router.message(lambda m: m.text == "ℹ️ Помощь")
    async def handle_help_button(message: Message) -> None:
        help_text = (
            "Я бот для мониторинга недвижимости на Kufar.\n"
            "📋 **Доступные команды:**\n"
            "/start – начать работу, главное меню\n"
            "/help – эта справка\n"
            "/add – добавить подписку (формат: Город; комнаты; цена_от‑цена_до)\n"
            "/list – показать список ваших подписок\n"
            "/remove – удалить подписку по ID\n"
            "/mode – изменить режим уведомлений (all / only_new)\n"
            "/search – поиск объявлений (добавить подписку)\n"
            "/subscriptions – синоним /list\n\n"
            "⚡ **Быстрые кнопки** (reply‑клавиатура):\n"
            "🔍 Поиск – добавить подписку\n"
            "📋 Мои подписки – список подписок\n"
            "⚙️ Режим уведомлений – выбор режима\n"
            "ℹ️ Помощь – эта справка\n\n"
            "Все inline‑кнопки используют единый стиль с эмодзи и префиксной схмой callback_data."
        )
        await message.answer(help_text)

    @router.callback_query(lambda c: True)
    async def handle_unknown_callback(callback_query: CallbackQuery) -> None:
        """Обработчик для неизвестных callback'ов."""
        user_id = callback_query.from_user.id
        data = callback_query.data
        LOGGER.warning(
            "unknown_callback_received",
            extra={"user_id": user_id, "data": data}
        )
        await callback_query.answer("Неизвестная команда", show_alert=False)

    return router


def _build_dispatcher(bot: Bot, notify_config: NotifyConfig, notifications_enabled: bool) -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(_build_router(bot=bot, notify_config=notify_config, notifications_enabled=notifications_enabled))
    return dp


async def _scheduler_loop(
    bot: Bot,
    notify_config: NotifyConfig,
    interval_seconds: int,
    stop_event: asyncio.Event,
    refresh_locations: bool,
    locations_max_age_days: int,
    locations_timeout_seconds: float,
) -> None:
    """Background scheduler loop (placeholder)."""
    while not stop_event.is_set():
        if refresh_locations:
            await _refresh_locations_if_needed(
                max_age_days=locations_max_age_days,
                timeout_seconds=locations_timeout_seconds,
            )
        try:
            await run_notification_tick(bot=bot, config=notify_config)
        except Exception as exc:  # pragma: no cover - scheduler safety
            LOGGER.warning("notification_tick_failed", extra={"event": "notification_tick_failed", "error": str(exc)})
        LOGGER.info(
            "scheduler_tick",
            extra={"event": "scheduler_tick", "interval_seconds": interval_seconds},
        )
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue


async def _run_polling_mode() -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")

    await init_db()
    refresh_locations = _is_locations_auto_refresh_enabled()
    locations_max_age_days = _get_locations_max_age_days()
    locations_timeout_seconds = _get_locations_refresh_timeout_seconds()
    if refresh_locations:
        await _refresh_locations_if_needed(
            max_age_days=locations_max_age_days,
            timeout_seconds=locations_timeout_seconds,
        )

    bot = Bot(token=token)
    notify_config = get_notify_config_from_env()
    dp = _build_dispatcher(bot=bot, notify_config=notify_config, notifications_enabled=True)
    interval_seconds = _get_scheduler_interval_seconds()
    stop_event = asyncio.Event()
    scheduler_task = asyncio.create_task(
        _scheduler_loop(
            bot=bot,
            notify_config=notify_config,
            interval_seconds=interval_seconds,
            stop_event=stop_event,
            refresh_locations=refresh_locations,
            locations_max_age_days=locations_max_age_days,
            locations_timeout_seconds=locations_timeout_seconds,
        )
    )

    # Запуск GBX‑based poller (уведомления включены)
    poller_task = asyncio.create_task(
        start_subscription_based_poller(bot=bot, notify_config=notify_config, notifications_enabled=True)
    )

    try:
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot)
    finally:
        stop_event.set()
        scheduler_task.cancel()
        poller_task.cancel()
        with suppress(asyncio.CancelledError):
            await scheduler_task
            await poller_task
        await bot.session.close()


def create_webhook_app():
    # Import FastAPI lazily so polling mode does not require web dependencies.
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import JSONResponse

    _load_env()
    _configure_logging()

    app = FastAPI(title="Kufar Bot Webhook")
    route_path = _get_webhook_route_path()
    public_path = _get_webhook_public_path(route_path)
    secret_token = _get_webhook_secret_token()

    app.state.initialized = False
    app.state.bot = None
    app.state.dp = None

    @app.on_event("startup")
    async def on_startup() -> None:
        if _is_polling_enabled():
            LOGGER.info(
                "webhook_mode_disabled",
                extra={"event": "webhook_mode_disabled", "reason": "USE_POLLING=1"},
            )
            return

        token = os.getenv("TELEGRAM_BOT_TOKEN")
        if not token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")

        await init_db()
        if _is_locations_auto_refresh_enabled():
            await _refresh_locations_if_needed(
                max_age_days=_get_locations_max_age_days(),
                timeout_seconds=_get_locations_refresh_timeout_seconds(),
            )

        bot = Bot(token=token)
        notify_config = get_notify_config_from_env()
        dp = _build_dispatcher(bot=bot, notify_config=notify_config, notifications_enabled=False)
        app.state.bot = bot
        app.state.dp = dp
        app.state.initialized = True

        base_url = _get_webhook_base_url()
        if base_url:
            webhook_url = f"{base_url}{public_path}"
            await bot.set_webhook(url=webhook_url, secret_token=secret_token)
            LOGGER.info(
                "webhook_set",
                extra={"event": "webhook_set", "url": webhook_url, "route_path": route_path},
            )
        else:
            LOGGER.warning(
                "webhook_base_url_missing",
                extra={"event": "webhook_base_url_missing", "hint": "Set WEBHOOK_BASE_URL"},
            )

        # Запуск GBX‑based poller в фоне (уведомления отключены в webhook режиме)
        poller_task = asyncio.create_task(
            start_subscription_based_poller(bot=bot, notify_config=notify_config, notifications_enabled=False)
        )
        app.state.poller_task = poller_task

    @app.on_event("shutdown")
    async def on_shutdown() -> None:
        bot = app.state.bot
        if bot is not None:
            await bot.session.close()
        
        # Отмена задачи poller
        poller_task = getattr(app.state, "poller_task", None)
        if poller_task is not None:
            poller_task.cancel()
            with suppress(asyncio.CancelledError):
                await poller_task

    @app.get("/health")
    async def health() -> JSONResponse:
        return JSONResponse({"ok": True, "mode": "webhook", "initialized": bool(app.state.initialized)})

    @app.post(route_path)
    async def telegram_webhook(request: Request) -> JSONResponse:
        if _is_polling_enabled():
            raise HTTPException(status_code=503, detail="Webhook mode disabled by USE_POLLING=1")
        if not app.state.initialized or app.state.bot is None or app.state.dp is None:
            raise HTTPException(status_code=503, detail="Webhook runtime is not initialized")

        if secret_token:
            incoming_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
            if incoming_secret != secret_token:
                raise HTTPException(status_code=403, detail="Invalid webhook secret token")

        payload = await request.json()
        update = Update.model_validate(payload)
        await app.state.dp.feed_update(app.state.bot, update)
        return JSONResponse({"ok": True})

    return app


async def _run_webhook_dev_server() -> None:
    try:
        import uvicorn
    except ImportError as exc:
        raise RuntimeError("Install uvicorn to run webhook mode locally: pip install uvicorn") from exc

    host = os.getenv("WEBHOOK_HOST", "0.0.0.0")
    port_raw = os.getenv("PORT", "8000")
    try:
        port = int(port_raw)
    except ValueError:
        port = 8000

    app = create_webhook_app()
    server = uvicorn.Server(uvicorn.Config(app=app, host=host, port=port, log_level="info"))
    await server.serve()


async def main() -> None:
    _load_env()
    _configure_logging()
    if _is_polling_enabled():
        await _run_polling_mode()
    else:
        await _run_webhook_dev_server()


if __name__ == "__main__":
    asyncio.run(main())
