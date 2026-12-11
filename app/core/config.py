"""Pengaturan aplikasi yang dimuat dari environment variables / file .env."""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Konfigurasi utama backend API."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Identitas & lingkungan aplikasi
    app_env: Literal["development", "production"] = "development"
    app_name: str = "Ticket Marketplace API"
    app_version: str = "0.1.0"
    api_v1_prefix: str = "/api/v1"

    # Database & Redis
    database_url: str = "postgresql+asyncpg://ticket_user:ticket_pass@localhost:5432/ticket_db"
    redis_url: str = "redis://localhost:6379/0"

    # Autentikasi JWT & HttpOnly Cookie
    jwt_secret_key: str = "ganti-dengan-secret-key-acak-minimal-64-karakter-untuk-dev-lokal"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # CORS & CSRF Origin Guard
    allowed_origins: str = "http://localhost:5173"
    frontend_base_url: str = "http://localhost:5173"

    # Payment Gateway Adapter
    pg_provider: Literal["mock", "midtrans", "xendit"] = "mock"
    pg_webhook_secret: str = "ganti-dengan-webhook-secret-acak-minimal-64-karakter"

    # SMTP / Email
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "no-reply@tiket.local"
    smtp_use_tls: bool = False

    @property
    def is_development(self) -> bool:
        """True jika berjalan di mode pengembangan lokal."""
        return self.app_env == "development"

    @property
    def is_production(self) -> bool:
        """True jika berjalan di mode produksi."""
        return self.app_env == "production"

    @property
    def allowed_origins_list(self) -> list[str]:
        """Memecah daftar origin yang dipisahkan koma menjadi list bersih."""
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Mengembalikan instance Settings yang di-cache agar tidak membaca .env berulang kali."""
    return Settings()


settings = get_settings()
