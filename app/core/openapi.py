"""Konfigurasi metadata Swagger UI, ReDoc, dan skema OpenAPI 3.1 terpusat."""

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

from app.schemas.common import ErrorResponse

API_DESCRIPTION = """
## Ticket Marketplace REST API — Fase 1 (MVP)

Backend **Modular Monolith** (FastAPI Async + PostgreSQL + Redis) untuk platform marketplace penjualan tiket event (*two-sided marketplace*).

### 1. Autentikasi Sesi (`HttpOnly` Cookie)
* Endpoint autentikasi (`/api/v1/auth/register` & `/api/v1/auth/login`) mengatur cookie `access_token` (15 menit) dan `refresh_token` (7 hari) bertipe `HttpOnly`.
* Saat mencoba endpoint langsung melalui **Swagger UI (`/docs`)**, cukup jalankan **`POST /api/v1/auth/login`** terlebih dahulu — browser akan otomatis menyertakan cookie sesi pada permintaan berikutnya.

### 2. Format Envelope Standar (`snake_case`)
* **Sukses (Single):** `{ "status": "success", "message": "...", "data": { ... } }`
* **Sukses (Paginated):** `{ "status": "success", "message": "...", "data": [...], "meta": { "page", "per_page", "total_items", "total_pages" } }`
* **Error Seragam:** `{ "detail": "...", "code": "ERROR_CODE", "errors": [...] }`

### 3. Webhook Payment Gateway & Mock PG Simulator
* Endpoint `POST /api/v1/webhooks/payment` bersifat *server-to-server* dan wajib menyertakan header **`X-PG-Signature`** (HMAC-SHA256 atas *raw request body*).
* Pada mode `APP_ENV=development`, tersedia endpoint **`POST /api/v1/mock-pg/simulate`** untuk menyimulasikan pelunasan (`paid`), *duplicate webhook* (`duplicate_paid`), dan pembayaran terlambat (`late_payment`). Endpoint ini otomatis tidak terdaftar di produksi.
""".strip()

OPENAPI_TAGS: list[dict[str, str]] = [
    {
        "name": "System",
        "description": "Pemeriksaan kesehatan layanan API, PostgreSQL, Redis, dan provider Payment Gateway.",
    },
    {
        "name": "Auth & Session",
        "description": "Registrasi, login, rotasi refresh token, logout, dan profil pengguna aktif berbasis `HttpOnly` Cookie.",
    },
    {
        "name": "Public Catalog",
        "description": "Eksplorasi katalog event `published` dan detail ketersediaan kuota tier secara *real-time*.",
    },
    {
        "name": "Orders & Checkout",
        "description": "Pratinjau biaya, *ticket locking* 15 menit (anti-*overselling*), jalur event gratis Rp 0, riwayat pesanan, dan pembatalan pesanan `pending`.",
    },
    {
        "name": "Buyer E-Tickets",
        "description": "Akses daftar dan detail *e-ticket* pembeli beserta `qr_token` (UUIDv4).",
    },
    {
        "name": "Payment Webhooks",
        "description": "Penerima notifikasi pelunasan *server-to-server* idempoten dengan verifikasi HMAC-SHA256.",
    },
    {
        "name": "Mock PG Simulator (Dev Only)",
        "description": "Simulator pembayaran lokal khusus `APP_ENV=development` (tidak aktif di produksi).",
    },
    {
        "name": "Event Organizer (EO)",
        "description": "Onboarding & KYC EO, manajemen event/tier, ringkasan penjualan, ekspor CSV peserta, dan pengajuan *payout* bertahap.",
    },
    {
        "name": "Check-In Lapangan",
        "description": "Validasi pemindaian QR Code secara atomik (< 1 detik) di pintu masuk acara.",
    },
    {
        "name": "Admin Platform",
        "description": "Verifikasi KYC, moderasi/pembatalan event, antrean *late payment*, proses *payout*, pengaturan tarif platform, dan *audit logs*.",
    },
]

COMMON_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"model": ErrorResponse, "description": "Permintaan melanggar aturan bisnis"},
    401: {"model": ErrorResponse, "description": "Belum terautentikasi atau token kedaluwarsa"},
    403: {"model": ErrorResponse, "description": "Tidak memiliki izin / KYC belum terverifikasi"},
    404: {"model": ErrorResponse, "description": "Sumber daya tidak ditemukan"},
    409: {"model": ErrorResponse, "description": "Konflik state (kuota habis, double check-in, rekening terkunci)"},
    422: {"model": ErrorResponse, "description": "Validasi skema masukan gagal"},
    429: {"model": ErrorResponse, "description": "Melebihi batas laju permintaan (rate limit)"},
    500: {"model": ErrorResponse, "description": "Kesalahan internal server"},
}

SWAGGER_UI_PARAMETERS: dict[str, Any] = {
    "persistAuthorization": True,
    "displayRequestDuration": True,
    "docExpansion": "list",
    "filter": True,
    "tryItOutEnabled": True,
    "withCredentials": True,
}


def configure_openapi_schema(app: FastAPI) -> None:
    """Menyuntikkan securitySchemes (cookieAuth & webhookSignature) ke dokumen OpenAPI."""

    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema

        openapi_schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
            tags=OPENAPI_TAGS,
        )

        components = openapi_schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})
        security_schemes["cookieAuth"] = {
            "type": "apiKey",
            "in": "cookie",
            "name": "access_token",
            "description": "JWT access_token yang otomatis diset oleh POST /api/v1/auth/login sebagai HttpOnly Cookie.",
        }
        security_schemes["webhookSignature"] = {
            "type": "apiKey",
            "in": "header",
            "name": "X-PG-Signature",
            "description": "Tanda tangan hex HMAC-SHA256 atas raw request body untuk POST /api/v1/webhooks/payment.",
        }

        app.openapi_schema = openapi_schema
        return app.openapi_schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
