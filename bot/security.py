from __future__ import annotations

import hashlib
import hmac
import html
import re
import time
from dataclasses import dataclass, field

from cryptography.fernet import Fernet

MAX_NAME_LENGTH = 80
MAX_NOTE_LENGTH = 250
MAX_AMOUNT = 1_000_000_000_000

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_SPACE_RE = re.compile(r"\s+")


class DataCipher:
    """Ma'lumotlarni Fernet (AES + HMAC) bilan shifrlaydi va blind-index yaratadi."""

    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)
        self._hmac_key = hashlib.sha256(b"qarz-blind-index-v1:" + key).digest()

    def encrypt_text(self, value: str) -> str:
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt_text(self, token: str) -> str:
        return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")

    def encrypt_amount(self, amount: int) -> str:
        return self.encrypt_text(str(amount))

    def decrypt_amount(self, token: str) -> int:
        return int(self.decrypt_text(token))

    def blind_index(self, name: str) -> str:
        normalized = _SPACE_RE.sub(" ", name.strip()).casefold()
        return hmac.new(
            self._hmac_key, normalized.encode("utf-8"), hashlib.sha256
        ).hexdigest()


@dataclass
class RateLimiter:
    """Noto'g'ri autentifikatsiya urinishlarini cheklaydi (brute-force himoyasi)."""

    max_attempts: int = 5
    lockout_seconds: int = 300
    _failures: dict[int, list[float]] = field(default_factory=dict)
    _locked_until: dict[int, float] = field(default_factory=dict)

    def check_locked(self, user_id: int) -> int:
        """Bloklangan bo'lsa qolgan soniyani qaytaradi, aks holda 0."""
        now = time.monotonic()
        until = self._locked_until.get(user_id, 0.0)
        if until > now:
            return int(until - now) + 1
        if user_id in self._locked_until:
            del self._locked_until[user_id]
        return 0

    def record_failure(self, user_id: int) -> int:
        """Muvaffaqiyatsiz urinishni qayd etadi. Bloklansa qolgan soniyani qaytaradi."""
        now = time.monotonic()
        window_start = now - self.lockout_seconds
        recent = [ts for ts in self._failures.get(user_id, []) if ts >= window_start]
        recent.append(now)
        self._failures[user_id] = recent
        if len(recent) >= self.max_attempts:
            self._locked_until[user_id] = now + self.lockout_seconds
            self._failures.pop(user_id, None)
            return self.lockout_seconds
        return 0

    def reset(self, user_id: int) -> None:
        self._failures.pop(user_id, None)
        self._locked_until.pop(user_id, None)


def verify_secret(provided: str, expected: str) -> bool:
    """Vaqt hujumidan (timing attack) himoyalangan maxfiy kalit tekshiruvi."""
    if not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def normalize_name(raw: str) -> str:
    """Qarzdor ismini tozalaydi va tekshiradi."""
    if _CONTROL_CHARS_RE.search(raw):
        raise ValueError("Ismda ruxsat etilmagan belgilar mavjud.")
    cleaned = _SPACE_RE.sub(" ", raw.strip())
    if not cleaned:
        raise ValueError("Qarzdor ismi bo'sh bo'lishi mumkin emas.")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ValueError(f"Ism juda uzun (maksimum {MAX_NAME_LENGTH} ta belgi).")
    return cleaned


def normalize_note(raw: str) -> str:
    """Izohni tozalaydi va tekshiradi."""
    cleaned_raw = raw.replace("\r", " ").replace("\n", " ")
    if _CONTROL_CHARS_RE.search(cleaned_raw):
        raise ValueError("Izohda ruxsat etilmagan belgilar mavjud.")
    cleaned = _SPACE_RE.sub(" ", cleaned_raw.strip())
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise ValueError(f"Izoh juda uzun (maksimum {MAX_NOTE_LENGTH} ta belgi).")
    return cleaned


_CURRENCY_SUFFIX_RE = re.compile(r"(?:so['’`]?m|som|sum|сўм|сум)\s*$", re.IGNORECASE)


def parse_amount(raw: str) -> int:
    """Summani xavfsiz butun songa aylantiradi (50 000, 50.000 so'm va h.k.)."""
    stripped = _CURRENCY_SUFFIX_RE.sub("", raw.strip()).strip()
    cleaned = (
        stripped.replace(" ", "")
        .replace("_", "")
        .replace(",", "")
        .replace(".", "")
    )
    if not cleaned.isdigit():
        raise ValueError(
            "Iltimos, faqat raqam bilan yozing (masalan: 50000 yoki 150 000)."
        )
    amount = int(cleaned)
    if amount <= 0:
        raise ValueError("Summa 0 dan katta bo'lishi kerak.")
    if amount > MAX_AMOUNT:
        raise ValueError(f"Summa juda katta (maksimum {MAX_AMOUNT:,}).")
    return amount


def safe_html(text: str) -> str:
    """Telegram HTML xabarlari uchun matnni xavfsizlashtiradi."""
    return html.escape(text, quote=True)


def format_money(amount: int, currency: str = "so'm") -> str:
    """Summani o'qishga qulay ko'rinishda formatlaydi."""
    formatted = f"{amount:,}".replace(",", " ")
    return f"{formatted} {currency}"
