"""Dependency FastAPI untuk autentikasi HttpOnly Cookie, RBAC, dan rate limiting."""

from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi import Depends, Request, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import async_session_factory
from app.core.exceptions import AppError
from app.core.redis import check_rate_limit
from app.core.security import ACCESS_COOKIE_NAME, decode_token
from app.models.enums import KycStatus, UserRole
from app.models.user import OrganizerProfile, User


def get_client_ip(request: Request) -> str:
    """Mengambil alamat IP klien secara aman (mendukung header Reverse Proxy)."""
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit(
    prefix: str, max_requests: int, window_seconds: int
) -> Callable[[Request], Awaitable[None]]:
    """
    Dependency factory untuk membatasi jumlah request per IP dalam rentang waktu tertentu.
    Contoh: Depends(rate_limit("auth_login", max_requests=10, window_seconds=60))
    """

    async def _limiter(request: Request) -> None:
        client_ip = get_client_ip(request)
        redis_key = f"ratelimit:{prefix}:{client_ip}"
        allowed = await check_rate_limit(
            key=redis_key,
            max_requests=max_requests,
            window_seconds=window_seconds,
        )
        if not allowed:
            raise AppError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Terlalu banyak permintaan. Silakan coba lagi beberapa saat lagi.",
                code="RATE_LIMIT_EXCEEDED",
            )

    return _limiter


async def get_current_user(request: Request) -> User:
    """
    Membaca access_token dari HttpOnly cookie, memverifikasi JWT,
    lalu memuat User beserta organizer_profile memakai sesi read-only terpisah
    agar sesi db milik route handler siap membuka transaksi eksplisit db.begin().
    """
    access_token = request.cookies.get(ACCESS_COOKIE_NAME)
    if not access_token:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Anda harus masuk terlebih dahulu.",
            code="UNAUTHORIZED",
        )

    payload = decode_token(access_token, expected_type="access")
    raw_user_id = payload.get("sub")
    if not raw_user_id:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token autentikasi tidak memiliki identitas pengguna.",
            code="UNAUTHORIZED",
        )

    try:
        user_id = UUID(str(raw_user_id))
    except ValueError as exc:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Format identitas pengguna pada token tidak valid.",
            code="UNAUTHORIZED",
        ) from exc

    query = (
        select(User)
        .options(selectinload(User.organizer_profile))
        .where(User.id == user_id)
    )
    async with async_session_factory() as auth_db:
        result = await auth_db.execute(query)
        user = result.scalar_one_or_none()

    if user is None:
        raise AppError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Akun pengguna tidak ditemukan.",
            code="UNAUTHORIZED",
        )

    return user


def require_roles(*allowed_roles: UserRole) -> Callable[[User], Awaitable[User]]:
    """Dependency factory untuk membatasi akses endpoint berdasarkan peran (RBAC)."""

    async def _check_role(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_roles:
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Anda tidak memiliki izin untuk mengakses sumber daya ini.",
                code="FORBIDDEN",
            )
        return current_user

    return _check_role


async def require_verified_eo(
    current_user: User = Depends(require_roles(UserRole.EO)),
) -> OrganizerProfile:
    """
    Memastikan pengguna adalah EO yang profil KYC-nya sudah berstatus 'verified'.
    Digunakan pada endpoint pembuatan event & pengajuan payout.
    """
    profile = current_user.organizer_profile
    if profile is None or profile.kyc_status != KycStatus.VERIFIED:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Profil EO Anda belum terverifikasi KYC oleh Admin.",
            code="KYC_NOT_VERIFIED",
        )
    return profile
