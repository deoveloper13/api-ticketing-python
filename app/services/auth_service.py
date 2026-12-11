"""Service layer untuk autentikasi, rotasi refresh token di Redis, dan sesi pengguna."""

from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import AppError
from app.core.redis import get_redis
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.repositories import user_repo
from app.schemas.auth import LoginRequest, RegisterRequest

REFRESH_KEY_PREFIX = "auth:refresh:"


def _refresh_redis_key(jti: str) -> str:
    return f"{REFRESH_KEY_PREFIX}{jti}"


async def _issue_token_pair(user: User) -> tuple[str, str]:
    """Menerbitkan access_token + refresh_token baru dan menyimpan jti refresh di Redis."""
    user_id_str = str(user.id)
    access_token = create_access_token(user_id=user_id_str, role=user.role.value)
    refresh_token, jti = create_refresh_token(user_id=user_id_str)

    redis_client = get_redis()
    ttl_seconds = settings.refresh_token_expire_days * 24 * 60 * 60
    await redis_client.setex(_refresh_redis_key(jti), ttl_seconds, user_id_str)

    return access_token, refresh_token


async def register_user(
    db: AsyncSession, payload: RegisterRequest
) -> tuple[User, str, str]:
    """
    Mendaftarkan akun pengguna baru (role selalu default 'buyer')
    dan langsung menerbitkan pasangan token sesi.
    """
    normalized_email = str(payload.email).strip().lower()

    async with db.begin():
        existing_user = await user_repo.get_user_by_email(db, normalized_email)
        if existing_user is not None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Alamat email sudah terdaftar.",
                code="CONFLICT",
            )

        password_hashed = hash_password(payload.password)
        new_user = await user_repo.create_user(
            db,
            name=payload.name,
            email=normalized_email,
            password_hash=password_hashed,
        )

    # Muat ulang user dengan relasi organizer_profile agar aman diserialisasi
    created_user = await user_repo.get_user_by_id(db, new_user.id)
    if created_user is None:
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memuat akun yang baru dibuat.",
            code="INTERNAL_SERVER_ERROR",
        )

    access_token, refresh_token = await _issue_token_pair(created_user)
    return created_user, access_token, refresh_token


async def login_user(
    db: AsyncSession, payload: LoginRequest
) -> tuple[User, str, str]:
    """Memverifikasi email & password Argon2id, lalu menerbitkan token sesi."""
    user = await user_repo.get_user_by_email(db, str(payload.email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email atau kata sandi salah.",
            code="INVALID_CREDENTIALS",
        )

    access_token, refresh_token = await _issue_token_pair(user)
    return user, access_token, refresh_token


async def refresh_session(
    db: AsyncSession, raw_refresh_token: str | None
) -> tuple[User, str, str]:
    """
    Memvalidasi refresh_token, merotasi jti di Redis (sekali pakai),
    dan menerbitkan pasangan access_token + refresh_token baru.
    """
    if not raw_refresh_token:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token tidak ditemukan.",
            code="UNAUTHORIZED",
        )

    payload = decode_token(raw_refresh_token, expected_type="refresh")
    raw_user_id = payload.get("sub")
    jti = payload.get("jti")
    if not raw_user_id or not jti:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token tidak valid.",
            code="UNAUTHORIZED",
        )

    redis_client = get_redis()
    redis_key = _refresh_redis_key(str(jti))
    stored_user_id = await redis_client.get(redis_key)

    if stored_user_id != str(raw_user_id):
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesi refresh telah dicabut atau kedaluwarsa. Silakan masuk kembali.",
            code="UNAUTHORIZED",
        )

    # Hapus jti lama (token rotation) sebelum menerbitkan token baru
    await redis_client.delete(redis_key)

    try:
        user_uuid = UUID(str(raw_user_id))
    except ValueError as exc:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Identitas pengguna pada token tidak valid.",
            code="UNAUTHORIZED",
        ) from exc

    user = await user_repo.get_user_by_id(db, user_uuid)
    if user is None:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Akun pengguna tidak ditemukan.",
            code="UNAUTHORIZED",
        )

    new_access_token, new_refresh_token = await _issue_token_pair(user)
    return user, new_access_token, new_refresh_token


async def logout_session(raw_refresh_token: str | None) -> None:
    """Mencabut refresh_token di Redis secara best-effort saat pengguna logout."""
    if not raw_refresh_token:
        return

    try:
        payload = decode_token(raw_refresh_token, expected_type="refresh")
    except AppError:
        return

    jti = payload.get("jti")
    if jti:
        redis_client = get_redis()
        await redis_client.delete(_refresh_redis_key(str(jti)))
