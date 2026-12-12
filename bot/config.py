from __future__ import annotations

import logging
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import load_dotenv

_TOKEN_PATTERN = re.compile(r"^\d+:[A-Za-z0-9_-]{20,}$")
_logger = logging.getLogger("qarz.config")


@dataclass(frozen=True, slots=True)
class Settings:
    """Ilova konfiguratsiyasi."""

    bot_token: str
    database_url: str
    allowed_user_ids: frozenset[int]
    data_encryption_key: bytes
    owner_setup_key: str
    db_path: Path
    currency_label: str
    env_path: Path
    port: int | None
    is_render: bool


def _upsert_env_var(env_path: Path, key: str, value: str) -> None:
    """Kalitni .env fayliga xavfsiz tarzda yozadi yoki yangiladi."""
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    prefix = f"{key}="
    updated = False
    new_lines: list[str] = []
    for line in lines:
        if line.startswith(prefix):
            new_lines.append(f"{key}={value}")
            updated = True
        else:
            new_lines.append(line)

    if not updated:
        new_lines.append(f"{key}={value}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    try:
        os.chmod(env_path, 0o600)
    except OSError:
        pass


def _parse_allowed_ids(raw: str) -> frozenset[int]:
    if not raw.strip():
        return frozenset()
    result: set[int] = set()
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            user_id = int(cleaned)
        except ValueError as exc:
            raise ValueError(
                f"ALLOWED_USER_IDS noto'g'ri formatda: {cleaned!r} (butun son bo'lishi kerak)"
            ) from exc
        if user_id <= 0:
            raise ValueError(f"ALLOWED_USER_IDS musbat son bo'lishi kerak: {user_id}")
        result.add(user_id)
    return frozenset(result)


def _parse_port(raw: str) -> int | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        port = int(cleaned)
    except ValueError as exc:
        raise ValueError(f"PORT noto'g'ri formatda: {cleaned!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"PORT 1..65535 oralig'ida bo'lishi kerak: {port}")
    return port


def load_settings(env_path: Path | str = ".env") -> Settings:
    """Konfiguratsiyani .env yoki muhit o'zgaruvchilaridan (Render) yuklaydi."""
    env_file = Path(env_path)
    if env_file.exists():
        load_dotenv(dotenv_path=env_file, override=False)

    is_render = bool(os.getenv("RENDER", "").strip())
    port = _parse_port(os.getenv("PORT", ""))

    bot_token = os.getenv("BOT_TOKEN", "").strip()
    if not bot_token or not _TOKEN_PATTERN.match(bot_token):
        raise ValueError("BOT_TOKEN topilmadi yoki noto'g'ri formatda.")

    database_url = os.getenv("DATABASE_URL", "").strip()
    if database_url and not database_url.startswith(("postgres://", "postgresql://")):
        raise ValueError(
            "DATABASE_URL 'postgresql://' yoki 'postgres://' bilan boshlanishi kerak."
        )

    allowed_user_ids = _parse_allowed_ids(os.getenv("ALLOWED_USER_IDS", ""))

    enc_key_str = os.getenv("DATA_ENCRYPTION_KEY", "").strip()
    if not enc_key_str:
        enc_key_str = Fernet.generate_key().decode("ascii")
        if env_file.exists() and not is_render:
            _upsert_env_var(env_file, "DATA_ENCRYPTION_KEY", enc_key_str)
        else:
            _logger.warning(
                "DATA_ENCRYPTION_KEY muhit o'zgaruvchisida berilmagan; vaqtinchalik kalit yaratildi."
            )
        os.environ["DATA_ENCRYPTION_KEY"] = enc_key_str

    enc_key_bytes = enc_key_str.encode("ascii")
    Fernet(enc_key_bytes)

    setup_key = os.getenv("OWNER_SETUP_KEY", "").strip()
    if not setup_key and not allowed_user_ids:
        setup_key = secrets.token_urlsafe(18)
        if env_file.exists() and not is_render:
            _upsert_env_var(env_file, "OWNER_SETUP_KEY", setup_key)
        os.environ["OWNER_SETUP_KEY"] = setup_key

    db_path = Path(os.getenv("DB_PATH", "data/qarz.db").strip() or "data/qarz.db")
    currency_label = os.getenv("CURRENCY_LABEL", "so'm").strip() or "so'm"

    return Settings(
        bot_token=bot_token,
        database_url=database_url,
        allowed_user_ids=allowed_user_ids,
        data_encryption_key=enc_key_bytes,
        owner_setup_key=setup_key,
        db_path=db_path,
        currency_label=currency_label,
        env_path=env_file,
        port=port,
        is_render=is_render,
    )
