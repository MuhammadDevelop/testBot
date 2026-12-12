from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlparse

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramConflictError
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import Settings, load_settings
from bot.database import DebtStore, create_database
from bot.handlers import router
from bot.health import start_health_server, stop_health_server
from bot.middleware import AuthManager, AuthMiddleware
from bot.security import DataCipher


class _SecretRedactingFilter(logging.Filter):
    """Bot tokeni va database paroli log fayllarga tushib qolishini oldini oladi."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__()
        self._secrets = [s for s in secrets if s and len(s) > 3]

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            if secret in text:
                text = text.replace(secret, "[REDACTED]")
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self._redact(record.msg)
        if record.args:
            redacted = []
            for arg in record.args if isinstance(record.args, tuple) else (record.args,):
                redacted.append(self._redact(arg) if isinstance(arg, str) else arg)
            record.args = tuple(redacted)
        return True


def _collect_secrets(settings: Settings) -> list[str]:
    secrets = [settings.bot_token]
    if settings.database_url:
        secrets.append(settings.database_url)
        parsed = urlparse(settings.database_url)
        if parsed.password:
            secrets.append(parsed.password)
    return secrets


def _setup_logging(secrets: list[str]) -> None:
    log_dir = Path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)

    secret_filter = _SecretRedactingFilter(secrets)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.addFilter(secret_filter)

    app_handler = RotatingFileHandler(
        log_dir / "bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    app_handler.setFormatter(formatter)
    app_handler.addFilter(secret_filter)

    security_handler = RotatingFileHandler(
        log_dir / "security.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    security_handler.setFormatter(formatter)
    security_handler.addFilter(secret_filter)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(console_handler)
    root_logger.addHandler(app_handler)

    sec_logger = logging.getLogger("qarz.security")
    sec_logger.addHandler(security_handler)


async def _start_polling_resilient(
    dp: Dispatcher,
    bot: Bot,
    *,
    db: DebtStore,
    settings: Settings,
) -> None:
    """Render'da qayta deploy paytidagi qisqa Conflict xatolarida qayta urinadi."""
    logger = logging.getLogger("qarz.polling")
    max_attempts = 5
    for attempt in range(1, max_attempts + 1):
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            await dp.start_polling(
                bot,
                db=db,
                settings=settings,
            )
            return
        except TelegramConflictError:
            if attempt == max_attempts:
                raise
            logger.warning(
                "TelegramConflictError (urinish %s/%s). Eski nusxa to'xtashini kutmoqdamiz...",
                attempt,
                max_attempts,
            )
            await asyncio.sleep(3)


async def main() -> None:
    settings = load_settings(Path(".env"))
    _setup_logging(_collect_secrets(settings))

    health_runner = None
    if settings.port is not None:
        health_runner = await start_health_server(settings.port)

    cipher = DataCipher(settings.data_encryption_key)
    db = create_database(settings, cipher)
    await db.connect()

    auth_manager = AuthManager(env_allowed_ids=settings.allowed_user_ids)

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())
    dp.update.outer_middleware(AuthMiddleware(auth_manager))
    dp.include_router(router)

    try:
        await _start_polling_resilient(
            dp,
            bot,
            db=db,
            settings=settings,
        )
    finally:
        await stop_health_server(health_runner)
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
