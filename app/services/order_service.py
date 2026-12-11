"""Service layer untuk Preview Checkout, Pembuatan Order (Ticket Locking 15m), Cancel, & E-Ticket."""

import logging
import math
import secrets
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.payment.factory import get_payment_adapter
from app.core.exceptions import AppError
from app.core.redis import enqueue_notification_job
from app.models.enums import EventStatus, PaymentMethod, PaymentStatus, TicketStatus, UserRole
from app.models.order import Order, OrderItem, Ticket
from app.models.user import User
from app.repositories import event_repo, order_repo, setting_repo
from app.schemas.common import PaginationMeta
from app.schemas.order import (
    AttendeeInput,
    OrderCreateRequest,
    OrderDetailResponse,
    OrderItemResponse,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderResponse,
    TicketResponse,
)
from app.services.pricing_service import PricedLineItem, calculate_order_pricing

logger = logging.getLogger(__name__)

ORDER_LOCK_MINUTES = 15


def _make_pagination_meta(page: int, per_page: int, total_items: int) -> PaginationMeta:
    total_pages = math.ceil(total_items / per_page) if total_items > 0 else 0
    return PaginationMeta(
        page=page,
        per_page=per_page,
        total_items=total_items,
        total_pages=total_pages,
    )


def _generate_order_code(now: datetime) -> str:
    """Menghasilkan kode invoice unik yang mudah dibaca, misal: INV-20261210-A1B2C3."""
    date_part = now.strftime("%Y%m%d")
    random_part = secrets.token_hex(3).upper()
    return f"INV-{date_part}-{random_part}"


def _to_order_response(order: Order) -> OrderResponse:
    return OrderResponse(
        id=order.id,
        order_code=order.order_code,
        event_id=order.event_id,
        event_title=order.event.title,
        fee_model=order.fee_model,
        subtotal_amount=order.subtotal_amount,
        platform_fee=order.platform_fee,
        pg_fee=order.pg_fee,
        total_amount=order.total_amount,
        payment_method=order.payment_method,
        payment_status=order.payment_status,
        payment_gateway_ref=order.payment_gateway_ref,
        payment_url=order.payment_url,
        expires_at=order.expires_at,
        paid_at=order.paid_at,
        created_at=order.created_at,
    )


def _to_ticket_response(ticket: Ticket) -> TicketResponse:
    order = ticket.order_item.order
    event = order.event
    return TicketResponse(
        id=ticket.id,
        order_code=order.order_code,
        event_id=event.id,
        event_title=event.title,
        venue_name=event.venue_name,
        start_time=event.start_time,
        tier_name=ticket.ticket_tier.name,
        attendee_name=ticket.attendee_name,
        attendee_email=ticket.attendee_email,
        qr_token=ticket.qr_token,
        status=ticket.status,
        checked_in_at=ticket.checked_in_at,
    )


def _to_order_detail_response(order: Order) -> OrderDetailResponse:
    base = _to_order_response(order)
    item_responses: list[OrderItemResponse] = []
    ticket_responses: list[TicketResponse] = []

    for item in order.items:
        attendees = [AttendeeInput.model_validate(a) for a in item.attendees_snapshot]
        item_responses.append(
            OrderItemResponse(
                id=item.id,
                ticket_tier_id=item.ticket_tier_id,
                tier_name=item.ticket_tier.name,
                quantity=item.quantity,
                unit_price=item.unit_price,
                attendees_snapshot=attendees,
            )
        )
        for ticket in item.tickets:
            ticket_responses.append(
                TicketResponse(
                    id=ticket.id,
                    order_code=order.order_code,
                    event_id=order.event_id,
                    event_title=order.event.title,
                    venue_name=order.event.venue_name,
                    start_time=order.event.start_time,
                    tier_name=item.ticket_tier.name,
                    attendee_name=ticket.attendee_name,
                    attendee_email=ticket.attendee_email,
                    qr_token=ticket.qr_token,
                    status=ticket.status,
                    checked_in_at=ticket.checked_in_at,
                )
            )

    return OrderDetailResponse(
        **base.model_dump(),
        items=item_responses,
        tickets=ticket_responses,
    )


async def _try_enqueue_eticket_email(order_id: UUID, order_code: str) -> None:
    """Memasukkan job email/QR ke Redis secara best-effort (tidak menggagalkan transaksi lunas)."""
    try:
        await enqueue_notification_job(
            {"type": "send_eticket", "order_id": str(order_id), "order_code": order_code}
        )
    except Exception:
        logger.warning("Gagal mendorong job e-ticket ke Redis untuk order %s", order_code)


# ==============================================================================
# 1. PREVIEW BIAYA CHECKOUT
# ==============================================================================


async def preview_order(
    db: AsyncSession, payload: OrderPreviewRequest
) -> OrderPreviewResponse:
    """Menghitung simulasi biaya di sisi server tanpa mengunci kuota."""
    event = await event_repo.get_event_by_id(db, payload.event_id)
    if event is None or event.status != EventStatus.PUBLISHED:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event tidak ditemukan atau belum tayang.",
            code="NOT_FOUND",
        )

    qty_by_tier: dict[UUID, int] = defaultdict(int)
    for item in payload.items:
        qty_by_tier[item.ticket_tier_id] += item.quantity

    tiers_map = await order_repo.get_tiers_by_ids(db, list(qty_by_tier.keys()), for_update=False)

    priced_items: list[PricedLineItem] = []
    for tier_id, qty in qty_by_tier.items():
        tier = tiers_map.get(tier_id)
        if tier is None or tier.event_id != event.id:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Salah satu kategori tiket tidak ditemukan pada event ini.",
                code="BAD_REQUEST",
            )
        priced_items.append(PricedLineItem(unit_price=tier.price, quantity=qty))

    pg_fee_cfg = await setting_repo.get_setting_value(
        db, "pg_fee_config", setting_repo.DEFAULT_PG_FEE_CONFIG
    )
    pricing = calculate_order_pricing(
        items=priced_items,
        fee_model=event.fee_model,
        platform_fee_rate_bps=event.platform_fee_rate_bps,
        platform_fee_min_per_ticket=event.platform_fee_min_per_ticket,
        pg_fee_config=pg_fee_cfg,
        payment_method=payload.payment_method,
        strict_payment_method=False,
    )

    return OrderPreviewResponse(
        fee_model=pricing.fee_model,
        subtotal_amount=pricing.subtotal_amount,
        platform_fee=pricing.platform_fee,
        pg_fee=pricing.pg_fee,
        total_amount=pricing.total_amount,
        available_payment_methods=pricing.available_payment_methods,
    )


# ==============================================================================
# 2. CHECKOUT & TICKET LOCKING 15 MENIT (ANTI-OVERSELLING)
# ==============================================================================


async def create_order(
    db: AsyncSession,
    *,
    buyer: User,
    payload: OrderCreateRequest,
    idempotency_key: str | None = None,
) -> OrderResponse:
    """
    Membuat pesanan baru dengan penguncian baris ticket_tiers (ORDER BY id ASC FOR UPDATE).
    - Event Gratis (Rp 0): langsung 'paid' & menerbitkan tickets tanpa PG.
    - Event Berbayar: menambah quota_locked selama 15 menit, COMMIT transaksi DB,
      baru memanggil PaymentGatewayAdapter.create_invoice().
    """
    cleaned_idempotency = idempotency_key.strip() if idempotency_key else None

    # Gabungkan item jika pembeli mengirim ticket_tier_id yang sama di lebih dari 1 baris
    qty_by_tier: dict[UUID, int] = defaultdict(int)
    attendees_by_tier: dict[UUID, list[dict[str, str]]] = defaultdict(list)
    for item in payload.items:
        qty_by_tier[item.ticket_tier_id] += item.quantity
        for attendee in item.attendees:
            attendees_by_tier[item.ticket_tier_id].append(
                {"name": attendee.name.strip(), "email": str(attendee.email).strip().lower()}
            )

    sorted_tier_ids = sorted(qty_by_tier.keys())
    now = datetime.now(UTC)

    # --- TRANSAKSI 1: Cek idempotensi, kunci kuota tiket, & simpan order (COMMIT sebelum panggil PG) ---
    existing_response: OrderResponse | None = None
    is_free_order = False
    created_order_id: UUID | None = None
    created_order_code = ""
    created_total_amount = 0
    created_expires_at = now

    async with db.begin():
        if cleaned_idempotency:
            existing_order = await order_repo.get_order_by_idempotency_key(
                db, idempotency_key=cleaned_idempotency, buyer_id=buyer.id
            )
            if existing_order is not None:
                existing_response = _to_order_response(existing_order)

        if existing_response is None:
            event = await event_repo.get_event_by_id(db, payload.event_id)
            if event is None or event.status != EventStatus.PUBLISHED:
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Event tidak ditemukan atau belum tayang.",
                    code="NOT_FOUND",
                )

            # Kunci baris ticket_tiers secara menaik (ORDER BY id ASC FOR UPDATE) -> anti-deadlock
            locked_tiers = await order_repo.get_tiers_by_ids(db, sorted_tier_ids, for_update=True)

            priced_items: list[PricedLineItem] = []
            for idx, tier_id in enumerate(sorted_tier_ids):
                tier = locked_tiers.get(tier_id)
                if tier is None or tier.event_id != event.id:
                    raise AppError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Kategori tiket tidak ditemukan pada event ini.",
                        code="BAD_REQUEST",
                    )

                if not (tier.sales_start <= now <= tier.sales_end):
                    raise AppError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Periode penjualan untuk tiket '{tier.name}' sedang tidak aktif.",
                        code="BAD_REQUEST",
                    )

                requested_qty = qty_by_tier[tier_id]
                if tier.quota_available < requested_qty:
                    raise AppError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Kuota tiket '{tier.name}' tidak mencukupi.",
                        code="INSUFFICIENT_QUOTA",
                        errors=[
                            {
                                "field": f"items.{idx}.quantity",
                                "message": f"Tersisa {tier.quota_available} tiket",
                            }
                        ],
                    )
                priced_items.append(PricedLineItem(unit_price=tier.price, quantity=requested_qty))

            pg_fee_cfg = await setting_repo.get_setting_value(
                db, "pg_fee_config", setting_repo.DEFAULT_PG_FEE_CONFIG
            )
            pricing = calculate_order_pricing(
                items=priced_items,
                fee_model=event.fee_model,
                platform_fee_rate_bps=event.platform_fee_rate_bps,
                platform_fee_min_per_ticket=event.platform_fee_min_per_ticket,
                pg_fee_config=pg_fee_cfg,
                payment_method=payload.payment_method,
                strict_payment_method=True,
            )

            is_free_order = pricing.subtotal_amount == 0
            order_code = _generate_order_code(now)
            expires_at = now if is_free_order else now + timedelta(minutes=ORDER_LOCK_MINUTES)

            order = Order(
                buyer_id=buyer.id,
                event_id=event.id,
                order_code=order_code,
                fee_model=pricing.fee_model,
                subtotal_amount=pricing.subtotal_amount,
                platform_fee=pricing.platform_fee,
                pg_fee=pricing.pg_fee,
                total_amount=pricing.total_amount,
                payment_method=PaymentMethod.FREE if is_free_order else payload.payment_method,
                payment_status=PaymentStatus.PAID if is_free_order else PaymentStatus.PENDING,
                idempotency_key=cleaned_idempotency,
                expires_at=expires_at,
                paid_at=now if is_free_order else None,
            )
            db.add(order)
            await db.flush()

            for tier_id in sorted_tier_ids:
                tier = locked_tiers[tier_id]
                qty = qty_by_tier[tier_id]
                attendees_snapshot = attendees_by_tier[tier_id]

                order_item = OrderItem(
                    order_id=order.id,
                    ticket_tier_id=tier.id,
                    quantity=qty,
                    unit_price=tier.price,
                    attendees_snapshot=attendees_snapshot,
                )
                db.add(order_item)
                await db.flush()

                if is_free_order:
                    # Event gratis: langsung masuk quota_sold & terbitkan e-ticket
                    tier.quota_sold += qty
                    for attendee in attendees_snapshot:
                        db.add(
                            Ticket(
                                order_item_id=order_item.id,
                                ticket_tier_id=tier.id,
                                attendee_name=attendee["name"],
                                attendee_email=attendee["email"],
                                qr_token=uuid4(),
                                status=TicketStatus.VALID,
                            )
                        )
                else:
                    # Event berbayar: kunci kuota sementara 15 menit
                    tier.quota_locked += qty

            created_order_id = order.id
            created_order_code = order.order_code
            created_total_amount = order.total_amount
            created_expires_at = order.expires_at

    if existing_response is not None:
        return existing_response

    # --- DI LUAR TRANSAKSI LOCKING: Panggil PG (berbayar) atau antrekan email (gratis) ---
    if is_free_order and created_order_id is not None:
        await _try_enqueue_eticket_email(created_order_id, created_order_code)
    else:
        adapter = get_payment_adapter()
        invoice = await adapter.create_invoice(
            order_code=created_order_code,
            total_amount=created_total_amount,
            payment_method=payload.payment_method.value,
            expires_at=created_expires_at,
        )
        async with db.begin():
            locked_order = await order_repo.get_order_by_code(
                db, created_order_code, for_update=True
            )
            if locked_order is not None:
                locked_order.payment_gateway_ref = invoice.payment_gateway_ref
                locked_order.payment_url = invoice.payment_url

    loaded_order = await order_repo.get_order_by_code(db, created_order_code)
    if loaded_order is None:
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memuat pesanan yang baru dibuat.",
            code="INTERNAL_SERVER_ERROR",
        )
    return _to_order_response(loaded_order)


# ==============================================================================
# 3. RIWAYAT PESANAN, PEMBATALAN PENDING, & E-TICKET PEMBELI
# ==============================================================================


async def list_my_orders(
    db: AsyncSession,
    *,
    buyer: User,
    payment_status: PaymentStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[OrderResponse], PaginationMeta]:
    """Mengembalikan riwayat pesanan milik pembeli aktif."""
    orders, total_items = await order_repo.list_buyer_orders(
        db,
        buyer_id=buyer.id,
        payment_status=payment_status,
        page=page,
        per_page=per_page,
    )
    return [_to_order_response(o) for o in orders], _make_pagination_meta(
        page, per_page, total_items
    )


async def get_order_detail(
    db: AsyncSession,
    *,
    current_user: User,
    order_code: str,
) -> OrderDetailResponse:
    """Mengembalikan detail pesanan + item + tiket (khusus pemilik pesanan atau Admin)."""
    order = await order_repo.get_order_by_code(db, order_code, with_details=True)
    if order is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pesanan tidak ditemukan.",
            code="NOT_FOUND",
        )
    if order.buyer_id != current_user.id and current_user.role != UserRole.ADMIN:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak memiliki izin untuk melihat pesanan ini.",
            code="FORBIDDEN",
        )
    return _to_order_detail_response(order)


async def cancel_pending_order(
    db: AsyncSession,
    *,
    buyer: User,
    order_code: str,
) -> OrderResponse:
    """
    Membatalkan pesanan berstatus 'pending' (misal pembeli ingin ganti metode bayar)
    dan langsung melepaskan quota_locked secara atomik.
    """
    async with db.begin():
        order = await order_repo.get_order_by_code(
            db, order_code, for_update=True, with_details=True
        )
        if order is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Pesanan tidak ditemukan.",
                code="NOT_FOUND",
            )
        if order.buyer_id != buyer.id:
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Anda tidak memiliki izin untuk membatalkan pesanan ini.",
                code="FORBIDDEN",
            )
        if order.payment_status != PaymentStatus.PENDING:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Hanya pesanan berstatus 'pending' yang dapat dibatalkan.",
                code="ORDER_NOT_CANCELLABLE",
            )

        tier_ids = [item.ticket_tier_id for item in order.items]
        locked_tiers = await order_repo.get_tiers_by_ids(db, tier_ids, for_update=True)
        for item in order.items:
            tier = locked_tiers[item.ticket_tier_id]
            tier.quota_locked = max(0, tier.quota_locked - item.quantity)

        order.payment_status = PaymentStatus.CANCELLED

    loaded = await order_repo.get_order_by_code(db, order_code)
    if loaded is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pesanan tidak ditemukan.",
            code="NOT_FOUND",
        )
    return _to_order_response(loaded)


async def list_my_tickets(
    db: AsyncSession,
    *,
    buyer: User,
    ticket_status: TicketStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[TicketResponse], PaginationMeta]:
    """Mengembalikan seluruh e-ticket milik pembeli aktif."""
    tickets, total_items = await order_repo.list_buyer_tickets(
        db,
        buyer_id=buyer.id,
        ticket_status=ticket_status,
        page=page,
        per_page=per_page,
    )
    return [_to_ticket_response(t) for t in tickets], _make_pagination_meta(
        page, per_page, total_items
    )


async def get_ticket_detail(
    db: AsyncSession,
    *,
    current_user: User,
    ticket_id: UUID,
) -> TicketResponse:
    """Mengembalikan detail satu e-ticket termasuk qr_token (pemilik atau Admin)."""
    ticket = await order_repo.get_ticket_by_id(db, ticket_id)
    if ticket is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="E-ticket tidak ditemukan.",
            code="NOT_FOUND",
        )
    owner_id = ticket.order_item.order.buyer_id
    if owner_id != current_user.id and current_user.role != UserRole.ADMIN:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak memiliki izin untuk mengakses e-ticket ini.",
            code="FORBIDDEN",
        )
    return _to_ticket_response(ticket)
