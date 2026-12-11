"""Repository query database untuk tabel organizer_profiles dan pengecekan payout aktif."""

from uuid import UUID

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.enums import KycStatus, PayoutStatus
from app.models.payout import Payout
from app.models.user import OrganizerProfile


async def get_organizer_by_id(
    db: AsyncSession, organizer_id: UUID, *, for_update: bool = False
) -> OrganizerProfile | None:
    """Mengambil profil EO berdasarkan ID beserta data akun user pemiliknya."""
    query = (
        select(OrganizerProfile)
        .options(selectinload(OrganizerProfile.user))
        .where(OrganizerProfile.id == organizer_id)
    )
    if for_update:
        query = query.with_for_update()
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def get_organizer_by_user_id(
    db: AsyncSession, user_id: UUID, *, for_update: bool = False
) -> OrganizerProfile | None:
    """Mengambil profil EO milik seorang user."""
    query = select(OrganizerProfile).where(OrganizerProfile.user_id == user_id)
    if for_update:
        query = query.with_for_update()
    result = await db.execute(query)
    return result.scalar_one_or_none()


async def has_active_payouts(db: AsyncSession, organizer_id: UUID) -> bool:
    """
    Memeriksa apakah EO memiliki pengajuan payout aktif (requested / approved).
    Jika True, perubahan nomor rekening bank wajib ditolak sesuai BUSINESS_FINANCE_SOP.md.
    """
    query = select(
        exists().where(
            Payout.organizer_id == organizer_id,
            Payout.status.in_([PayoutStatus.REQUESTED, PayoutStatus.APPROVED]),
        )
    )
    result = await db.execute(query)
    return bool(result.scalar())


async def list_organizers(
    db: AsyncSession,
    *,
    kyc_status: KycStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[OrganizerProfile], int]:
    """Mengambil daftar profil EO untuk panel moderasi Admin beserta total item."""
    filters = []
    if kyc_status is not None:
        filters.append(OrganizerProfile.kyc_status == kyc_status)

    count_query = select(func.count(OrganizerProfile.id)).where(*filters)
    total_items = int((await db.execute(count_query)).scalar_one())

    offset = (page - 1) * per_page
    list_query = (
        select(OrganizerProfile)
        .options(selectinload(OrganizerProfile.user))
        .where(*filters)
        .order_by(OrganizerProfile.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(list_query)).scalars().all())
    return items, total_items
