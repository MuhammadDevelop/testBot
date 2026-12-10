from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramConflictError
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import load_settings
from bot.database import DebtDatabase
from bot.handlers import router
from bot.health import start_health_server, stop_health_server
from bot.middleware import AuthManager, AuthMiddleware
from bot.security import DataCipher


class _TokenRedactingFilter(logging.Filter):
    """Bot tokeni log fayllarga tushib qolishini oldini oladi."""

    def __init__(self, token: str) -> None:
        super().__init__()
        self._token = token

    def filter(self, record: logging.LogRecord) -> bool:
        if self._token and isinstance(record.msg, str) and self._token in record.msg:
            record.msg = record.msg.replace(self._token, "[REDACTED_TOKEN]")
        if record.args:
            redacted = []
            for arg in record.args if isinstance(record.args, tuple) else (record.args,):
                if isinstance(arg, str) and self._token in arg:
                    redacted.append(arg.replace(self._token, "[REDACTED_TOKEN]"))
                else:
                    redacted.append(arg)
            record.args = tuple(redacted)
        return True


def _setup_logging(bot_token: str) -> None:
    log_dir = Path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)

    token_filter = _TokenRedactingFilter(bot_token)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.addFilter(token_filter)

    app_handler = RotatingFileHandler(
        log_dir / "bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    app_handler.setFormatter(formatter)
    app_handler.addFilter(token_filter)

    security_handler = RotatingFileHandler(
        log_dir / "security.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
    )
    security_handler.setFormatter(formatter)
    security_handler.addFilter(token_filter)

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
    db: DebtDatabase,
    settings,
    auth_manager: AuthManager,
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
                auth_manager=auth_manager,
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
    _setup_logging(settings.bot_token)

    health_runner = None
    if settings.port is not None:
        health_runner = await start_health_server(settings.port)

    cipher = DataCipher(settings.data_encryption_key)
    db = DebtDatabase(settings.db_path, cipher)
    await db.connect()

    paired_owner_id = await db.get_paired_owner_id()
    auth_manager = AuthManager(
        env_allowed_ids=settings.allowed_user_ids,
        paired_owner_id=paired_owner_id,
        setup_key=settings.owner_setup_key,
    )

    if not auth_manager.has_owner():
        logging.getLogger("qarz.startup").info(
            "Egasi hali biriktirilmagan. Botda /auth %s buyrug'ini yuboring.",
            settings.owner_setup_key,
        )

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
            auth_manager=auth_manager,
        )
    finally:
        await stop_health_server(health_runner)
        await db.close()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
