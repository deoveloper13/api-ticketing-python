"""Service Admin Operasional: Late-Payment Queue, Platform Settings, & Audit Logs."""

import logging
import math
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AppError
from app.core.redis import enqueue_notification_job
from app.models.enums import EventStatus, LatePaymentStatus, PaymentStatus, TicketStatus
from app.models.operations import AuditLog, LatePayment
from app.models.order import Order, Ticket
from app.models.user import User
from app.repositories import order_repo, setting_repo
from app.schemas.common import PaginationMeta
from app.schemas.operations import (
    AdminLatePaymentItemResponse,
    AdminLatePaymentResolveRequest,
    AuditLogResponse,
    PlatformSettingResponse,
    PlatformSettingUpdateRequest,
)
from app.services.audit_service import record_audit_log

logger = logging.getLogger(__name__)


def _make_pagination_meta(page: int, per_page: int, total_items: int) -> PaginationMeta:
    total_pages = math.ceil(total_items / per_page) if total_items > 0 else 0
    return PaginationMeta(
        page=page,
        per_page=per_page,
        total_items=total_items,
        total_pages=total_pages,
    )


def _to_late_payment_item(lp: LatePayment) -> AdminLatePaymentItemResponse:
    return AdminLatePaymentItemResponse(
        id=lp.id,
        order_id=lp.order_id,
        order_code=lp.order.order_code,
        event_id=lp.order.event_id,
        event_title=lp.order.event.title,
        buyer_email=lp.order.buyer.email,
        payment_gateway_ref=lp.payment_gateway_ref,
        paid_amount=lp.paid_amount,
        pg_fee_deducted=lp.pg_fee_deducted,
        refund_amount=lp.refund_amount,
        status=lp.status,
        resolution_note=lp.resolution_note,
        resolved_by=lp.resolved_by,
        resolved_at=lp.resolved_at,
        created_at=lp.created_at,
        updated_at=lp.updated_at,
    )


async def _load_late_payment(
    db: AsyncSession, late_payment_id: UUID, *, for_update: bool = False
) -> LatePayment | None:
    query = (
        select(LatePayment)
        .options(
            selectinload(LatePayment.order).selectinload(Order.event),
            selectinload(LatePayment.order).selectinload(Order.buyer),
        )
        .where(LatePayment.id == late_payment_id)
    )
    if for_update:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


# ==============================================================================
# 1. ANTREAN ANOMALI PEMBAYARAN TERLAMBAT (LATE PAYMENT QUEUE)
# ==============================================================================


async def list_late_payments(
    db: AsyncSession,
    *,
    status_filter: LatePaymentStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[AdminLatePaymentItemResponse], PaginationMeta]:
    """Mengembalikan antrean anomali pembayaran terlambat untuk ditinjau Admin."""
    filters = []
    if status_filter is not None:
        filters.append(LatePayment.status == status_filter)

    total_items = int(
        (await db.execute(select(func.count(LatePayment.id)).where(*filters))).scalar_one()
    )
    offset = (page - 1) * per_page
    query = (
        select(LatePayment)
        .options(
            selectinload(LatePayment.order).selectinload(Order.event),
            selectinload(LatePayment.order).selectinload(Order.buyer),
        )
        .where(*filters)
        .order_by(LatePayment.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    rows = list((await db.execute(query)).scalars().all())
    return [_to_late_payment_item(r) for r in rows], _make_pagination_meta(
        page, per_page, total_items
    )


async def resolve_late_payment(
    db: AsyncSession,
    *,
    admin_user: User,
    late_payment_id: UUID,
    payload: AdminLatePaymentResolveRequest,
    ip_address: str,
) -> AdminLatePaymentItemResponse:
    """
    Menyelesaikan entri late_payment sesuai SOP 4.1:
    - convert_to_ticket: kunci ticket_tiers, validasi kuota & periode jual, terbitkan tiket.
    - mark_refund_in_progress: hitung refund_amount = paid_amount - pg_fee_deducted.
    - mark_refunded: tandai refund tuntas & ubah orders.payment_status = 'refunded'.
    """
    now = datetime.now(UTC)
    converted_order_id: UUID | None = None
    converted_order_code = ""

    async with db.begin():
        lp = await _load_late_payment(db, late_payment_id, for_update=True)
        if lp is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Entri anomali pembayaran terlambat tidak ditemukan.",
                code="NOT_FOUND",
            )

        order = await order_repo.get_order_by_code(
            db, lp.order.order_code, for_update=True, with_details=True
        )
        if order is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Pesanan terkait tidak ditemukan.",
                code="NOT_FOUND",
            )

        before_status = lp.status.value
        note = payload.resolution_note.strip() if payload.resolution_note else None

        if payload.action == "convert_to_ticket":
            if lp.status != LatePaymentStatus.PENDING_REVIEW:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Hanya anomali berstatus 'pending_review' yang dapat dikonversi ke tiket.",
                    code="CONFLICT",
                )
            if order.event.status != EventStatus.PUBLISHED:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Event sudah tidak berstatus 'published'; lakukan prosedur refund.",
                    code="CONFLICT",
                )

            tier_ids = [item.ticket_tier_id for item in order.items]
            locked_tiers = await order_repo.get_tiers_by_ids(db, tier_ids, for_update=True)

            for item in order.items:
                tier = locked_tiers[item.ticket_tier_id]
                if not (tier.sales_start <= now <= tier.sales_end):
                    raise AppError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=f"Periode penjualan tier '{tier.name}' sudah berakhir; arahkan ke refund.",
                        code="CONFLICT",
                    )
                if tier.quota_available < item.quantity:
                    raise AppError(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            f"Kuota tier '{tier.name}' tidak mencukupi (tersisa "
                            f"{tier.quota_available}); arahkan ke prosedur refund."
                        ),
                        code="INSUFFICIENT_QUOTA",
                    )

            for item in order.items:
                tier = locked_tiers[item.ticket_tier_id]
                tier.quota_sold += item.quantity
                for attendee in item.attendees_snapshot:
                    db.add(
                        Ticket(
                            order_item_id=item.id,
                            ticket_tier_id=tier.id,
                            attendee_name=str(attendee["name"]),
                            attendee_email=str(attendee["email"]),
                            qr_token=uuid4(),
                            status=TicketStatus.VALID,
                        )
                    )

            order.payment_status = PaymentStatus.PAID
            order.paid_at = now
            lp.status = LatePaymentStatus.CONVERTED_TO_TICKET
            lp.resolution_note = note or "Dikonversi manual menjadi tiket sah oleh Admin"
            lp.resolved_by = admin_user.id
            lp.resolved_at = now
            audit_action = "late_payment.converted"
            converted_order_id = order.id
            converted_order_code = order.order_code

        elif payload.action == "mark_refund_in_progress":
            if lp.status != LatePaymentStatus.PENDING_REVIEW:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Hanya anomali berstatus 'pending_review' yang dapat diproses refund.",
                    code="CONFLICT",
                )
            lp.refund_amount = max(0, lp.paid_amount - lp.pg_fee_deducted)
            lp.status = LatePaymentStatus.REFUND_IN_PROGRESS
            lp.resolution_note = note
            audit_action = "late_payment.refund_in_progress"

        else:  # mark_refunded
            if lp.status not in (
                LatePaymentStatus.PENDING_REVIEW,
                LatePaymentStatus.REFUND_IN_PROGRESS,
            ):
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Anomali ini sudah diselesaikan sebelumnya.",
                    code="CONFLICT",
                )
            lp.refund_amount = max(0, lp.paid_amount - lp.pg_fee_deducted)
            lp.status = LatePaymentStatus.REFUNDED
            lp.resolution_note = note
            lp.resolved_by = admin_user.id
            lp.resolved_at = now
            order.payment_status = PaymentStatus.REFUNDED
            audit_action = "late_payment.refunded"

        await db.flush()

        await record_audit_log(
            db,
            actor_id=admin_user.id,
            actor_role=admin_user.role.value,
            action=audit_action,
            entity_type="late_payment",
            entity_id=lp.id,
            before_data={"status": before_status},
            after_data={
                "status": lp.status.value,
                "order_code": order.order_code,
                "refund_amount": lp.refund_amount,
                "resolution_note": lp.resolution_note,
            },
            ip_address=ip_address,
        )

    if converted_order_id is not None:
        try:
            await enqueue_notification_job(
                {
                    "type": "send_eticket",
                    "order_id": str(converted_order_id),
                    "order_code": converted_order_code,
                }
            )
        except Exception:
            logger.warning(
                "Gagal mendorong job e-ticket ke Redis untuk konversi late_payment %s",
                converted_order_code,
            )

    reloaded = await _load_late_payment(db, late_payment_id)
    if reloaded is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Entri anomali tidak ditemukan.",
            code="NOT_FOUND",
        )
    return _to_late_payment_item(reloaded)


# ==============================================================================
# 2. PENGATURAN PLATFORM & JEJAK AUDIT (ADMIN)
# ==============================================================================


async def list_platform_settings(db: AsyncSession) -> list[PlatformSettingResponse]:
    rows = await setting_repo.list_all_settings(db)
    return [PlatformSettingResponse.model_validate(r) for r in rows]


async def update_platform_setting(
    db: AsyncSession,
    *,
    admin_user: User,
    key: str,
    payload: PlatformSettingUpdateRequest,
    ip_address: str,
) -> PlatformSettingResponse:
    """Memperbarui pengaturan platform (misal default_fee_config / pg_fee_config) + audit log."""
    cleaned_key = key.strip()
    if not cleaned_key or len(cleaned_key) > 50:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Kunci pengaturan tidak valid.",
            code="BAD_REQUEST",
        )

    # Validasi dasar untuk kunci finansial agar tidak merusak kalkulasi integer
    if cleaned_key == "default_fee_config":
        for field in ("rate_bps", "min_per_ticket"):
            val = payload.value.get(field)
            if not isinstance(val, int) or val < 0:
                raise AppError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Field '{field}' pada default_fee_config harus berupa integer >= 0.",
                    code="BAD_REQUEST",
                )

    async with db.begin():
        before_val = await setting_repo.get_setting_value(db, cleaned_key, {})
        updated = await setting_repo.upsert_setting(
            db, key=cleaned_key, value=payload.value, updated_by=admin_user.id
        )
        await record_audit_log(
            db,
            actor_id=admin_user.id,
            actor_role=admin_user.role.value,
            action="platform_setting.updated",
            entity_type="platform_setting",
            entity_id=None,
            before_data={"key": cleaned_key, "value": before_val},
            after_data={"key": cleaned_key, "value": updated.value},
            ip_address=ip_address,
        )
        result = PlatformSettingResponse.model_validate(updated)

    return result


async def list_audit_logs(
    db: AsyncSession,
    *,
    entity_type: str | None = None,
    entity_id: UUID | None = None,
    action: str | None = None,
    actor_id: UUID | None = None,
    page: int = 1,
    per_page: int = 50,
) -> tuple[list[AuditLogResponse], PaginationMeta]:
    """Menampilkan jejak audit permanen (read-only) dengan filter fleksibel."""
    filters = []
    if entity_type and entity_type.strip():
        filters.append(AuditLog.entity_type == entity_type.strip())
    if entity_id is not None:
        filters.append(AuditLog.entity_id == entity_id)
    if action and action.strip():
        filters.append(AuditLog.action == action.strip())
    if actor_id is not None:
        filters.append(AuditLog.actor_id == actor_id)

    total_items = int(
        (await db.execute(select(func.count(AuditLog.id)).where(*filters))).scalar_one()
    )
    offset = (page - 1) * per_page
    query = (
        select(AuditLog)
        .where(*filters)
        .order_by(AuditLog.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    rows = list((await db.execute(query)).scalars().all())
    return [AuditLogResponse.model_validate(r) for r in rows], _make_pagination_meta(
        page, per_page, total_items
    )
