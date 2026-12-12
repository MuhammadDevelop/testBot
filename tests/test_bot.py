from __future__ import annotations

import socket
import sqlite3
from pathlib import Path

import aiohttp
import pytest
from cryptography.fernet import Fernet

from bot.config import load_settings
from bot.database import (
    DebtDatabase,
    PostgresDebtDatabase,
    create_database,
    prepare_postgres_dsn,
)
from bot.health import start_health_server, stop_health_server
from bot.security import (
    DataCipher,
    RateLimiter,
    normalize_name,
    normalize_note,
    parse_amount,
    safe_html,
    verify_secret,
)


def test_cipher_encrypts_and_blind_indexes() -> None:
    key = Fernet.generate_key()
    cipher = DataCipher(key)

    enc_name = cipher.encrypt_text("Ali Valiyev")
    assert enc_name != "Ali Valiyev"
    assert cipher.decrypt_text(enc_name) == "Ali Valiyev"

    enc_amount = cipher.encrypt_amount(250000)
    assert "250000" not in enc_amount
    assert cipher.decrypt_amount(enc_amount) == 250000

    assert cipher.blind_index("  ali   valiyev ") == cipher.blind_index("Ali Valiyev")


def test_input_validators_and_xss_escape() -> None:
    assert normalize_name("  Sardor   Karimov ") == "Sardor Karimov"
    assert parse_amount("150 000") == 150000
    assert parse_amount("25,000") == 25000
    assert parse_amount("50.000 so'm") == 50000
    assert parse_amount("100 000 sum") == 100000
    assert normalize_note("non\nuchun") == "non uchun"
    assert safe_html("<script>alert(1)</script>") == "&lt;script&gt;alert(1)&lt;/script&gt;"

    with pytest.raises(ValueError):
        parse_amount("-500")
    with pytest.raises(ValueError):
        parse_amount("0")
    with pytest.raises(ValueError):
        normalize_name("   ")


def test_rate_limiter_and_secret_verify() -> None:
    assert verify_secret("secret123", "secret123")
    assert not verify_secret("wrong", "secret123")

    limiter = RateLimiter(max_attempts=3, lockout_seconds=60)
    assert limiter.check_locked(1) == 0
    assert limiter.record_failure(1) == 0
    assert limiter.record_failure(1) == 0
    assert limiter.record_failure(1) == 60
    assert limiter.check_locked(1) > 0
    limiter.reset(1)
    assert limiter.check_locked(1) == 0


@pytest.mark.asyncio
async def test_database_crud_isolation_and_encryption_at_rest(tmp_path: Path) -> None:
    db_path = tmp_path / "test_qarz.db"
    cipher = DataCipher(Fernet.generate_key())
    db = DebtDatabase(db_path, cipher)
    await db.connect()

    owner_a = 1001
    owner_b = 2002

    try:
        debtor_id, name, total = await db.add_debt(owner_a, "Aziz", 100000, "tushlik")
        assert name == "Aziz"
        assert total == 100000

        debtor_id2, _, total2 = await db.add_debt(owner_a, "aziz", 50000, "yo'lkira")
        assert debtor_id2 == debtor_id
        assert total2 == 150000

        # Boshqa foydalanuvchi xuddi shu ismli qarzdor qo'shsa, ma'lumotlar aralashmaydi.
        b_id, _, b_total = await db.add_debt(owner_b, "Aziz", 20000, "non")
        assert b_id != debtor_id
        assert b_total == 20000
        assert len(await db.list_debtors(owner_b)) == 1
        assert await db.get_debtor_details(owner_b, debtor_id) is None
        assert await db.delete_debtor(owner_b, debtor_id) is None

        debtors = await db.list_debtors(owner_a)
        assert len(debtors) == 1
        assert debtors[0].total_amount == 150000
        assert debtors[0].debt_count == 2

        # SQLite faylida ochiq matn saqlanmaganligini tekshiramiz.
        raw_conn = sqlite3.connect(db_path)
        raw_rows = raw_conn.execute("SELECT name_enc FROM debtors").fetchall()
        raw_debts = raw_conn.execute("SELECT amount_enc, note_enc FROM debts").fetchall()
        raw_conn.close()
        assert all("Aziz" not in r[0] for r in raw_rows)
        assert all("100000" not in r[0] and "tushlik" not in r[1] for r in raw_debts)

        details = await db.get_debtor_details(owner_a, debtor_id)
        assert details is not None
        _, records = details
        res = await db.delete_debt_entry(owner_a, records[0].id)
        assert res is not None and res[1] == 1

        deleted = await db.delete_debtor(owner_a, debtor_id)
        assert deleted == "Aziz"
        assert await db.list_debtors(owner_a) == []
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_healthcheck_server_for_render_and_uptimerobot() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])

    runner = await start_health_server(port)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/health") as resp:
                assert resp.status == 200
                payload = await resp.json()
                assert payload["status"] == "ok"

            async with session.head(f"http://127.0.0.1:{port}/") as head_resp:
                assert head_resp.status == 200
    finally:
        await stop_health_server(runner)


def test_load_settings_render_env_without_dotenv_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    missing_env = tmp_path / "nonexistent.env"
    monkeypatch.setenv("BOT_TOKEN", "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345")
    monkeypatch.setenv("PORT", "10000")
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("ALLOWED_USER_IDS", "111222333")

    settings = load_settings(missing_env)
    assert settings.port == 10000
    assert settings.is_render is True
    assert settings.allowed_user_ids == frozenset({111222333})
    assert not missing_env.exists()


def test_prepare_postgres_dsn_for_neon_pooler() -> None:
    raw = (
        "postgresql://user:pass@ep-demo-pooler.us-east-2.aws.neon.tech/"
        "neondb?sslmode=require&channel_binding=require"
    )
    clean_dsn, ssl_arg = prepare_postgres_dsn(raw)
    assert clean_dsn == "postgresql://user:pass@ep-demo-pooler.us-east-2.aws.neon.tech/neondb"
    assert ssl_arg == "require"

    clean_legacy, ssl_legacy = prepare_postgres_dsn("postgres://u:p@localhost:5432/db")
    assert clean_legacy == "postgresql://u:p@localhost:5432/db"
    assert ssl_legacy is None


def test_create_database_selects_backend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    env_file = tmp_path / "test.env"
    key = Fernet.generate_key().decode("ascii")
    cipher = DataCipher(key.encode("ascii"))

    monkeypatch.setenv("BOT_TOKEN", "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345")
    monkeypatch.setenv("DATA_ENCRYPTION_KEY", key)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@ep-x.neon.tech/neondb?sslmode=require")
    pg_settings = load_settings(env_file)
    assert isinstance(create_database(pg_settings, cipher), PostgresDebtDatabase)

    monkeypatch.setenv("DATABASE_URL", "")
    sqlite_settings = load_settings(env_file)
    assert isinstance(create_database(sqlite_settings, cipher), DebtDatabase)
