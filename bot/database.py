from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Protocol
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import aiosqlite
import asyncpg

from bot.config import Settings
from bot.security import DataCipher

_logger = logging.getLogger("qarz.database")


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


class DebtStore(Protocol):
    """SQLite va PostgreSQL bazalari uchun umumiy interfeys."""

    async def connect(self) -> None: ...
    async def close(self) -> None: ...
    async def add_debt(
        self, owner_id: int, name: str, amount: int, note: str = ""
    ) -> tuple[int, str, int]: ...
    async def list_debtors(self, owner_id: int) -> list[DebtorSummary]: ...
    async def get_debtor_details(
        self, owner_id: int, debtor_id: int
    ) -> tuple[DebtorSummary, list[DebtRecord]] | None: ...
    async def delete_debtor(self, owner_id: int, debtor_id: int) -> str | None: ...
    async def delete_debt_entry(
        self, owner_id: int, debt_id: int
    ) -> tuple[int, int, str] | None: ...
    async def get_stats(self, owner_id: int) -> StatsSummary: ...


def _utc_now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")


def prepare_postgres_dsn(raw_dsn: str) -> tuple[str, str | None]:
    """Neon/libpq URL parametrlarini asyncpg uchun xavfsiz ko'rinishga keltiradi."""
    normalized = (
        "postgresql://" + raw_dsn[len("postgres://") :]
        if raw_dsn.startswith("postgres://")
        else raw_dsn
    )
    parsed = urlparse(normalized)
    query_params = parse_qs(parsed.query, keep_blank_values=True)

    sslmode = (query_params.pop("sslmode", [""])[0] or "").strip().lower()
    # channel_binding libpq parametri bo'lib, asyncpg DSN parserida xatolik berishi mumkin.
    query_params.pop("channel_binding", None)

    clean_query = urlencode(query_params, doseq=True)
    clean_dsn = urlunparse(parsed._replace(query=clean_query))

    hostname = (parsed.hostname or "").lower()
    if sslmode == "disable":
        ssl_arg: str | None = None
    elif sslmode in {"require", "verify-ca", "verify-full", "prefer"} or hostname.endswith(
        ".neon.tech"
    ):
        ssl_arg = "require"
    else:
        ssl_arg = None

    return clean_dsn, ssl_arg


def _group_debtor_rows(
    rows: Iterable[Any], cipher: DataCipher
) -> list[DebtorSummary]:
    grouped: dict[int, dict[str, object]] = {}
    for row in rows:
        debtor_id = int(row["id"])
        entry = grouped.get(debtor_id)
        if entry is None:
            entry = {
                "name": cipher.decrypt_text(str(row["name_enc"])),
                "updated_at": str(row["updated_at"]),
                "total": 0,
                "count": 0,
            }
            grouped[debtor_id] = entry

        if row["amount_enc"] is not None:
            entry["total"] = int(entry["total"]) + cipher.decrypt_amount(
                str(row["amount_enc"])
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


def _build_debtor_details(
    debtor_row: Any, debt_rows: Iterable[Any], cipher: DataCipher
) -> tuple[DebtorSummary, list[DebtRecord]]:
    debtor_id = int(debtor_row["id"])
    name = cipher.decrypt_text(str(debtor_row["name_enc"]))
    updated_at = str(debtor_row["updated_at"])

    records: list[DebtRecord] = []
    total = 0
    for row in debt_rows:
        amount = cipher.decrypt_amount(str(row["amount_enc"]))
        note = cipher.decrypt_text(str(row["note_enc"]))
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


def _compute_stats(debtors: list[DebtorSummary]) -> StatsSummary:
    if not debtors:
        return StatsSummary(
            debtor_count=0, entry_count=0, total_amount=0, top_debtor=None
        )
    return StatsSummary(
        debtor_count=len(debtors),
        entry_count=sum(d.debt_count for d in debtors),
        total_amount=sum(d.total_amount for d in debtors),
        top_debtor=max(debtors, key=lambda d: d.total_amount),
    )


class DebtDatabase:
    """Tezkor asinxron SQLite (WAL) va har bir foydalanuvchi uchun shifrlangan baza."""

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
            """
        )

        async with self._conn.execute("PRAGMA table_info(debtors)") as cursor:
            columns = {row["name"] for row in await cursor.fetchall()}
        if columns and "owner_id" not in columns:
            await self._conn.executescript(
                """
                DROP TABLE IF EXISTS debts;
                DROP TABLE IF EXISTS debtors;
                """
            )

        await self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS debtors (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                name_hash TEXT NOT NULL,
                name_enc TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(owner_id, name_hash)
            );

            CREATE TABLE IF NOT EXISTS debts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                debtor_id INTEGER NOT NULL REFERENCES debtors(id) ON DELETE CASCADE,
                amount_enc TEXT NOT NULL,
                note_enc TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_debtors_owner_id ON debtors(owner_id);
            CREATE INDEX IF NOT EXISTS idx_debts_debtor_id ON debts(debtor_id);
            """
        )
        await self._conn.commit()
        _logger.info("SQLite bazasiga ulandi: %s", self._db_path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def _db(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Ma'lumotlar bazasi ulanmagan.")
        return self._conn

    async def add_debt(
        self, owner_id: int, name: str, amount: int, note: str = ""
    ) -> tuple[int, str, int]:
        now = _utc_now_str()
        name_hash = self._cipher.blind_index(name)
        name_enc = self._cipher.encrypt_text(name)
        amount_enc = self._cipher.encrypt_amount(amount)
        note_enc = self._cipher.encrypt_text(note)

        async with self._write_lock:
            async with self._db.execute(
                "SELECT id, name_enc FROM debtors WHERE owner_id = ? AND name_hash = ?",
                (owner_id, name_hash),
            ) as cursor:
                row = await cursor.fetchone()

            if row is None:
                cursor = await self._db.execute(
                    """
                    INSERT INTO debtors (owner_id, name_hash, name_enc, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (owner_id, name_hash, name_enc, now, now),
                )
                debtor_id = cursor.lastrowid
                assert debtor_id is not None
                stored_name = name
            else:
                debtor_id = int(row["id"])
                stored_name = self._cipher.decrypt_text(row["name_enc"])
                await self._db.execute(
                    "UPDATE debtors SET updated_at = ? WHERE id = ? AND owner_id = ?",
                    (now, debtor_id, owner_id),
                )

            await self._db.execute(
                """
                INSERT INTO debts (debtor_id, amount_enc, note_enc, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (debtor_id, amount_enc, note_enc, now),
            )
            await self._db.commit()

        details = await self.get_debtor_details(owner_id, debtor_id)
        new_total = details[0].total_amount if details else amount
        return debtor_id, stored_name, new_total

    async def list_debtors(self, owner_id: int) -> list[DebtorSummary]:
        async with self._db.execute(
            """
            SELECT d.id, d.name_enc, d.updated_at, b.amount_enc
            FROM debtors d
            LEFT JOIN debts b ON b.debtor_id = d.id
            WHERE d.owner_id = ?
            ORDER BY d.updated_at DESC, d.id DESC
            """,
            (owner_id,),
        ) as cursor:
            rows = await cursor.fetchall()
        return _group_debtor_rows(rows, self._cipher)

    async def get_debtor_details(
        self, owner_id: int, debtor_id: int
    ) -> tuple[DebtorSummary, list[DebtRecord]] | None:
        async with self._db.execute(
            "SELECT id, name_enc, updated_at FROM debtors WHERE id = ? AND owner_id = ?",
            (debtor_id, owner_id),
        ) as cursor:
            debtor_row = await cursor.fetchone()
        if debtor_row is None:
            return None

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

        return _build_debtor_details(debtor_row, debt_rows, self._cipher)

    async def delete_debtor(self, owner_id: int, debtor_id: int) -> str | None:
        async with self._write_lock:
            async with self._db.execute(
                "SELECT name_enc FROM debtors WHERE id = ? AND owner_id = ?",
                (debtor_id, owner_id),
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                return None

            name = self._cipher.decrypt_text(row["name_enc"])
            await self._db.execute(
                "DELETE FROM debtors WHERE id = ? AND owner_id = ?",
                (debtor_id, owner_id),
            )
            await self._db.commit()
            return name

    async def delete_debt_entry(
        self, owner_id: int, debt_id: int
    ) -> tuple[int, int, str] | None:
        async with self._write_lock:
            async with self._db.execute(
                """
                SELECT b.debtor_id, d.name_enc
                FROM debts b
                JOIN debtors d ON d.id = b.debtor_id
                WHERE b.id = ? AND d.owner_id = ?
                """,
                (debt_id, owner_id),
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
                await self._db.execute(
                    "DELETE FROM debtors WHERE id = ? AND owner_id = ?",
                    (debtor_id, owner_id),
                )
            else:
                await self._db.execute(
                    "UPDATE debtors SET updated_at = ? WHERE id = ? AND owner_id = ?",
                    (_utc_now_str(), debtor_id, owner_id),
                )

            await self._db.commit()
            return debtor_id, remaining, debtor_name

    async def get_stats(self, owner_id: int) -> StatsSummary:
        return _compute_stats(await self.list_debtors(owner_id))


class PostgresDebtDatabase:
    """Neon / PostgreSQL (asyncpg) doimiy, tezkor va shifrlangan ma'lumotlar bazasi."""

    def __init__(self, database_url: str, cipher: DataCipher) -> None:
        self._raw_url = database_url
        self._cipher = cipher
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        clean_dsn, ssl_arg = prepare_postgres_dsn(self._raw_url)
        self._pool = await asyncpg.create_pool(
            dsn=clean_dsn,
            ssl=ssl_arg,
            min_size=0,
            max_size=5,
            timeout=15,
            command_timeout=15,
            max_inactive_connection_lifetime=60.0,
            # Neon -pooler (PgBouncer) bilan prepared statement xatolarining oldini oladi.
            statement_cache_size=0,
        )

        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS debtors (
                    id BIGSERIAL PRIMARY KEY,
                    owner_id BIGINT NOT NULL,
                    name_hash TEXT NOT NULL,
                    name_enc TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (owner_id, name_hash)
                );

                CREATE TABLE IF NOT EXISTS debts (
                    id BIGSERIAL PRIMARY KEY,
                    debtor_id BIGINT NOT NULL REFERENCES debtors(id) ON DELETE CASCADE,
                    amount_enc TEXT NOT NULL,
                    note_enc TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_debtors_owner_id ON debtors(owner_id);
                CREATE INDEX IF NOT EXISTS idx_debts_debtor_id ON debts(debtor_id);
                """
            )
        _logger.info("Neon PostgreSQL bazasiga muvaffaqiyatli ulandi.")

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @property
    def _db_pool(self) -> asyncpg.Pool:
        if self._pool is None:
            raise RuntimeError("PostgreSQL ulanish hovuzi ishga tushmagan.")
        return self._pool

    async def add_debt(
        self, owner_id: int, name: str, amount: int, note: str = ""
    ) -> tuple[int, str, int]:
        now = _utc_now_str()
        name_hash = self._cipher.blind_index(name)
        name_enc = self._cipher.encrypt_text(name)
        amount_enc = self._cipher.encrypt_amount(amount)
        note_enc = self._cipher.encrypt_text(note)

        async with self._db_pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    INSERT INTO debtors (owner_id, name_hash, name_enc, created_at, updated_at)
                    VALUES ($1, $2, $3, $4, $4)
                    ON CONFLICT (owner_id, name_hash)
                    DO UPDATE SET updated_at = EXCLUDED.updated_at
                    RETURNING id, name_enc
                    """,
                    owner_id,
                    name_hash,
                    name_enc,
                    now,
                )
                assert row is not None
                debtor_id = int(row["id"])
                stored_name = self._cipher.decrypt_text(str(row["name_enc"]))

                await conn.execute(
                    """
                    INSERT INTO debts (debtor_id, amount_enc, note_enc, created_at)
                    VALUES ($1, $2, $3, $4)
                    """,
                    debtor_id,
                    amount_enc,
                    note_enc,
                    now,
                )
                amount_rows = await conn.fetch(
                    "SELECT amount_enc FROM debts WHERE debtor_id = $1",
                    debtor_id,
                )

        new_total = sum(
            self._cipher.decrypt_amount(str(r["amount_enc"])) for r in amount_rows
        )
        return debtor_id, stored_name, new_total

    async def list_debtors(self, owner_id: int) -> list[DebtorSummary]:
        async with self._db_pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT d.id, d.name_enc, d.updated_at, b.amount_enc
                FROM debtors d
                LEFT JOIN debts b ON b.debtor_id = d.id
                WHERE d.owner_id = $1
                ORDER BY d.updated_at DESC, d.id DESC
                """,
                owner_id,
            )
        return _group_debtor_rows(rows, self._cipher)

    async def get_debtor_details(
        self, owner_id: int, debtor_id: int
    ) -> tuple[DebtorSummary, list[DebtRecord]] | None:
        async with self._db_pool.acquire() as conn:
            debtor_row = await conn.fetchrow(
                "SELECT id, name_enc, updated_at FROM debtors WHERE id = $1 AND owner_id = $2",
                debtor_id,
                owner_id,
            )
            if debtor_row is None:
                return None

            debt_rows = await conn.fetch(
                """
                SELECT id, debtor_id, amount_enc, note_enc, created_at
                FROM debts
                WHERE debtor_id = $1
                ORDER BY id DESC
                """,
                debtor_id,
            )

        return _build_debtor_details(debtor_row, debt_rows, self._cipher)

    async def delete_debtor(self, owner_id: int, debtor_id: int) -> str | None:
        async with self._db_pool.acquire() as conn:
            row = await conn.fetchrow(
                "DELETE FROM debtors WHERE id = $1 AND owner_id = $2 RETURNING name_enc",
                debtor_id,
                owner_id,
            )
        if row is None:
            return None
        return self._cipher.decrypt_text(str(row["name_enc"]))

    async def delete_debt_entry(
        self, owner_id: int, debt_id: int
    ) -> tuple[int, int, str] | None:
        async with self._db_pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    """
                    DELETE FROM debts b
                    USING debtors d
                    WHERE b.id = $1 AND b.debtor_id = d.id AND d.owner_id = $2
                    RETURNING b.debtor_id, d.name_enc
                    """,
                    debt_id,
                    owner_id,
                )
                if row is None:
                    return None

                debtor_id = int(row["debtor_id"])
                debtor_name = self._cipher.decrypt_text(str(row["name_enc"]))
                remaining = int(
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM debts WHERE debtor_id = $1",
                        debtor_id,
                    )
                    or 0
                )

                if remaining == 0:
                    await conn.execute(
                        "DELETE FROM debtors WHERE id = $1 AND owner_id = $2",
                        debtor_id,
                        owner_id,
                    )
                else:
                    await conn.execute(
                        "UPDATE debtors SET updated_at = $1 WHERE id = $2 AND owner_id = $3",
                        _utc_now_str(),
                        debtor_id,
                        owner_id,
                    )

        return debtor_id, remaining, debtor_name

    async def get_stats(self, owner_id: int) -> StatsSummary:
        return _compute_stats(await self.list_debtors(owner_id))


def create_database(settings: Settings, cipher: DataCipher) -> DebtStore:
    """DATABASE_URL berilgan bo'lsa Neon PostgreSQL, aks holda SQLite qaytaradi."""
    if settings.database_url:
        return PostgresDebtDatabase(settings.database_url, cipher)
    return DebtDatabase(settings.db_path, cipher)
