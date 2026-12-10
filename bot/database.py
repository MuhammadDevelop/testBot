from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

from bot.security import DataCipher


@dataclass(frozen=True, slots=True)
class DebtRecord:
    """Alohida qarz yozuvi."""

    id: int
    debtor_id: int
    amount: int
    note: str
    created_at: str


@dataclass(frozen=True, slots=True)
class DebtorSummary:
    """Qarzdor va uning umumiy qarzi."""

    id: int
    name: str
    total_amount: int
    debt_count: int
    updated_at: str


@dataclass(frozen=True, slots=True)
class StatsSummary:
    """Umumiy qarz daftari statistikasi."""

    debtor_count: int
    entry_count: int
    total_amount: int
    top_debtor: DebtorSummary | None


def _utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


class DebtDatabase:
    """Tezkor asinxron SQLite (WAL) va shifrlangan qarz daftari bazasi."""

    def __init__(self, db_path: Path, cipher: DataCipher) -> None:
        self._db_path = db_path
        self._cipher = cipher
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    async def connect(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._db_path)
        self._conn.row_factory = aiosqlite.Row

        await self._conn.executescript(
            """
            PRAGMA journal_mode = WAL;
            PRAGMA synchronous = NORMAL;
            PRAGMA foreign_keys = ON;
            PRAGMA temp_store = MEMORY;
            PRAGMA cache_size = -16000;

            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS debtors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name_hash TEXT NOT NULL UNIQUE,
                name_enc TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS debts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                debtor_id INTEGER NOT NULL REFERENCES debtors(id) ON DELETE CASCADE,
                amount_enc TEXT NOT NULL,
                note_enc TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_debts_debtor_id ON debts(debtor_id);
            """
        )
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def _db(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Ma'lumotlar bazasi ulanmagan.")
        return self._conn

    async def get_paired_owner_id(self) -> int | None:
        async with self._db.execute(
            "SELECT value FROM app_meta WHERE key = 'paired_owner_id'"
        ) as cursor:
            row = await cursor.fetchone()
        if row is None:
            return None
        return int(self._cipher.decrypt_text(row["value"]))

    async def set_paired_owner_id(self, user_id: int) -> None:
        encrypted = self._cipher.encrypt_text(str(user_id))
        async with self._write_lock:
            await self._db.execute(
                """
                INSERT INTO app_meta (key, value) VALUES ('paired_owner_id', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (encrypted,),
            )
            await self._db.commit()

    async def add_debt(self, name: str, amount: int, note: str = "") -> tuple[int, str, int]:
        """Qarz qo'shadi va (debtor_id, debtor_name, new_total) qaytaradi."""
        now = _utc_now_str()
        name_hash = self._cipher.blind_index(name)
        name_enc = self._cipher.encrypt_text(name)
        amount_enc = self._cipher.encrypt_amount(amount)
        note_enc = self._cipher.encrypt_text(note)

        async with self._write_lock:
            async with self._db.execute(
                "SELECT id, name_enc FROM debtors WHERE name_hash = ?", (name_hash,)
            ) as cursor:
                row = await cursor.fetchone()

            if row is None:
                cursor = await self._db.execute(
                    """
                    INSERT INTO debtors (name_hash, name_enc, created_at, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (name_hash, name_enc, now, now),
                )
                debtor_id = cursor.lastrowid
                assert debtor_id is not None
                stored_name = name
            else:
                debtor_id = int(row["id"])
                stored_name = self._cipher.decrypt_text(row["name_enc"])
                await self._db.execute(
                    "UPDATE debtors SET updated_at = ? WHERE id = ?",
                    (now, debtor_id),
                )

            await self._db.execute(
                """
                INSERT INTO debts (debtor_id, amount_enc, note_enc, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (debtor_id, amount_enc, note_enc, now),
            )
            await self._db.commit()

        details = await self.get_debtor_details(debtor_id)
        new_total = details[0].total_amount if details else amount
        return debtor_id, stored_name, new_total

    async def list_debtors(self) -> list[DebtorSummary]:
        """Barcha qarzdorlarni bitta so'rov bilan oladi va deshifrlaydi."""
        async with self._db.execute(
            """
            SELECT d.id, d.name_enc, d.updated_at, b.amount_enc
            FROM debtors d
            LEFT JOIN debts b ON b.debtor_id = d.id
            ORDER BY d.updated_at DESC, d.id DESC
            """
        ) as cursor:
            rows = await cursor.fetchall()

        grouped: dict[int, dict[str, object]] = {}
        for row in rows:
            debtor_id = int(row["id"])
            entry = grouped.get(debtor_id)
            if entry is None:
                entry = {
                    "name": self._cipher.decrypt_text(row["name_enc"]),
                    "updated_at": str(row["updated_at"]),
                    "total": 0,
                    "count": 0,
                }
                grouped[debtor_id] = entry

            if row["amount_enc"] is not None:
                entry["total"] = int(entry["total"]) + self._cipher.decrypt_amount(
                    row["amount_enc"]
                )
                entry["count"] = int(entry["count"]) + 1

        return [
            DebtorSummary(
                id=debtor_id,
                name=str(data["name"]),
                total_amount=int(data["total"]),
                debt_count=int(data["count"]),
                updated_at=str(data["updated_at"]),
            )
            for debtor_id, data in grouped.items()
        ]

    async def get_debtor_details(
        self, debtor_id: int
    ) -> tuple[DebtorSummary, list[DebtRecord]] | None:
        async with self._db.execute(
            "SELECT id, name_enc, updated_at FROM debtors WHERE id = ?", (debtor_id,)
        ) as cursor:
            debtor_row = await cursor.fetchone()

        if debtor_row is None:
            return None

        name = self._cipher.decrypt_text(debtor_row["name_enc"])
        updated_at = str(debtor_row["updated_at"])

        async with self._db.execute(
            """
            SELECT id, debtor_id, amount_enc, note_enc, created_at
            FROM debts
            WHERE debtor_id = ?
            ORDER BY id DESC
            """,
            (debtor_id,),
        ) as cursor:
            debt_rows = await cursor.fetchall()

        records: list[DebtRecord] = []
        total = 0
        for row in debt_rows:
            amount = self._cipher.decrypt_amount(row["amount_enc"])
            note = self._cipher.decrypt_text(row["note_enc"])
            total += amount
            records.append(
                DebtRecord(
                    id=int(row["id"]),
                    debtor_id=debtor_id,
                    amount=amount,
                    note=note,
                    created_at=str(row["created_at"]),
                )
            )

        summary = DebtorSummary(
            id=debtor_id,
            name=name,
            total_amount=total,
            debt_count=len(records),
            updated_at=updated_at,
        )
        return summary, records

    async def delete_debtor(self, debtor_id: int) -> str | None:
        """Qarzdor va uning barcha qarz yozuvlarini o'chiradi."""
        async with self._write_lock:
            async with self._db.execute(
                "SELECT name_enc FROM debtors WHERE id = ?", (debtor_id,)
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return None

            name = self._cipher.decrypt_text(row["name_enc"])
            await self._db.execute("DELETE FROM debtors WHERE id = ?", (debtor_id,))
            await self._db.commit()
            return name

    async def delete_debt_entry(self, debt_id: int) -> tuple[int, int, str] | None:
        """Bitta qarz yozuvini o'chiradi. Oxirgisi bo'lsa qarzdorni ham o'chiradi."""
        async with self._write_lock:
            async with self._db.execute(
                """
                SELECT b.debtor_id, d.name_enc
                FROM debts b
                JOIN debtors d ON d.id = b.debtor_id
                WHERE b.id = ?
                """,
                (debt_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return None

            debtor_id = int(row["debtor_id"])
            debtor_name = self._cipher.decrypt_text(row["name_enc"])
            await self._db.execute("DELETE FROM debts WHERE id = ?", (debt_id,))

            async with self._db.execute(
                "SELECT COUNT(*) AS cnt FROM debts WHERE debtor_id = ?", (debtor_id,)
            ) as cursor:
                cnt_row = await cursor.fetchone()
            remaining = int(cnt_row["cnt"]) if cnt_row is not None else 0

            if remaining == 0:
                await self._db.execute("DELETE FROM debtors WHERE id = ?", (debtor_id,))
            else:
                await self._db.execute(
                    "UPDATE debtors SET updated_at = ? WHERE id = ?",
                    (_utc_now_str(), debtor_id),
                )

            await self._db.commit()
            return debtor_id, remaining, debtor_name

    async def get_stats(self) -> StatsSummary:
        debtors = await self.list_debtors()
        if not debtors:
            return StatsSummary(debtor_count=0, entry_count=0, total_amount=0, top_debtor=None)

        total_amount = sum(d.total_amount for d in debtors)
        entry_count = sum(d.debt_count for d in debtors)
        top_debtor = max(debtors, key=lambda d: d.total_amount)
        return StatsSummary(
            debtor_count=len(debtors),
            entry_count=entry_count,
            total_amount=total_amount,
            top_debtor=top_debtor,
        )
