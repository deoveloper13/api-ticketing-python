"""Utilitas keamanan: Argon2id password hashing, JWT, dan HttpOnly Cookie helpers."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import jwt
from fastapi import Response, status
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import settings
from app.core.exceptions import AppError

ACCESS_COOKIE_NAME = "access_token"
REFRESH_COOKIE_NAME = "refresh_token"

# Argon2id sebagai algoritma standar hashing kata sandi
_password_hasher = PasswordHash((Argon2Hasher(),))


def hash_password(plain_password: str) -> str:
    """Mengubah kata sandi plaintext menjadi hash Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Memverifikasi kata sandi plaintext terhadap hash Argon2id tersimpan."""
    return _password_hasher.verify(plain_password, password_hash)


def create_access_token(user_id: str, role: str) -> str:
    """Membuat JWT access_token berumur pendek (default 15 menit)."""
    now = datetime.now(UTC)
    payload = {
        "sub": user_id,
        "role": role,
        "type": "access",
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_refresh_token(user_id: str) -> tuple[str, str]:
    """
    Membuat JWT refresh_token berumur panjang (default 7 hari) beserta jti unik.
    Mengembalikan tuple: (encoded_token, jti).
    """
    now = datetime.now(UTC)
    jti = str(uuid4())
    payload = {
        "sub": user_id,
        "jti": jti,
        "type": "refresh",
        "iat": now,
        "exp": now + timedelta(days=settings.refresh_token_expire_days),
    }
    token = jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)
    return token, jti


def decode_token(token: str, expected_type: str) -> dict[str, Any]:
    """Mendekode dan memvalidasi JWT sesuai tipe ('access' atau 'refresh')."""
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.ExpiredSignatureError as exc:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesi Anda telah berakhir. Silakan muat ulang atau masuk kembali.",
            code="TOKEN_EXPIRED",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token autentikasi tidak valid.",
            code="UNAUTHORIZED",
        ) from exc

    if payload.get("type") != expected_type:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tipe token tidak sesuai.",
            code="UNAUTHORIZED",
        )
    return payload


def set_auth_cookies(response: Response, access_token: str, refresh_token: str) -> None:
    """Menyimpan access_token dan refresh_token ke HttpOnly cookie pada response."""
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
        path=f"{settings.api_v1_prefix}/auth",
    )


def clear_auth_cookies(response: Response) -> None:
    """Menghapus cookie sesi saat logout."""
    response.delete_cookie(key=ACCESS_COOKIE_NAME, path="/")
    response.delete_cookie(key=REFRESH_COOKIE_NAME, path=f"{settings.api_v1_prefix}/auth")
