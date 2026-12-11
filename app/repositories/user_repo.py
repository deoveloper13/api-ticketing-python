"""Repository query database untuk tabel users."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.enums import UserRole
from app.models.user import User


async def get_user_by_id(db: AsyncSession, user_id: UUID) -> User | None:
    """Mengambil user berdasarkan ID beserta organizer_profile (bebas N+1)."""
    query = (
        select(User)
        .options(selectinload(User.organizer_profile))
        .where(User.id == user_id)
    )
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    """Mengambil user berdasarkan email (case-insensitive / lowercase)."""
    normalized_email = email.strip().lower()
    query = (
        select(User)
        .options(selectinload(User.organizer_profile))
        .where(User.email == normalized_email)
    )
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def create_user(
    db: AsyncSession,
    *,
    name: str,
    email: str,
    password_hash: str,
    role: UserRole = UserRole.BUYER,
) -> User:
    """Membuat baris baru di tabel users pada transaksi aktif."""
    user = User(
        name=name.strip(),
        email=email.strip().lower(),
        password_hash=password_hash,
        role=role,
    )
    db.add(user)
    await db.flush()
    return user
