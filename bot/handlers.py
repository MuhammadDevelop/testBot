from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.config import Settings
from bot.database import DebtDatabase
from bot.keyboards import (
    BTN_ADD,
    BTN_CANCEL,
    BTN_DELETE,
    BTN_LIST,
    BTN_SKIP_NOTE,
    BTN_STATS,
    cancel_kb,
    confirm_delete_kb,
    debtor_detail_kb,
    debtors_list_kb,
    delete_select_kb,
    main_menu_kb,
    note_kb,
    quick_pick_debtor_kb,
)
from bot.middleware import AuthManager
from bot.security import (
    format_money,
    normalize_name,
    normalize_note,
    parse_amount,
    safe_html,
    verify_secret,
)

router = Router(name="qarz_router")
security_logger = logging.getLogger("qarz.security")


class AddDebtStates(StatesGroup):
    waiting_name = State()
    waiting_amount = State()
    waiting_note = State()


def _render_debtors_overview(
    debtor_count: int, total_amount: int, currency: str
) -> str:
    if debtor_count == 0:
        return (
            "📋 <b>Qarzdorlar ro'yxati bo'sh.</b>\n\n"
            "Yangi qarz qo'shish uchun <b>➕ Qarz qo'shish</b> tugmasini bosing."
        )
    return (
        f"📋 <b>Qarzdorlar ro'yxati</b> ({debtor_count} ta)\n"
        f"💰 Umumiy summa: <b>{format_money(total_amount, currency)}</b>\n\n"
        "Batafsil ko'rish uchun qarzdorni tanlang:"
    )


def _render_debtor_detail_text(
    name: str, total_amount: int, records: list, currency: str
) -> str:
    lines = [
        f"👤 <b>{safe_html(name)}</b>",
        f"💰 Jami qarz: <b>{format_money(total_amount, currency)}</b>",
        "",
        "🧾 <b>Qarz tarixi:</b>",
    ]
    for idx, rec in enumerate(records[:15], start=1):
        note_part = f" — {safe_html(rec.note)}" if rec.note else ""
        lines.append(
            f"{idx}. <b>{format_money(rec.amount, currency)}</b>{note_part} <i>({rec.created_at})</i>"
        )
    if len(records) > 15:
        lines.append(f"<i>...va yana {len(records) - 15} ta yozuv</i>")
    return "\n".join(lines)


def _parse_quick_add(text: str) -> tuple[str, int, str]:
    """'/add Ali Valiyev 150000 izoh' formatini ajratadi."""
    parts = text.split()[1:]
    if len(parts) < 2:
        raise ValueError("Format: /add &lt;ism&gt; &lt;summa&gt; [izoh]")

    amount_idx: int | None = None
    amount_val = 0
    for idx in range(1, len(parts)):
        candidate = parts[idx].replace("_", "").replace(",", "")
        if candidate.isdigit():
            amount_val = parse_amount(candidate)
            amount_idx = idx
            break

    if amount_idx is None:
        raise ValueError(
            "Summa topilmadi. Misol: <code>/add Ali 150000 non uchun</code>"
        )

    name = normalize_name(" ".join(parts[:amount_idx]))
    note = normalize_note(" ".join(parts[amount_idx + 1 :]))
    return name, amount_val, note


@router.message(Command("auth"))
async def cmd_auth(
    message: Message,
    db: DebtDatabase,
    auth_manager: AuthManager,
) -> None:
    if message.from_user is None:
        return
    user_id = message.from_user.id

    if auth_manager.is_authorized(user_id):
        await message.answer(
            "✅ Siz allaqachon tasdiqlangan egasiz.", reply_markup=main_menu_kb()
        )
        return

    if auth_manager.has_owner():
        await message.answer("⛔ Bot allaqachon boshqa egaga biriktirilgan.")
        return

    locked_for = auth_manager.rate_limiter.check_locked(user_id)
    if locked_for > 0:
        await message.answer(
            f"⏳ Juda ko'p noto'g'ri urinish. {locked_for} soniyadan keyin urinib ko'ring."
        )
        return

    parts = (message.text or "").split(maxsplit=1)
    provided = parts[1].strip() if len(parts) > 1 else ""
    if not verify_secret(provided, auth_manager.setup_key):
        locked_now = auth_manager.rate_limiter.record_failure(user_id)
        security_logger.warning("Noto'g'ri /auth kaliti: user_id=%s", user_id)
        if locked_now:
            await message.answer(
                f"🔒 Kalit noto'g'ri. Xavfsizlik uchun {locked_now} soniyaga bloklandi."
            )
        else:
            await message.answer("❌ Kalit noto'g'ri.")
        return

    await db.set_paired_owner_id(user_id)
    auth_manager.authorize_owner(user_id)
    await message.answer(
        "🔓 <b>Muvaffaqiyatli tasdiqlandi!</b>\n\n"
        f"Sizning Telegram ID: <code>{user_id}</code>\n"
        "Qo'shimcha xavfsizlik uchun <code>.env</code> faylida:\n"
        f"<code>ALLOWED_USER_IDS={user_id}</code> qilib belgilab qo'yishingiz mumkin.",
        reply_markup=main_menu_kb(),
    )


@router.message(StateFilter("*"), Command("cancel"))
@router.message(StateFilter("*"), F.text == BTN_CANCEL)
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Amal bekor qilindi.", reply_markup=main_menu_kb())


@router.message(CommandStart())
@router.message(Command("help"))
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "📒 <b>Shaxsiy Qarz Daftari</b>\n\n"
        "Imkoniyatlar:\n"
        "• <b>📋 Qarzdorlar</b> — barcha qarzdorlar va tarixni ko'rish\n"
        "• <b>➕ Qarz qo'shish</b> — yangi qarz yozish\n"
        "• <b>🗑 Qarzdorni o'chirish</b> — qarzdor yoki bitta qarzni o'chirish\n"
        "• <b>📊 Statistika</b> — umumiy hisobot\n\n"
        "⚡ Tezkor buyruq: <code>/add Ism Summa Izoh</code>\n"
        "Misol: <code>/add Sardor 250000 telefon ta'miri</code>",
        reply_markup=main_menu_kb(),
    )


@router.message(Command("add"))
async def cmd_quick_add(
    message: Message,
    state: FSMContext,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    await state.clear()
    try:
        name, amount, note = _parse_quick_add(message.text or "")
    except ValueError as exc:
        await message.answer(f"⚠️ {exc}", reply_markup=main_menu_kb())
        return

    _, stored_name, new_total = await db.add_debt(name, amount, note)
    note_line = f"\n📝 Izoh: {safe_html(note)}" if note else ""
    await message.answer(
        f"✅ <b>Qarz qo'shildi!</b>\n\n"
        f"👤 Qarzdor: <b>{safe_html(stored_name)}</b>\n"
        f"➕ Qo'shildi: <b>{format_money(amount, settings.currency_label)}</b>{note_line}\n"
        f"💰 Jami qarzi: <b>{format_money(new_total, settings.currency_label)}</b>",
        reply_markup=main_menu_kb(),
    )


@router.message(Command("list"))
@router.message(F.text == BTN_LIST)
async def show_debtors(
    message: Message,
    state: FSMContext,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    await state.clear()
    debtors = await db.list_debtors()
    total = sum(d.total_amount for d in debtors)
    text = _render_debtors_overview(len(debtors), total, settings.currency_label)
    kb = debtors_list_kb(debtors, settings.currency_label, page=0) if debtors else None
    await message.answer(text, reply_markup=kb or main_menu_kb())


@router.message(Command("stats"))
@router.message(F.text == BTN_STATS)
async def show_stats(
    message: Message,
    state: FSMContext,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    await state.clear()
    stats = await db.get_stats()
    if stats.debtor_count == 0:
        await message.answer("📊 Hozircha statistika uchun qarzlar mavjud emas.")
        return

    top_line = ""
    if stats.top_debtor is not None:
        top_line = (
            f"\n🏆 Eng katta qarz: <b>{safe_html(stats.top_debtor.name)}</b> — "
            f"<b>{format_money(stats.top_debtor.total_amount, settings.currency_label)}</b>"
        )

    await message.answer(
        "📊 <b>Qarz daftari statistikasi</b>\n\n"
        f"👥 Qarzdorlar soni: <b>{stats.debtor_count} ta</b>\n"
        f"🧾 Jami yozuvlar: <b>{stats.entry_count} ta</b>\n"
        f"💰 Umumiy summa: <b>{format_money(stats.total_amount, settings.currency_label)}</b>"
        f"{top_line}",
        reply_markup=main_menu_kb(),
    )


@router.message(Command("new"))
@router.message(F.text == BTN_ADD)
async def start_add_debt(
    message: Message,
    state: FSMContext,
    db: DebtDatabase,
) -> None:
    await state.set_state(AddDebtStates.waiting_name)
    debtors = await db.list_debtors()
    await message.answer(
        "👤 Qarzdor ismini kiriting:",
        reply_markup=cancel_kb(),
    )
    quick_kb = quick_pick_debtor_kb(debtors)
    if quick_kb is not None:
        await message.answer(
            "Yoki mavjud qarzdorlardan birini tanlang:",
            reply_markup=quick_kb,
        )


@router.message(Command("delete"))
@router.message(F.text == BTN_DELETE)
async def start_delete_debtor(
    message: Message,
    state: FSMContext,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    await state.clear()
    debtors = await db.list_debtors()
    if not debtors:
        await message.answer("🗑 O'chirish uchun qarzdorlar mavjud emas.", reply_markup=main_menu_kb())
        return
    await message.answer(
        "🗑 O'chirmoqchi bo'lgan qarzdoringizni tanlang:",
        reply_markup=delete_select_kb(debtors, settings.currency_label, page=0),
    )


@router.message(AddDebtStates.waiting_name)
async def process_debtor_name(message: Message, state: FSMContext) -> None:
    try:
        name = normalize_name(message.text or "")
    except ValueError as exc:
        await message.answer(f"⚠️ {exc}\nQaytadan kiriting:")
        return

    await state.update_data(debtor_name=name)
    await state.set_state(AddDebtStates.waiting_amount)
    await message.answer(
        f"💰 <b>{safe_html(name)}</b> uchun qarz summasini kiriting (masalan: <code>150000</code>):",
        reply_markup=cancel_kb(),
    )


@router.message(AddDebtStates.waiting_amount)
async def process_debt_amount(
    message: Message,
    state: FSMContext,
    settings: Settings,
) -> None:
    try:
        amount = parse_amount(message.text or "")
    except ValueError as exc:
        await message.answer(f"⚠️ {exc}\nQaytadan kiriting:")
        return

    await state.update_data(amount=amount)
    await state.set_state(AddDebtStates.waiting_note)
    await message.answer(
        f"📝 Izoh kiriting (Summa: <b>{format_money(amount, settings.currency_label)}</b>)\n"
        "Yoki <b>⏭ Izohsiz davom etish</b> tugmasini bosing:",
        reply_markup=note_kb(),
    )


@router.message(AddDebtStates.waiting_note)
async def process_debt_note(
    message: Message,
    state: FSMContext,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    raw = (message.text or "").strip()
    if raw == BTN_SKIP_NOTE:
        note = ""
    else:
        try:
            note = normalize_note(raw)
        except ValueError as exc:
            await message.answer(f"⚠️ {exc}\nQaytadan kiriting:")
            return

    data = await state.get_data()
    name = str(data["debtor_name"])
    amount = int(data["amount"])
    await state.clear()

    _, stored_name, new_total = await db.add_debt(name, amount, note)
    note_line = f"\n📝 Izoh: {safe_html(note)}" if note else ""
    await message.answer(
        f"✅ <b>Qarz saqlandi!</b>\n\n"
        f"👤 Qarzdor: <b>{safe_html(stored_name)}</b>\n"
        f"➕ Qo'shildi: <b>{format_money(amount, settings.currency_label)}</b>{note_line}\n"
        f"💰 Jami qarzi: <b>{format_money(new_total, settings.currency_label)}</b>",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data.startswith("list:"))
async def cb_list_page(
    callback: CallbackQuery,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    page = int((callback.data or "list:0").split(":")[1])
    debtors = await db.list_debtors()
    total = sum(d.total_amount for d in debtors)
    text = _render_debtors_overview(len(debtors), total, settings.currency_label)
    kb = debtors_list_kb(debtors, settings.currency_label, page=page) if debtors else None
    if callback.message is not None:
        await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("dellist:"))
async def cb_delete_list_page(
    callback: CallbackQuery,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    page = int((callback.data or "dellist:0").split(":")[1])
    debtors = await db.list_debtors()
    if not debtors:
        if callback.message is not None:
            await callback.message.edit_text("🗑 O'chirish uchun qarzdorlar qolmadi.")
        await callback.answer()
        return

    if callback.message is not None:
        await callback.message.edit_text(
            "🗑 O'chirmoqchi bo'lgan qarzdoringizni tanlang:",
            reply_markup=delete_select_kb(debtors, settings.currency_label, page=page),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("view:"))
async def cb_view_debtor(
    callback: CallbackQuery,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    _, debtor_id_str, page_str = (callback.data or "").split(":")
    debtor_id = int(debtor_id_str)
    page = int(page_str)

    details = await db.get_debtor_details(debtor_id)
    if details is None:
        await callback.answer("Qarzdor topilmadi.", show_alert=True)
        return

    summary, records = details
    text = _render_debtor_detail_text(
        summary.name, summary.total_amount, records, settings.currency_label
    )
    kb = debtor_detail_kb(debtor_id, records, settings.currency_label, page=page)
    if callback.message is not None:
        await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("pick:"))
@router.callback_query(F.data.startswith("addfor:"))
async def cb_pick_debtor_for_add(
    callback: CallbackQuery,
    state: FSMContext,
    db: DebtDatabase,
) -> None:
    debtor_id = int((callback.data or "").split(":")[1])
    details = await db.get_debtor_details(debtor_id)
    if details is None:
        await callback.answer("Qarzdor topilmadi.", show_alert=True)
        return

    summary, _ = details
    await state.update_data(debtor_name=summary.name)
    await state.set_state(AddDebtStates.waiting_amount)
    if callback.message is not None:
        await callback.message.answer(
            f"💰 <b>{safe_html(summary.name)}</b> uchun qo'shiladigan summani kiriting:",
            reply_markup=cancel_kb(),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("askdel:"))
async def cb_ask_delete(
    callback: CallbackQuery,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    _, debtor_id_str, page_str = (callback.data or "").split(":")
    debtor_id = int(debtor_id_str)
    page = int(page_str)

    details = await db.get_debtor_details(debtor_id)
    if details is None:
        await callback.answer("Qarzdor allaqachon o'chirilgan.", show_alert=True)
        return

    summary, _ = details
    if callback.message is not None:
        await callback.message.edit_text(
            f"⚠️ <b>{safe_html(summary.name)}</b> ni butunlay o'chirmoqchimisiz?\n"
            f"Jami qarzi: <b>{format_money(summary.total_amount, settings.currency_label)}</b>\n"
            f"({summary.debt_count} ta yozuv bilan birga o'chiriladi)",
            reply_markup=confirm_delete_kb(debtor_id, page=page),
        )
    await callback.answer()


@router.callback_query(F.data.startswith("confdel:"))
async def cb_confirm_delete(
    callback: CallbackQuery,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    _, debtor_id_str, page_str = (callback.data or "").split(":")
    debtor_id = int(debtor_id_str)
    page = int(page_str)

    deleted_name = await db.delete_debtor(debtor_id)
    if deleted_name is None:
        await callback.answer("Qarzdor topilmadi.", show_alert=True)
        return

    debtors = await db.list_debtors()
    total = sum(d.total_amount for d in debtors)
    overview = _render_debtors_overview(len(debtors), total, settings.currency_label)
    kb = debtors_list_kb(debtors, settings.currency_label, page=page) if debtors else None

    if callback.message is not None:
        await callback.message.edit_text(
            f"🗑 <b>{safe_html(deleted_name)}</b> o'chirildi.\n\n{overview}",
            reply_markup=kb,
        )
    await callback.answer("O'chirildi!")


@router.callback_query(F.data.startswith("delentry:"))
async def cb_delete_entry(
    callback: CallbackQuery,
    db: DebtDatabase,
    settings: Settings,
) -> None:
    _, debt_id_str, page_str = (callback.data or "").split(":")
    debt_id = int(debt_id_str)
    page = int(page_str)

    result = await db.delete_debt_entry(debt_id)
    if result is None:
        await callback.answer("Yozuv topilmadi.", show_alert=True)
        return

    debtor_id, remaining, debtor_name = result
    if remaining == 0:
        debtors = await db.list_debtors()
        total = sum(d.total_amount for d in debtors)
        overview = _render_debtors_overview(len(debtors), total, settings.currency_label)
        kb = debtors_list_kb(debtors, settings.currency_label, page=page) if debtors else None
        if callback.message is not None:
            await callback.message.edit_text(
                f"🗑 <b>{safe_html(debtor_name)}</b> ning oxirgi qarzi o'chirildi.\n\n{overview}",
                reply_markup=kb,
            )
        await callback.answer("Oxirgi qarz o'chirildi.")
        return

    details = await db.get_debtor_details(debtor_id)
    if details is not None and callback.message is not None:
        summary, records = details
        text = _render_debtor_detail_text(
            summary.name, summary.total_amount, records, settings.currency_label
        )
        kb = debtor_detail_kb(debtor_id, records, settings.currency_label, page=page)
        await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer("Qarz yozuvi o'chirildi.")
