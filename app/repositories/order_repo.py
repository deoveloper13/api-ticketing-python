"""Repository query transaksi orders, order_items, tickets, & late_payments."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.enums import LatePaymentStatus, PaymentStatus, TicketStatus
from app.models.event import TicketTier
from app.models.operations import LatePayment
from app.models.order import Order, OrderItem, Ticket


async def get_tiers_by_ids(
    db: AsyncSession,
    tier_ids: list[UUID],
    *,
    for_update: bool = False,
) -> dict[UUID, TicketTier]:
    """
    Mengambil daftar ticket_tiers berdasarkan ID.
    Jika for_update=True, baris WAJIB diurutkan menaik (ORDER BY id ASC)
    untuk mencegah deadlock saat beberapa checkout mengakses tier yang sama.
    """
    unique_sorted_ids = sorted(set(tier_ids))
    if not unique_sorted_ids:
        return {}

    query = (
        select(TicketTier)
        .where(TicketTier.id.in_(unique_sorted_ids))
        .order_by(TicketTier.id.asc())
    )
    if for_update:
        query = query.with_for_update()

    tiers = list((await db.execute(query)).scalars().all())
    return {tier.id: tier for tier in tiers}


async def get_order_by_idempotency_key(
    db: AsyncSession,
    *,
    idempotency_key: str,
    buyer_id: UUID,
) -> Order | None:
    """Mencari pesanan lama yang dibuat dengan Idempotency-Key yang sama oleh buyer."""
    query = (
        select(Order)
        .options(selectinload(Order.event))
        .where(
            Order.idempotency_key == idempotency_key,
            Order.buyer_id == buyer_id,
        )
    )
    return (await db.execute(query)).scalar_one_or_none()


async def get_order_by_code(
    db: AsyncSession,
    order_code: str,
    *,
    for_update: bool = False,
    with_details: bool = False,
) -> Order | None:
    """Mengambil pesanan berdasarkan order_code (opsional dengan row lock & relasi lengkap)."""
    query = select(Order).where(Order.order_code == order_code)

    if with_details:
        query = query.options(
            selectinload(Order.event),
            selectinload(Order.items).selectinload(OrderItem.ticket_tier),
            selectinload(Order.items).selectinload(OrderItem.tickets),
        )
    else:
        query = query.options(selectinload(Order.event))

    if for_update:
        query = query.with_for_update()

    return (await db.execute(query)).scalar_one_or_none()


async def list_buyer_orders(
    db: AsyncSession,
    *,
    buyer_id: UUID,
    payment_status: PaymentStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[Order], int]:
    """Mengambil riwayat pesanan milik pembeli dengan filter status & pagination."""
    filters = [Order.buyer_id == buyer_id]
    if payment_status is not None:
        filters.append(Order.payment_status == payment_status)

    count_query = select(func.count(Order.id)).where(*filters)
    total_items = int((await db.execute(count_query)).scalar_one())

    offset = (page - 1) * per_page
    list_query = (
        select(Order)
        .options(selectinload(Order.event))
        .where(*filters)
        .order_by(Order.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(list_query)).scalars().all())
    return items, total_items


async def list_buyer_tickets(
    db: AsyncSession,
    *,
    buyer_id: UUID,
    ticket_status: TicketStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[Ticket], int]:
    """Mengambil daftar seluruh e-ticket milik pembeli (join ke order_items & orders)."""
    filters = [Order.buyer_id == buyer_id]
    if ticket_status is not None:
        filters.append(Ticket.status == ticket_status)

    count_query = (
        select(func.count(Ticket.id))
        .join(OrderItem, Ticket.order_item_id == OrderItem.id)
        .join(Order, OrderItem.order_id == Order.id)
        .where(*filters)
    )
    total_items = int((await db.execute(count_query)).scalar_one())

    offset = (page - 1) * per_page
    list_query = (
        select(Ticket)
        .join(OrderItem, Ticket.order_item_id == OrderItem.id)
        .join(Order, OrderItem.order_id == Order.id)
        .options(
            selectinload(Ticket.ticket_tier),
            selectinload(Ticket.order_item)
            .selectinload(OrderItem.order)
            .selectinload(Order.event),
        )
        .where(*filters)
        .order_by(Ticket.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(list_query)).scalars().all())
    return items, total_items


async def get_ticket_by_id(db: AsyncSession, ticket_id: UUID) -> Ticket | None:
    """Mengambil satu e-ticket beserta informasi order, event, dan tier."""
    query = (
        select(Ticket)
        .options(
            selectinload(Ticket.ticket_tier),
            selectinload(Ticket.order_item)
            .selectinload(OrderItem.order)
            .selectinload(Order.event),
        )
        .where(Ticket.id == ticket_id)
    )
    return (await db.execute(query)).scalar_one_or_none()


async def record_late_payment_idempotent(
    db: AsyncSession,
    *,
    order_id: UUID,
    payment_gateway_ref: str,
    paid_amount: int,
    pg_fee_deducted: int,
) -> bool:
    """
    Menyisipkan entri ke late_payments secara idempoten (ON CONFLICT DO NOTHING).
    Mengembalikan True jika baris baru berhasil disisipkan, False jika sudah pernah tercatat.
    """
    stmt = (
        pg_insert(LatePayment)
        .values(
            order_id=order_id,
            payment_gateway_ref=payment_gateway_ref,
            paid_amount=paid_amount,
            pg_fee_deducted=pg_fee_deducted,
            status=LatePaymentStatus.PENDING_REVIEW,
        )
        .on_conflict_do_nothing(index_elements=["payment_gateway_ref"])
        .returning(LatePayment.id)
    )
    inserted_id = (await db.execute(stmt)).scalar_one_or_none()
    return inserted_id is not None
