"""Service pemrosesan Webhook Payment Gateway idempoten & Simulator Mock PG lokal."""

import json
import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.payment.factory import get_payment_adapter
from app.adapters.payment.mock_adapter import MOCK_SIGNATURE_HEADER, MockPaymentGatewayAdapter
from app.core.config import settings
from app.core.exceptions import AppError
from app.core.redis import enqueue_notification_job
from app.models.enums import PaymentStatus, TicketStatus, UserRole
from app.models.order import Ticket
from app.models.user import User
from app.repositories import order_repo
from app.schemas.order import MockPgSimulateRequest, WebhookOutcomeResponse
from app.services.audit_service import record_audit_log

logger = logging.getLogger(__name__)


async def _try_enqueue_eticket_email(order_id: UUID, order_code: str) -> None:
    """Memasukkan tugas kirim email & render QR ke Redis setelah commit."""
    try:
        await enqueue_notification_job(
            {"type": "send_eticket", "order_id": str(order_id), "order_code": order_code}
        )
    except Exception:
        logger.warning("Gagal mendorong job e-ticket ke Redis untuk order %s", order_code)


async def process_payment_webhook(
    db: AsyncSession,
    *,
    raw_body: bytes,
    headers: Mapping[str, str],
    ip_address: str,
) -> WebhookOutcomeResponse:
    """
    Memproses notifikasi webhook dari Payment Gateway secara aman dan idempoten:
    1. Verifikasi HMAC-SHA256 signature sebelum menyentuh database.
    2. Kunci baris order (SELECT ... FOR UPDATE).
    3. Jika sudah 'paid' -> return 200 'already_paid' tanpa menerbitkan tiket ulang.
    4. Jika sudah 'expired'/'cancelled' -> catat ke late_payments (tanpa terbitkan tiket).
    5. Jika masih 'pending' -> pindahkan quota_locked -> quota_sold, terbitkan tickets,
       commit, lalu antrekan email e-ticket ke Redis.
    """
    adapter = get_payment_adapter()

    # Langkah 1: Wajib verifikasi tanda tangan digital sebelum query DB
    if not adapter.verify_webhook_signature(raw_body, headers):
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tanda tangan digital (signature) webhook tidak valid.",
            code="INVALID_WEBHOOK_SIGNATURE",
        )

    try:
        raw_payload = json.loads(raw_body.decode("utf-8"))
        event = adapter.parse_webhook_payload(raw_payload)
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, ValueError) as exc:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Format payload webhook tidak valid.",
            code="BAD_REQUEST",
        ) from exc

    if event.status.lower() != "settled":
        return WebhookOutcomeResponse(order_code=event.order_code, outcome="ignored")

    settled_order_id: UUID | None = None
    outcome: str = "paid"

    async with db.begin():
        order = await order_repo.get_order_by_code(
            db, event.order_code, for_update=True, with_details=True
        )
        if order is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Pesanan '{event.order_code}' tidak ditemukan.",
                code="NOT_FOUND",
            )

        # Kasus A: Idempotensi — sudah pernah lunas sebelumnya
        if order.payment_status == PaymentStatus.PAID:
            outcome = "already_paid"

        # Kasus B: Pembayaran terlambat (order sudah expired / cancelled)
        elif order.payment_status in (PaymentStatus.EXPIRED, PaymentStatus.CANCELLED):
            inserted = await order_repo.record_late_payment_idempotent(
                db,
                order_id=order.id,
                payment_gateway_ref=event.payment_gateway_ref,
                paid_amount=event.paid_amount,
                pg_fee_deducted=event.pg_fee_actual,
            )
            if inserted:
                await record_audit_log(
                    db,
                    actor_id=None,
                    actor_role="system",
                    action="late_payment.recorded",
                    entity_type="order",
                    entity_id=order.id,
                    before_data={"payment_status": order.payment_status.value},
                    after_data={
                        "payment_gateway_ref": event.payment_gateway_ref,
                        "paid_amount": event.paid_amount,
                    },
                    ip_address=ip_address,
                )
            outcome = "late_payment_recorded"

        # Kasus C: Pelunasan normal dari status pending
        elif order.payment_status == PaymentStatus.PENDING:
            if event.paid_amount < order.total_amount:
                raise AppError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Nominal pembayaran lebih kecil dari total tagihan pesanan.",
                    code="BAD_REQUEST",
                )

            tier_ids = [item.ticket_tier_id for item in order.items]
            locked_tiers = await order_repo.get_tiers_by_ids(db, tier_ids, for_update=True)

            tickets_created = 0
            for item in order.items:
                tier = locked_tiers[item.ticket_tier_id]
                tier.quota_locked = max(0, tier.quota_locked - item.quantity)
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
                    tickets_created += 1

            order.payment_status = PaymentStatus.PAID
            order.paid_at = event.paid_at
            if not order.payment_gateway_ref:
                order.payment_gateway_ref = event.payment_gateway_ref

            await record_audit_log(
                db,
                actor_id=None,
                actor_role="system",
                action="order.paid",
                entity_type="order",
                entity_id=order.id,
                before_data={"payment_status": PaymentStatus.PENDING.value},
                after_data={
                    "payment_status": PaymentStatus.PAID.value,
                    "payment_gateway_ref": order.payment_gateway_ref,
                    "tickets_created": tickets_created,
                },
                ip_address=ip_address,
            )
            settled_order_id = order.id
            outcome = "paid"

        else:
            # Misalnya sudah refunded
            outcome = "ignored"

    if settled_order_id is not None:
        await _try_enqueue_eticket_email(settled_order_id, event.order_code)

    return WebhookOutcomeResponse(order_code=event.order_code, outcome=outcome)  # type: ignore[arg-type]


async def simulate_mock_payment(
    db: AsyncSession,
    *,
    current_user: User,
    payload: MockPgSimulateRequest,
    ip_address: str,
) -> WebhookOutcomeResponse:
    """
    Simulator pembayaran khusus lingkungan APP_ENV=development & PG_PROVIDER=mock.
    Menandatangani payload dengan HMAC-SHA256 asli lalu memanggil process_payment_webhook().
    """
    adapter = get_payment_adapter()
    if not settings.is_development or not isinstance(adapter, MockPaymentGatewayAdapter):
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Endpoint simulator tidak tersedia pada lingkungan ini.",
            code="NOT_FOUND",
        )

    # Jalankan pengecekan & (jika late_payment) pembatalan expiry di transaksi eksplisit
    # agar sesi db bersih sebelum process_payment_webhook membuka transaksi baru.
    order_code_value = ""
    pg_ref = ""
    total_amount_value = 0
    pg_fee_value = 0

    async with db.begin():
        order = await order_repo.get_order_by_code(
            db,
            payload.order_code,
            for_update=(payload.scenario == "late_payment"),
            with_details=(payload.scenario == "late_payment"),
        )
        if order is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Pesanan tidak ditemukan.",
                code="NOT_FOUND",
            )
        if order.buyer_id != current_user.id and current_user.role != UserRole.ADMIN:
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Anda tidak memiliki izin menyimulasikan pembayaran pesanan ini.",
                code="FORBIDDEN",
            )

        if payload.scenario == "late_payment" and order.payment_status == PaymentStatus.PENDING:
            tier_ids = [item.ticket_tier_id for item in order.items]
            locked_tiers = await order_repo.get_tiers_by_ids(db, tier_ids, for_update=True)
            for item in order.items:
                tier = locked_tiers[item.ticket_tier_id]
                tier.quota_locked = max(0, tier.quota_locked - item.quantity)
            order.payment_status = PaymentStatus.EXPIRED

        order_code_value = order.order_code
        pg_ref = order.payment_gateway_ref or f"MOCK-PG-{order.order_code}"
        total_amount_value = order.total_amount
        pg_fee_value = order.pg_fee

    webhook_dict = {
        "order_code": order_code_value,
        "payment_gateway_ref": pg_ref,
        "status": "settled",
        "paid_amount": total_amount_value,
        "pg_fee_actual": pg_fee_value,
        "paid_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    raw_body = json.dumps(webhook_dict).encode("utf-8")
    signature = adapter.sign_payload(raw_body)
    headers = {MOCK_SIGNATURE_HEADER: signature}

    first_result = await process_payment_webhook(
        db, raw_body=raw_body, headers=headers, ip_address=ip_address
    )
    if payload.scenario == "duplicate_paid":
        # Tembak webhook kedua kali untuk membuktikan idempotensi ('already_paid')
        return await process_payment_webhook(
            db, raw_body=raw_body, headers=headers, ip_address=ip_address
        )
    return first_result
