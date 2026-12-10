from __future__ import annotations

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.database import DebtRecord, DebtorSummary
from bot.security import format_money

BTN_LIST = "📋 Qarzdorlarni ko'rish"
BTN_ADD = "➕ Qarz qo'shish"
BTN_DELETE = "🗑 Qarzdorni o'chirish"
BTN_STATS = "📊 Jami qarzlar"
BTN_CANCEL = "❌ Bekor qilish"
BTN_SKIP_NOTE = "✅ Izohsiz saqlash"

PAGE_SIZE = 8


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_ADD), KeyboardButton(text=BTN_LIST)],
            [KeyboardButton(text=BTN_DELETE), KeyboardButton(text=BTN_STATS)],
        ],
        resize_keyboard=True,
    )


def cancel_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_CANCEL)]],
        resize_keyboard=True,
    )


def note_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_SKIP_NOTE)],
            [KeyboardButton(text=BTN_CANCEL)],
        ],
        resize_keyboard=True,
    )


def _paginate(items: list[DebtorSummary], page: int) -> tuple[list[DebtorSummary], int, int]:
    total_pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    safe_page = max(0, min(page, total_pages - 1))
    start = safe_page * PAGE_SIZE
    return items[start : start + PAGE_SIZE], safe_page, total_pages


def debtors_list_kb(
    debtors: list[DebtorSummary], currency: str, page: int = 0
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    chunk, safe_page, total_pages = _paginate(debtors, page)

    for debtor in chunk:
        label = f"👤 {debtor.name} — {format_money(debtor.total_amount, currency)}"
        builder.row(
            InlineKeyboardButton(text=label, callback_data=f"view:{debtor.id}:{safe_page}")
        )

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav.append(
                InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"list:{safe_page - 1}")
            )
        nav.append(
            InlineKeyboardButton(text=f"{safe_page + 1}/{total_pages}", callback_data="noop")
        )
        if safe_page < total_pages - 1:
            nav.append(
                InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"list:{safe_page + 1}")
            )
        builder.row(*nav)

    return builder.as_markup()


def delete_select_kb(
    debtors: list[DebtorSummary], currency: str, page: int = 0
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    chunk, safe_page, total_pages = _paginate(debtors, page)

    for debtor in chunk:
        label = f"🗑 {debtor.name} — {format_money(debtor.total_amount, currency)}"
        builder.row(
            InlineKeyboardButton(text=label, callback_data=f"askdel:{debtor.id}:{safe_page}")
        )

    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if safe_page > 0:
            nav.append(
                InlineKeyboardButton(text="⬅️ Oldingi", callback_data=f"dellist:{safe_page - 1}")
            )
        nav.append(
            InlineKeyboardButton(text=f"{safe_page + 1}/{total_pages}", callback_data="noop")
        )
        if safe_page < total_pages - 1:
            nav.append(
                InlineKeyboardButton(text="Keyingi ➡️", callback_data=f"dellist:{safe_page + 1}")
            )
        builder.row(*nav)

    return builder.as_markup()


def quick_pick_debtor_kb(debtors: list[DebtorSummary]) -> InlineKeyboardMarkup | None:
    if not debtors:
        return None
    builder = InlineKeyboardBuilder()
    for debtor in debtors[:6]:
        builder.button(text=f"👤 {debtor.name}", callback_data=f"pick:{debtor.id}")
    builder.adjust(2)
    return builder.as_markup()


def debtor_detail_kb(
    debtor_id: int, records: list[DebtRecord], currency: str, page: int = 0
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="➕ Yana qarz qo'shish", callback_data=f"addfor:{debtor_id}"
        )
    )
    for rec in records[:8]:
        note_hint = (
            f" ({rec.note[:18]}...)"
            if len(rec.note) > 18
            else (f" ({rec.note})" if rec.note else "")
        )
        builder.row(
            InlineKeyboardButton(
                text=f"✖️ O'chirish: {format_money(rec.amount, currency)}{note_hint}",
                callback_data=f"delentry:{rec.id}:{page}",
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="🗑 Qarzdorni butunlay o'chirish",
            callback_data=f"askdel:{debtor_id}:{page}",
        )
    )
    builder.row(
        InlineKeyboardButton(text="⬅️ Orqaga qaytish", callback_data=f"list:{page}")
    )
    return builder.as_markup()


def confirm_delete_kb(debtor_id: int, page: int = 0) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="✅ Ha, o'chirish", callback_data=f"confdel:{debtor_id}:{page}"
        ),
        InlineKeyboardButton(text="❌ Yo'q, qolsin", callback_data=f"view:{debtor_id}:{page}"),
    )
    return builder.as_markup()
