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
   - `DATABASE_URL` = Neon PostgreSQL ulanish manzili (doimiy saqlash uchun)
   - `DATA_ENCRYPTION_KEY` = `Fernet` kaliti (lokal `.env` faylingizdagi 44 belgili kalit)
   - `ALLOWED_USER_IDS` = ixtiyoriy, faqat o'zingizning Telegram ID raqamingiz
6. Deploy bo'lgach, Render bergan URL'ni (`https://sizning-servisingiz.onrender.com/health`) **UptimeRobot**'ga HTTP(s) monitor sifatida qo'shing (interval: 5 daqiqa).

> **Neon PostgreSQL afzalligi:** `DATABASE_URL` berilganda barcha ma'lumotlar Render'ning vaqtinchalik diskida emas, balki doimiy Neon PostgreSQL bazasida shifrlangan holda saqlanadi — qayta deploy yoki restartda qarzdorlar o'chib ketmaydi!

## Git Branch Strategiyasi
- `main` — barqaror ishlaydigan versiya (`v1.0.0`).
- Yangi funksiyalar alohida branch'da ishlab chiqiladi (masalan: `feature/render-uptimerobot`, `feature/postgres-storage`) va `main` ga merge qilinadi.
