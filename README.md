# Backend API — Ticket Marketplace (Fase 1 MVP)

Backend REST API berbasis **Python 3.12+**, **FastAPI (Async)**, **SQLAlchemy 2.x + `asyncpg`**, **PostgreSQL 15+**, dan **Redis 7+** dengan pola **Modular Monolith**.

---

## 1. Struktur Folder

```text
api/
├── alembic/                 # Konfigurasi & file migrasi database (0001_initial_schema.py)
├── app/
│   ├── main.py              # Entrypoint FastAPI (CORS, CSRF guard, Swagger/OpenAPI)
│   ├── core/                # config, database, redis, security, dependencies, exceptions, openapi
│   ├── models/              # 11 model SQLAlchemy 2.x (sesuai docs/DATABASE.md)
│   ├── schemas/             # Pydantic v2 (snake_case, envelope standar)
│   ├── repositories/        # Query terenkapsulasi (selectinload, FOR UPDATE ORDER BY id ASC)
│   ├── services/            # Business logic, transaksi ACID, pricing integer, audit_logs
│   ├── adapters/payment/    # PaymentGatewayAdapter + MockPaymentGatewayAdapter (HMAC-SHA256)
│   ├── routers/             # Endpoint HTTP /api/v1/*
│   └── workers/             # Expiration Worker (1m) & Notification/QR Worker (Redis + SMTP)
├── tests/                   # Unit tests, OpenAPI/Swagger tests, & E2E integration test
├── pyproject.toml
└── .env.example
```

---

## 2. Setup Lingkungan Lokal

### 2.1 Jalankan Layanan Infrastruktur Ringan
Dari root repository:
```bash
docker compose up -d
```
Layanan yang aktif:
- **PostgreSQL 16:** `localhost:5432` (`ticket_db`)
- **Redis 7:** `localhost:6379`
- **Mailpit (Inspeksi E-Ticket Email Lokal):** SMTP `localhost:1025`, Web UI `http://localhost:8025`

### 2.2 Install Dependensi Python (Disarankan Python 3.12 atau 3.13)
```bash
cd api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

### 2.3 Konfigurasi `.env` & Migrasi Database
```bash
cp .env.example .env
# (Opsional) Sesuaikan JWT_SECRET_KEY dan PG_WEBHOOK_SECRET di .env

# Terapkan skema 11 tabel & seed platform_settings:
alembic upgrade head
```

---

## 3. Menjalankan Server API & Background Workers

### 3.1 Menjalankan FastAPI Server
```bash
cd api
uvicorn app.main:app --reload --port 8000
```

### 3.2 Menjalankan Background Workers (Terminal Terpisah)
Menjalankan **Expiration Worker** (interval 1 menit, pelepas `quota_locked` memakai `SKIP LOCKED`) dan **Notification & QR Worker** (render QR PNG via `segno` & kirim email e-ticket ke Mailpit):
```bash
cd api
python -m app.workers.runner
```

---

## 4. Panduan Dokumentasi Interaktif (Swagger UI & ReDoc)

Saat `APP_ENV=development` (bawaan lokal), dokumentasi interaktif otomatis tersedia di:

| Antarmuka | URL Lokal | Kegunaan |
| :--- | :--- | :--- |
| **Swagger UI** | `http://localhost:8000/docs` | Eksplorasi & uji coba langsung (*Try it out*) seluruh endpoint `/api/v1/*` |
| **ReDoc** | `http://localhost:8000/redoc` | Dokumentasi skema request/response yang rapi untuk dibaca |
| **OpenAPI JSON** | `http://localhost:8000/openapi.json` | Spesifikasi OpenAPI 3.1 mentah (untuk generator klien / Postman) |

> **Keamanan Produksi:** Saat `APP_ENV=production`, seluruh endpoint `/docs`, `/redoc`, `/openapi.json`, dan `/api/v1/mock-pg/simulate` otomatis **dinonaktifkan** (`404`).

### Alur Uji Cepat End-to-End Langsung di Swagger UI (`/docs`)
Swagger UI sudah dikonfigurasi dengan `withCredentials: true` dan `cookieAuth`, sehingga cookie `HttpOnly` otomatis tersimpan di browser setelah login:

1. **Cek Sistem:** Panggil `GET /api/v1/health` -> pastikan `database: "ok"` dan `redis: "ok"`.
2. **Daftar / Masuk:** Panggil `POST /api/v1/auth/register` atau `POST /api/v1/auth/login` -> cookie `access_token` & `refresh_token` otomatis aktif. Cek di `GET /api/v1/auth/me`.
3. **Onboarding EO & KYC:**
   - Dari akun `buyer`, panggil `POST /api/v1/eo/profile`.
   - Login sebagai `admin`, panggil `GET /api/v1/admin/organizers?kyc_status=pending`, lalu `POST /api/v1/admin/organizers/{organizer_id}/review` dengan `{"action": "approve"}`.
4. **Buat Event, Tier & Moderasi:**
   - Login sebagai `eo`, panggil `POST /api/v1/eo/events`, lalu `POST /api/v1/eo/events/{event_id}/tiers`, lalu `POST /api/v1/eo/events/{event_id}/submit`.
   - Login sebagai `admin`, panggil `POST /api/v1/admin/events/{event_id}/moderate` dengan `{"action": "approve"}`.
5. **Katalog, Preview & Checkout (Ticket Locking 15 Menit):**
   - Cek katalog publik di `GET /api/v1/events` dan `GET /api/v1/events/{slug}`.
   - Login sebagai `buyer`, hitung simulasi di `POST /api/v1/orders/preview`, lalu buat pesanan di `POST /api/v1/orders` (opsional isi header `Idempotency-Key`).
6. **Simulasi Pembayaran & Webhook Idempoten:**
   - Panggil `POST /api/v1/mock-pg/simulate` dengan `{"order_code": "INV-...", "scenario": "paid"}` (atau `"duplicate_paid"` untuk membuktikan idempotensi, atau `"late_payment"` untuk menguji antrean anomali).
   - Cek e-ticket di `GET /api/v1/tickets` dan email QR di Mailpit (`http://localhost:8025`).
7. **Check-In Atomik & Monitoring EO:**
   - Login sebagai `eo`, panggil `POST /api/v1/check-in` dengan `event_id` dan `qr_token` -> pertama `200 OK`, kedua `409 ALREADY_CHECKED_IN`.
   - Cek statistik di `GET /api/v1/eo/events/{event_id}/summary` dan ekspor CSV di `GET /api/v1/eo/events/{event_id}/attendees?format=csv`.

---

## 5. Menjalankan Test Suite

### 5.1 Unit Tests & Validasi Swagger/OpenAPI *(Cepat, Tanpa Database)*
```bash
cd api
pytest -v
```
Mencakup:
- `tests/test_pricing_service.py` — Model A (`buyer_pays`), Model B (`eo_absorbs`), min fee Rp 3.000/tiket, event gratis Rp 0, guardrail VA >= Rp 25.000.
- `tests/test_payment_adapter.py` — `MockPaymentGatewayAdapter` & verifikasi `HMAC-SHA256`.
- `tests/test_security_and_schemas.py` — Argon2id, isolasi tipe JWT, masking rekening, sanitasi CSV, dan validator Pydantic v2.
- `tests/test_payout_math.py` — termin 80% H+1 / 20% H+5 EO baru (angka ganjil tanpa selisih 1 Rupiah) vs 100% EO lama.
- `tests/test_openapi_swagger.py` — kelengkapan 38+ path Fase 1 MVP di OpenAPI JSON, `cookieAuth` & `webhookSignature`, serta isolasi mode `production`.

### 5.2 Integration Test End-to-End *(Terhadap PostgreSQL & Redis Lokal)*
Pastikan `docker compose up -d` dan `alembic upgrade head` sudah dijalankan, lalu:
```bash
cd api
RUN_INTEGRATION_TESTS=1 pytest tests/test_e2e_flow.py -v
```

---

## 6. Referensi Dokumen Lengkap

- Kontrak REST API lengkap: [docs/context/API_CONTRACT.md](../docs/context/API_CONTRACT.md)
- Skema 11 tabel & constraints: [docs/DATABASE.md](../docs/DATABASE.md)
- Alur bisnis & teknis *end-to-end*: [docs/context/DOKUMENTASI_FLOW.md](../docs/context/DOKUMENTASI_FLOW.md)
- SOP Finansial & Escrow: [docs/BUSINESS_FINANCE_SOP.md](../docs/BUSINESS_FINANCE_SOP.md)
