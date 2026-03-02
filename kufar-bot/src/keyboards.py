"""
Унифицированные клавиатуры для Kufar Bot.

Все inline-кнопки следуют единому стилю с эмодзи и префиксной схеме callback_data.
Префиксы:
- nav_  — навигация
- loc_  — локации
- mode_ — режимы уведомлений
- sub_  — действия с подпиской
- notif_ — управление уведомлениями
- conf_ — подтверждение
- add_  — добавление подписки
- list_ — пагинация списка
- help_ — помощь
"""
from typing import Optional, List, Dict, Any
from aiogram.types import (
    ReplyKeyboardMarkup,
    KeyboardButton,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from storage import (
    USER_STATUS_UNREGISTERED,
    USER_STATUS_CONFIGURED_ACTIVE,
    USER_STATUS_CONFIGURED_PAUSED,
    USER_STATUS_IN_SETUP,
    DELIVERY_MODE_ALL,
    DELIVERY_MODE_ONLY_NEW,
)
from kufar.seotools import title_case_ru, get_location_name
from services.location import get_all_cities
import logging
LOGGER = logging.getLogger("kufar")


# ==================== REPLY KEYBOARDS ====================

# ==================== INLINE KEYBOARDS ====================

def get_inline_main_menu(status: str) -> InlineKeyboardMarkup:
    """
    Главное меню в зависимости от статуса пользователя.
    
    :param status: один из USER_STATUS_*
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    
    if status == USER_STATUS_UNREGISTERED:
        builder.row(
            InlineKeyboardButton(text="➕ Начать настройку", callback_data="notif_setup")
        )
        
    elif status == USER_STATUS_CONFIGURED_ACTIVE:
        builder.row(
            InlineKeyboardButton(text="⏹️ Остановить", callback_data="notif_stop"),
            InlineKeyboardButton(text="✏️ Изменить", callback_data="notif_change"),
        )
        builder.row(
            InlineKeyboardButton(text="🌆 Выбор города", callback_data="settings_city"),
        )
        
    elif status == USER_STATUS_CONFIGURED_PAUSED:
        builder.row(
            InlineKeyboardButton(text="▶️ Возобновить", callback_data="notif_resume"),
            InlineKeyboardButton(text="✏️ Изменить", callback_data="notif_change"),
        )
        builder.row(
            InlineKeyboardButton(text="🌆 Выбор города", callback_data="settings_city"),
        )
        
    elif status == USER_STATUS_IN_SETUP:
        builder.row(
            InlineKeyboardButton(text="➕ Добавить подписку", callback_data="add_sub"),
        )
        
    else:  # fallback для неизвестных статусов
        builder.row(
            InlineKeyboardButton(text="▶️ Возобновить", callback_data="notif_resume"),
            InlineKeyboardButton(text="⏹️ Стоп", callback_data="notif_stop"),
        )
        builder.row(
            InlineKeyboardButton(text="✏️ Изменить", callback_data="notif_change"),
            InlineKeyboardButton(text="🔄 Сбросить и начать", callback_data="notif_reset"),
        )
    
    return builder.as_markup()


def get_inline_mode_selection() -> InlineKeyboardMarkup:
    """Клавиатура выбора режима уведомлений."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📨 Все объявления", callback_data="mode_all"),
        InlineKeyboardButton(text="🆕 Только новые", callback_data="mode_only_new"),
    )
    return builder.as_markup()


def get_inline_city_selection(page: int = 0) -> InlineKeyboardMarkup:
    """
    Клавиатура выбора города для настроек пользователя.
    
    :param page: номер страницы (пагинация по 20 городов)
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    cities = get_all_cities()
    if not cities:
        # Если список городов пуст, предлагаем вернуться в меню настроек
        builder.row(
            InlineKeyboardButton(text="🔙 Назад в меню", callback_data="settings")
        )
        return builder.as_markup()
    
    page_size = 20
    total = len(cities)
    start = page * page_size
    end = start + page_size
    
    # Кнопки городов
    for city in cities[start:end]:
        builder.row(
            InlineKeyboardButton(text=city, callback_data=f"city_select:{city}")
        )
    
    # Пагинация
    pagination_buttons = []
    if page > 0:
        pagination_buttons.append(
            InlineKeyboardButton(text="◀️ Назад", callback_data=f"city_page:{page-1}")
        )
    if end < total:
        pagination_buttons.append(
            InlineKeyboardButton(text="Вперед ▶️", callback_data=f"city_page:{page+1}")
        )
    if pagination_buttons:
        builder.row(*pagination_buttons)
    
    # Кнопка возврата в меню настроек
    builder.row(
        InlineKeyboardButton(text="🔙 Назад в меню", callback_data="settings")
    )
    
    return builder.as_markup()


def get_inline_location_selection(popular_cities: Dict[str, str]) -> InlineKeyboardMarkup:
    """
    Клавиатура выбора локации (шаг 1 добавления подписки).
    
    :param popular_cities: словарь {название: location_id}
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    for city_name, city_id in popular_cities.items():
        display = title_case_ru(city_name)
        builder.row(
            InlineKeyboardButton(text=f"📍 {display}", callback_data=f"add_loc:{city_id}")
        )
    builder.row(
        InlineKeyboardButton(text="🔍 Поиск по городу", callback_data="add_search_city")
    )
    builder.row(
        InlineKeyboardButton(text="❌ Отмена", callback_data="add_cancel")
    )
    return builder.as_markup()


def get_inline_rooms_selection(back_data: str = "add_sub") -> InlineKeyboardMarkup:
    """
    Клавиатура выбора комнат (шаг 2).
    
    :param back_data: callback_data для кнопки "Назад"
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="1", callback_data="add_rooms:1"),
        InlineKeyboardButton(text="2", callback_data="add_rooms:2"),
        InlineKeyboardButton(text="3+", callback_data="add_rooms:3+"),
    )
    builder.row(
        InlineKeyboardButton(text="✏️ Указать вручную", callback_data="add_rooms:custom")
    )
    builder.row(
        InlineKeyboardButton(text="🔙 Назад", callback_data=back_data),
        InlineKeyboardButton(text="❌ Отмена", callback_data="add_cancel"),
    )
    LOGGER.debug("get_inline_main_menu", extra={"status": status, "rows": len(builder._markup)})
    return builder.as_markup()


def get_inline_price_selection(back_data: str = "add_loc_0") -> InlineKeyboardMarkup:
    """
    Клавиатура выбора цены (шаг 3).
    
    :param back_data: callback_data для кнопки "Назад"
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="💰 до 50k", callback_data="add_price:0-50000"),
        InlineKeyboardButton(text="💰 50k‑100k", callback_data="add_price:50000-100000"),
    )
    builder.row(
        InlineKeyboardButton(text="💰 100k+", callback_data="add_price:100000-0"),
    )
    builder.row(
        InlineKeyboardButton(text="✏️ Указать вручную", callback_data="add_price:custom")
    )
    builder.row(
        InlineKeyboardButton(text="🔙 Назад", callback_data=back_data),
        InlineKeyboardButton(text="❌ Отмена", callback_data="add_cancel"),
    )
    return builder.as_markup()


def get_inline_subscription_confirmation(
    location_id: str,
    rooms: str,
    price_min: Optional[int],
    price_max: Optional[int],
) -> InlineKeyboardMarkup:
    """
    Клавиатура подтверждения данных подписки (шаг 4).
    
    :param location_id: ID локации
    :param rooms: строка комнат
    :param price_min: минимальная цена (или None)
    :param price_max: максимальная цена (или None)
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Подтвердить", callback_data="add_confirm"),
        InlineKeyboardButton(text="✏️ Изменить параметры", callback_data="add_edit_all"),
    )
    builder.row(
        InlineKeyboardButton(text="❌ Отмена", callback_data="add_cancel"),
    )
    return builder.as_markup()


def get_inline_subscription_list(
    subscriptions: List[Dict[str, Any]],
    offset: int = 0,
    page_size: int = 5,
) -> InlineKeyboardMarkup:
    """
    Клавиатура списка подписок с пагинацией.
    
    :param subscriptions: список подписок
    :param offset: текущий offset
    :param page_size: размер страницы
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    
    for sub in subscriptions[offset:offset + page_size]:
        sub_id = sub["id"]
        loc_name = get_location_name(sub["location_id"])
        # Кнопка "Подробнее" с эмодзи
        builder.row(
            InlineKeyboardButton(
                text=f"🔍 {loc_name} | {sub['rooms']}",
                callback_data=f"sub_view:{sub_id}",
            )
        )
        # Действия в одном ряду (максимум 4)
        builder.row(
            InlineKeyboardButton(text="✏️", callback_data=f"sub_edit:{sub_id}"),
            InlineKeyboardButton(text="⏸️", callback_data=f"sub_pause:{sub_id}"),
            InlineKeyboardButton(text="❌", callback_data=f"sub_delete:{sub_id}"),
        )
    
    # Пагинация
    total = len(subscriptions)
    if offset + page_size < total:
        builder.row(
            InlineKeyboardButton(
                text="📄 Ещё →",
                callback_data=f"list_more:{offset + page_size}",
            )
        )
    
    return builder.as_markup()


def get_inline_subscription_details(sub_id: int, sub: Dict[str, Any]) -> InlineKeyboardMarkup:
    """
    Клавиатура деталей подписки.
    
    :param sub_id: ID подписки
    :param sub: словарь с данными подписки
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✏️ Редактировать", callback_data=f"sub_edit:{sub_id}"),
        InlineKeyboardButton(text="⏸️ Пауза", callback_data=f"sub_pause:{sub_id}"),
    )
    builder.row(
        InlineKeyboardButton(text="🔄 Проверить сейчас", callback_data=f"sub_sync:{sub_id}"),
    )
    builder.row(
        InlineKeyboardButton(text="❌ Удалить", callback_data=f"sub_delete:{sub_id}"),
    )
    builder.row(
        InlineKeyboardButton(text="🔙 Назад к списку", callback_data="list_more:0"),
    )
    return builder.as_markup()


def get_inline_delete_confirmation(sub_id: int) -> InlineKeyboardMarkup:
    """
    Клавиатура подтверждения удаления подписки.
    
    :param sub_id: ID подписки
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Да, удалить", callback_data=f"conf_delete:{sub_id}"),
        InlineKeyboardButton(text="❌ Отмена", callback_data=f"sub_view:{sub_id}"),
    )
    return builder.as_markup()


def get_inline_stop_confirmation() -> InlineKeyboardMarkup:
    """Клавиатура подтверждения остановки уведомлений."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Подтвердить", callback_data="conf_stop"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="conf_cancel_stop"),
    )
    return builder.as_markup()


def get_inline_reset_confirmation() -> InlineKeyboardMarkup:
    """Клавиатура подтверждения сброса настроек."""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="✅ Подтвердить сброс", callback_data="conf_reset"),
        InlineKeyboardButton(text="❌ Отмена", callback_data="conf_cancel_reset"),
    )
    return builder.as_markup()


def get_inline_after_subscription_created(sub_id: int) -> InlineKeyboardMarkup:
    """
    Клавиатура после успешного создания подписки.
    
    :param sub_id: ID созданной подписки
    :return: InlineKeyboardMarkup
    """
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(text="📋 Мои подписки", callback_data="sub_list"),
        InlineKeyboardButton(text="➕ Добавить ещё", callback_data="add_sub"),
    )
    return builder.as_markup()


# ==================== UTILITIES ====================

def build_callback_data(prefix: str, *parts: str) -> str:
    """
    Строит строку callback_data по схеме "префикс:часть1:часть2:...".
    
    :param prefix: префикс (без подчёркивания)
    :param parts: дополнительные части
    :return: строка callback_data
    """
    return ":".join([prefix] + list(parts))

def parse_callback_data(data: str) -> tuple[str, list[str]]:
    """
    Парсит callback_data, разделённые двоеточием.
    
    :param data: строка callback_data
    :return: кортеж (префикс, список частей)
    """
    parts = data.split(":")
    return parts[0], parts[1:] if len(parts) > 1 else []