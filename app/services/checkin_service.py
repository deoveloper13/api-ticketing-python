"""Service Check-In Atomik, Ringkasan Penjualan EO, & Daftar/Ekspor CSV Peserta."""

import csv
import io
import math
from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AppError
from app.models.enums import FeeModel, PaymentStatus, TicketStatus, UserRole
from app.models.event import Event, TicketTier
from app.models.order import Order, OrderItem, Ticket
from app.models.user import User
from app.repositories import event_repo
from app.schemas.common import PaginationMeta
from app.schemas.operations import (
    AttendeeListItemResponse,
    CheckInRequest,
    CheckInResponse,
    EventSalesSummaryResponse,
    TierSalesSummary,
)


def _ensure_event_access(event: Event | None, user: User) -> Event:
    """Memastikan event ada dan pemanggil adalah EO pemilik acara atau Admin."""
    if event is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event tidak ditemukan.",
            code="NOT_FOUND",
        )
    if user.role == UserRole.ADMIN:
        return event
    if user.organizer_profile is None or event.organizer_id != user.organizer_profile.id:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak memiliki izin untuk mengakses data event ini.",
            code="FORBIDDEN",
        )
    return event


def _sanitize_csv_cell(value: str) -> str:
    """Mencegah CSV formula injection jika teks peserta diawali karakter formula Excel."""
    if value and value[0] in ("=", "+", "-", "@"):
        return f"'{value}"
    return value


# ==============================================================================
# 1. CHECK-IN LAPANGAN ATOMIK (< 1 DETIK, ANTI DOUBLE-SCAN)
# ==============================================================================


async def perform_atomic_checkin(
    db: AsyncSession,
    *,
    scanner_user: User,
    payload: CheckInRequest,
) -> CheckInResponse:
    """
    Memvalidasi & menandai tiket sebagai checked_in dalam SATU pernyataan SQL atomik.
    Jika dua petugas memindai QR Code yang sama pada milidetik bersamaan:
    - Permintaan pertama memperbarui 1 baris dan mengembalikan 200 OK.
    - Permintaan kedua menerima 0 baris dan ditolak sebagai 409 ALREADY_CHECKED_IN.
    """
    atomic_update_sql = text(
        """
        UPDATE tickets AS t
        SET
            status = 'checked_in',
            checked_in_at = NOW(),
            checked_in_by = :scanner_user_id,
            updated_at = NOW()
        FROM ticket_tiers AS tt
        WHERE t.ticket_tier_id = tt.id
          AND tt.event_id = :event_id
          AND t.qr_token = :qr_token
          AND t.status = 'valid'
        RETURNING
            t.id AS ticket_id,
            t.attendee_name,
            t.attendee_email,
            tt.name AS tier_name,
            t.checked_in_at
        """
    )

    async with db.begin():
        event = await event_repo.get_event_by_id(db, payload.event_id)
        _ensure_event_access(event, scanner_user)

        result = await db.execute(
            atomic_update_sql,
            {
                "scanner_user_id": scanner_user.id,
                "event_id": payload.event_id,
                "qr_token": payload.qr_token,
            },
        )
        row = result.mappings().first()

        if row is not None:
            return CheckInResponse(
                ticket_id=row["ticket_id"],
                attendee_name=row["attendee_name"],
                attendee_email=row["attendee_email"],
                tier_name=row["tier_name"],
                checked_in_at=row["checked_in_at"],
            )

        # Jika 0 baris ter-update, bedakan antara duplikat (409) vs tidak ditemukan/dibatalkan (404)
        lookup_query = (
            select(Ticket.status, Ticket.checked_in_at)
            .join(TicketTier, Ticket.ticket_tier_id == TicketTier.id)
            .where(
                TicketTier.event_id == payload.event_id,
                Ticket.qr_token == payload.qr_token,
            )
        )
        existing = (await db.execute(lookup_query)).first()

    if existing is not None and existing.status == TicketStatus.CHECKED_IN:
        checked_at_iso = (
            existing.checked_in_at.isoformat() if existing.checked_in_at else None
        )
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            detail="Tiket ini sudah pernah digunakan untuk check-in sebelumnya.",
            code="ALREADY_CHECKED_IN",
            errors=[
                {
                    "field": "qr_token",
                    "message": f"Sudah check-in pada {checked_at_iso or 'waktu sebelumnya'}",
                }
            ],
        )

    raise AppError(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Tiket tidak ditemukan pada acara ini atau telah dibatalkan.",
        code="NOT_FOUND",
    )


# ==============================================================================
# 2. MONITORING PENJUALAN & STATISTIK CHECK-IN EO
# ==============================================================================


async def get_event_sales_summary(
    db: AsyncSession,
    *,
    current_user: User,
    event_id: UUID,
) -> EventSalesSummaryResponse:
    """Menghitung metrik penjualan, pendapatan bersih EO, stok, dan check-in rate real-time."""
    event = _ensure_event_access(await event_repo.get_event_by_id(db, event_id), current_user)

    # Agregasi total penjualan & fee dari seluruh pesanan berstatus 'paid'
    sales_query = select(
        func.coalesce(func.sum(Order.subtotal_amount), 0),
        func.coalesce(func.sum(Order.platform_fee), 0),
    ).where(
        Order.event_id == event.id,
        Order.payment_status == PaymentStatus.PAID,
    )
    gross_sales_raw, total_platform_fee_raw = (await db.execute(sales_query)).one()
    gross_sales = int(gross_sales_raw)
    platform_fee_eo_portion = (
        0 if event.fee_model == FeeModel.BUYER_PAYS else int(total_platform_fee_raw)
    )
    estimated_net_revenue = gross_sales - platform_fee_eo_portion

    # Agregasi jumlah check-in per tier menggunakan index tickets(ticket_tier_id, status)
    tier_ids = [t.id for t in event.ticket_tiers]
    checked_in_map: dict[UUID, int] = {}
    if tier_ids:
        checkin_query = (
            select(Ticket.ticket_tier_id, func.count(Ticket.id))
            .where(
                Ticket.ticket_tier_id.in_(tier_ids),
                Ticket.status == TicketStatus.CHECKED_IN,
            )
            .group_by(Ticket.ticket_tier_id)
        )
        for tier_id, count_val in (await db.execute(checkin_query)).all():
            checked_in_map[tier_id] = int(count_val)

    sorted_tiers = sorted(event.ticket_tiers, key=lambda t: (t.price, t.created_at))
    tier_summaries: list[TierSalesSummary] = []
    total_quota = 0
    total_locked = 0
    total_sold = 0
    total_checked_in = 0

    for tier in sorted_tiers:
        checked_in_count = checked_in_map.get(tier.id, 0)
        total_quota += tier.quota_total
        total_locked += tier.quota_locked
        total_sold += tier.quota_sold
        total_checked_in += checked_in_count
        tier_summaries.append(
            TierSalesSummary(
                tier_id=tier.id,
                name=tier.name,
                quota_total=tier.quota_total,
                quota_locked=tier.quota_locked,
                quota_sold=tier.quota_sold,
                checked_in=checked_in_count,
            )
        )

    check_in_rate = round((total_checked_in / total_sold) * 100.0, 2) if total_sold > 0 else 0.0

    return EventSalesSummaryResponse(
        event_id=event.id,
        gross_sales=gross_sales,
        platform_fee_eo_portion=platform_fee_eo_portion,
        estimated_net_revenue=estimated_net_revenue,
        total_quota=total_quota,
        total_locked=total_locked,
        total_sold=total_sold,
        total_checked_in=total_checked_in,
        check_in_rate_percent=check_in_rate,
        tiers=tier_summaries,
    )


# ==============================================================================
# 3. DAFTAR PESERTA & EKSPOR CSV
# ==============================================================================


def _build_attendee_filters(
    *,
    event_id: UUID,
    q: str | None,
    tier_id: UUID | None,
    ticket_status: TicketStatus | None,
) -> list:
    filters = [TicketTier.event_id == event_id]
    if tier_id is not None:
        filters.append(Ticket.ticket_tier_id == tier_id)
    if ticket_status is not None:
        filters.append(Ticket.status == ticket_status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        filters.append(
            or_(
                Ticket.attendee_name.ilike(pattern),
                Ticket.attendee_email.ilike(pattern),
                Order.order_code.ilike(pattern),
            )
        )
    return filters


async def list_event_attendees(
    db: AsyncSession,
    *,
    current_user: User,
    event_id: UUID,
    q: str | None = None,
    tier_id: UUID | None = None,
    ticket_status: TicketStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[AttendeeListItemResponse], PaginationMeta]:
    """Mengembalikan daftar peserta berhalaman untuk event tertentu."""
    event = _ensure_event_access(await event_repo.get_event_by_id(db, event_id), current_user)
    filters = _build_attendee_filters(
        event_id=event.id, q=q, tier_id=tier_id, ticket_status=ticket_status
    )

    count_query = (
        select(func.count(Ticket.id))
        .join(TicketTier, Ticket.ticket_tier_id == TicketTier.id)
        .join(OrderItem, Ticket.order_item_id == OrderItem.id)
        .join(Order, OrderItem.order_id == Order.id)
        .where(*filters)
    )
    total_items = int((await db.execute(count_query)).scalar_one())

    offset = (page - 1) * per_page
    list_query = (
        select(Ticket)
        .join(TicketTier, Ticket.ticket_tier_id == TicketTier.id)
        .join(OrderItem, Ticket.order_item_id == OrderItem.id)
        .join(Order, OrderItem.order_id == Order.id)
        .options(
            selectinload(Ticket.ticket_tier),
            selectinload(Ticket.order_item).selectinload(OrderItem.order),
        )
        .where(*filters)
        .order_by(Ticket.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    tickets = list((await db.execute(list_query)).scalars().all())

    items = [
        AttendeeListItemResponse(
            ticket_id=t.id,
            order_code=t.order_item.order.order_code,
            tier_id=t.ticket_tier_id,
            tier_name=t.ticket_tier.name,
            attendee_name=t.attendee_name,
            attendee_email=t.attendee_email,
            status=t.status,
            checked_in_at=t.checked_in_at,
            created_at=t.created_at,
        )
        for t in tickets
    ]
    total_pages = math.ceil(total_items / per_page) if total_items > 0 else 0
    meta = PaginationMeta(
        page=page,
        per_page=per_page,
        total_items=total_items,
        total_pages=total_pages,
    )
    return items, meta


async def export_event_attendees_csv(
    db: AsyncSession,
    *,
    current_user: User,
    event_id: UUID,
    q: str | None = None,
    tier_id: UUID | None = None,
    ticket_status: TicketStatus | None = None,
) -> tuple[str, str]:
    """Menghasilkan isi file CSV peserta beserta nama file aman (slug)."""
    event = _ensure_event_access(await event_repo.get_event_by_id(db, event_id), current_user)
    filters = _build_attendee_filters(
        event_id=event.id, q=q, tier_id=tier_id, ticket_status=ticket_status
    )

    query = (
        select(Ticket)
        .join(TicketTier, Ticket.ticket_tier_id == TicketTier.id)
        .join(OrderItem, Ticket.order_item_id == OrderItem.id)
        .join(Order, OrderItem.order_id == Order.id)
        .options(
            selectinload(Ticket.ticket_tier),
            selectinload(Ticket.order_item).selectinload(OrderItem.order),
        )
        .where(*filters)
        .order_by(Ticket.created_at.asc())
    )
    tickets = list((await db.execute(query)).scalars().all())

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "order_code",
            "tier_name",
            "attendee_name",
            "attendee_email",
            "status",
            "checked_in_at",
            "issued_at",
        ]
    )
    for t in tickets:
        writer.writerow(
            [
                _sanitize_csv_cell(t.order_item.order.order_code),
                _sanitize_csv_cell(t.ticket_tier.name),
                _sanitize_csv_cell(t.attendee_name),
                _sanitize_csv_cell(t.attendee_email),
                t.status.value,
                t.checked_in_at.isoformat() if t.checked_in_at else "",
                t.created_at.isoformat(),
            ]
        )

    filename = f"attendees-{event.slug}.csv"
    return buffer.getvalue(), filename
