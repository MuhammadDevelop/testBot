from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, Update

from bot.security import RateLimiter

security_logger = logging.getLogger("qarz.security")


class AuthManager:
    """Ruxsat etilgan foydalanuvchilar va egasini tasdiqlash holatini boshqaradi."""

    def __init__(
        self,
        env_allowed_ids: frozenset[int],
        paired_owner_id: int | None,
        setup_key: str,
    ) -> None:
        self._allowed_ids: set[int] = set(env_allowed_ids)
        if paired_owner_id is not None:
            self._allowed_ids.add(paired_owner_id)
        self.setup_key = setup_key
        self.rate_limiter = RateLimiter()

    def has_owner(self) -> bool:
        return bool(self._allowed_ids)

    def is_authorized(self, user_id: int) -> bool:
        return user_id in self._allowed_ids

    def authorize_owner(self, user_id: int) -> None:
        self._allowed_ids.add(user_id)
        self.rate_limiter.reset(user_id)


class AuthMiddleware(BaseMiddleware):
    """Ruxsatsiz foydalanuvchilarni barcha handlerlardan oldin to'xtatadi."""

    def __init__(self, auth_manager: AuthManager) -> None:
        self._auth = auth_manager

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        message: Message | None = None
        callback: CallbackQuery | None = None

        if isinstance(event, Update):
            message = event.message
            callback = event.callback_query
        elif isinstance(event, Message):
            message = event
        elif isinstance(event, CallbackQuery):
            callback = event

        user = (
            message.from_user
            if message is not None
            else (callback.from_user if callback is not None else None)
        )
        if user is None:
            return None

        if self._auth.is_authorized(user.id):
            return await handler(event, data)

        # Agar hali birorta ham egasi bog'lanmagan bo'lsa, faqat /auth buyrug'iga ruxsat beramiz.
        if not self._auth.has_owner() and message is not None:
            text = (message.text or "").strip()
            if text.startswith("/auth"):
                return await handler(event, data)

            await message.answer(
                "🔒 Bot himoyalangan rejimda.\n"
                "Ega sifatida ulanish uchun .env faylidagi kalit bilan yuboring:\n"
                "<code>/auth MAXFIY_KALIT</code>"
            )
            return None

        security_logger.warning(
            "Ruxsatsiz kirish urinishi: user_id=%s username=%s",
            user.id,
            user.username,
        )
        if callback is not None:
            await callback.answer("⛔ Ruxsat yo'q.", show_alert=True)
        elif message is not None:
            await message.answer("⛔ Ruxsat yo'q. Bu shaxsiy qarz daftari.")
        return None
