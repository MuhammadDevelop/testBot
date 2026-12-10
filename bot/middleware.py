from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject, Update

security_logger = logging.getLogger("qarz.security")


class AuthManager:
    """Agar ALLOWED_USER_IDS berilgan bo'lsa, faqat o'sha ID'larga ruxsat beradi."""

    def __init__(self, env_allowed_ids: frozenset[int]) -> None:
        self._allowed_ids: frozenset[int] = env_allowed_ids

    def is_restricted(self) -> bool:
        return bool(self._allowed_ids)

    def is_authorized(self, user_id: int) -> bool:
        if not self._allowed_ids:
            return True
        return user_id in self._allowed_ids


class AuthMiddleware(BaseMiddleware):
    """Ruxsatsiz foydalanuvchilarni bloklaydi (agar ALLOWED_USER_IDS belgilangan bo'lsa)."""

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
