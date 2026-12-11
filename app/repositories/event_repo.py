"""Repository query database untuk tabel events & ticket_tiers."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.enums import EventStatus, PayoutStatus, TicketStatus
from app.models.event import Event, TicketTier
from app.models.order import Ticket
from app.models.payout import Payout


async def slug_exists(db: AsyncSession, slug: str) -> bool:
    """Memeriksa apakah slug event sudah terpakai."""
    query = select(exists().where(Event.slug == slug))
    return bool((await db.execute(query)).scalar())


async def list_public_events(
    db: AsyncSession,
    *,
    q: str | None = None,
    category: str | None = None,
    city: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    per_page: int = 12,
) -> tuple[list[Event], int]:
    """Mengambil katalog event berstatus published dengan filter pencarian & pagination."""
    filters = [Event.status == EventStatus.PUBLISHED]

    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(or_(Event.title.ilike(pattern), Event.venue_name.ilike(pattern)))
    if category and category.strip():
        filters.append(Event.category == category.strip().lower())
    if city and city.strip():
        filters.append(Event.city.ilike(f"%{city.strip()}%"))
    if date_from is not None:
        filters.append(Event.start_time >= date_from)
    if date_to is not None:
        filters.append(Event.start_time <= date_to)

    count_query = select(func.count(Event.id)).where(*filters)
    total_items = int((await db.execute(count_query)).scalar_one())

    offset = (page - 1) * per_page
    list_query = (
        select(Event)
        .options(
            selectinload(Event.organizer),
            selectinload(Event.ticket_tiers),
        )
        .where(*filters)
        .order_by(Event.start_time.asc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(list_query)).scalars().all())
    return items, total_items


async def get_public_event_by_slug(db: AsyncSession, slug: str) -> Event | None:
    """Mengambil detail event published berdasarkan slug beserta organizer & tiers."""
    query = (
        select(Event)
        .options(
            selectinload(Event.organizer),
            selectinload(Event.ticket_tiers),
        )
        .where(Event.slug == slug, Event.status == EventStatus.PUBLISHED)
    )
    return (await db.execute(query)).scalar_one_or_none()


async def list_eo_events(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    status_filter: EventStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[Event], int]:
    """Mengambil seluruh event milik seorang EO (semua status atau difilter)."""
    filters = [Event.organizer_id == organizer_id]
    if status_filter is not None:
        filters.append(Event.status == status_filter)

    count_query = select(func.count(Event.id)).where(*filters)
    total_items = int((await db.execute(count_query)).scalar_one())

    offset = (page - 1) * per_page
    list_query = (
        select(Event)
        .options(selectinload(Event.ticket_tiers))
        .where(*filters)
        .order_by(Event.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(list_query)).scalars().all())
    return items, total_items


async def list_admin_events(
    db: AsyncSession,
    *,
    status_filter: EventStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[Event], int]:
    """Mengambil daftar event untuk panel moderasi Admin."""
    filters = []
    if status_filter is not None:
        filters.append(Event.status == status_filter)

    count_query = select(func.count(Event.id)).where(*filters)
    total_items = int((await db.execute(count_query)).scalar_one())

    offset = (page - 1) * per_page
    list_query = (
        select(Event)
        .options(
            selectinload(Event.organizer),
            selectinload(Event.ticket_tiers),
        )
        .where(*filters)
        .order_by(Event.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(list_query)).scalars().all())
    return items, total_items


async def get_event_by_id(
    db: AsyncSession,
    event_id: UUID,
    *,
    for_update: bool = False,
) -> Event | None:
    """Mengambil event berdasarkan ID beserta organizer & ticket_tiers."""
    query = (
        select(Event)
        .options(
            selectinload(Event.organizer),
            selectinload(Event.ticket_tiers),
        )
        .where(Event.id == event_id)
    )
    if for_update:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


async def get_tier_by_id(
    db: AsyncSession,
    *,
    tier_id: UUID,
    event_id: UUID,
    for_update: bool = False,
) -> TicketTier | None:
    """Mengambil satu kategori tiket milik event tertentu."""
    query = select(TicketTier).where(
        TicketTier.id == tier_id,
        TicketTier.event_id == event_id,
    )
    if for_update:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


async def freeze_event_payouts_and_cancel_tickets(
    db: AsyncSession,
    *,
    event_id: UUID,
    reason: str,
) -> tuple[int, int]:
    """
    Menjalankan SOP pembatalan acara secara atomik di dalam transaksi aktif:
    1. Membekukan seluruh payout yang masih 'requested' atau 'approved' menjadi 'rejected'.
    2. Mengubah seluruh tiket berstatus 'valid' pada acara ini menjadi 'cancelled'.
    Mengembalikan tuple: (jumlah_payout_dibekukan, jumlah_tiket_dibatalkan).
    """
    payout_stmt = (
        update(Payout)
        .where(
            Payout.event_id == event_id,
            Payout.status.in_([PayoutStatus.REQUESTED, PayoutStatus.APPROVED]),
        )
        .values(
            status=PayoutStatus.REJECTED,
            rejection_reason=f"Payout dibekukan karena acara dibatalkan: {reason}",
        )
    )
    payout_result = await db.execute(payout_stmt)

    tier_ids_subquery = select(TicketTier.id).where(TicketTier.event_id == event_id)
    ticket_stmt = (
        update(Ticket)
        .where(
            Ticket.ticket_tier_id.in_(tier_ids_subquery),
            Ticket.status == TicketStatus.VALID,
        )
        .values(status=TicketStatus.CANCELLED)
    )
    ticket_result = await db.execute(ticket_stmt)

    return int(payout_result.rowcount or 0), int(ticket_result.rowcount or 0)
