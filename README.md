# Qarz Daftari — Shaxsiy Telegram Bot

Tezkor, asinxron va shifrlangan shaxsiy qarz daftari Telegram boti.

## Imkoniyatlar
- **Qarzdorlarni ko'rish** (`📋 Qarzdorlar` / `/list`): umumiy ro'yxat, sahifalash va har bir qarzdor bo'yicha batafsil tarix.
- **Qarz qo'shish** (`➕ Qarz qo'shish` / `/new` yoki tezkor `/add Ism Summa Izoh`): mavjud qarzdorga qo'shish yoki yangi qarzdor ochish.
- **Qarzdorlarni o'chirish** (`🗑 Qarzdorni o'chirish` / `/delete`): tasdiqlash oynasi bilan qarzdorni butunlay o'chirish yoki alohida qarz yozuvini o'chirish.
- **Statistika** (`📊 Statistika` / `/stats`): qarzdorlar soni, yozuvlar soni, umumiy summa va eng katta qarz.

## Xavfsizlik choralari
- **`.env` fayli**: `BOT_TOKEN`, `ALLOWED_USER_IDS`, `OWNER_SETUP_KEY` va `DATA_ENCRYPTION_KEY` maxfiy faylda saqlanadi (`.gitignore` orqali GitHub'ga yuklanmaydi).
- **Ma'lumotlar bazasini shifrlash**: SQLite bazasidagi qarzdor ismlari, summalar va izohlar `Fernet` (AES-128-CBC + HMAC-SHA256) bilan shifrlanadi; qidiruv uchun HMAC blind-index ishlatiladi.
- **Kirish nazorati (`AuthMiddleware`)**: faqat egasi ruxsat oladi; brute-force'ga qarshi bloklash mavjud.
- **SQL injection va HTML injection himoyasi**: parametrli SQL so'rovlar va HTML escaping.
- **Tokenni loglardan yashirish**: log fayllarga bot tokeni yozilmaydi.

## Mahalliy (Windows) ishga tushirish

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest
python main.py
```

## Render.com + UptimeRobot (24/7) joylash

Bot `PORT` muhit o'zgaruvchisi berilganda avtomatik ravishda `0.0.0.0:$PORT` da yengil HTTP server (`GET /` va `GET /health` -> `200 OK`) ochadi. Shu sababli Render **Web Service** port timeout xatoligisiz ishlaydi va UptimeRobot botni 24/7 uyg'oq saqlaydi.

1. Render'da **New -> Web Service** (yoki `render.yaml` Blueprint) tanlang.
2. **Build Command**: `pip install -r requirements.txt`
3. **Start Command**: `python main.py`
4. **Health Check Path**: `/health`
5. **Environment Variables** bo'limiga quyidagilarni kiriting (`.env` GitHub'ga yuklanmagani uchun):
   - `BOT_TOKEN` = bot tokeningiz
   - `ALLOWED_USER_IDS` = o'zingizning Telegram User ID raqamingiz
   - `DATA_ENCRYPTION_KEY` = `Fernet` kaliti (lokal `.env` faylingizdagi yoki `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` bilan olingan 44 belgili kalit)
   - `OWNER_SETUP_KEY` = ixtiyoriy maxfiy kalit (agar `ALLOWED_USER_IDS` bo'sh bo'lsa)
6. Deploy bo'lgach, Render bergan URL'ni (`https://sizning-servisingiz.onrender.com/health`) **UptimeRobot**'ga HTTP(s) monitor sifatida qo'shing (interval: 5 daqiqa).

> **Muhim eslatma (Render Free reja):** Render'ning bepul (Free) Web Service rejasida fayl tizimi vaqtinchalik bo'lib, qayta deploy yoki restart bo'lganda lokal `data/qarz.db` o'chib ketishi mumkin. Ma'lumotlaringiz doimiy saqlanishi uchun Render'da Persistent Disk ulangan reja ishlatish yoki kelajakdagi branch'da tashqi baza (PostgreSQL/Supabase) ulash tavsiya etiladi.

## Git Branch Strategiyasi
- `main` — barqaror ishlaydigan versiya (`v1.0.0`).
- Yangi funksiyalar alohida branch'da ishlab chiqiladi (masalan: `feature/render-uptimerobot`, `feature/postgres-storage`) va `main` ga merge qilinadi.
