"""Expiration Worker: melepas quota_locked dari pesanan pending yang melewati expires_at."""

import asyncio
import logging
from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.database import async_session_factory
from app.models.enums import PaymentStatus
from app.models.order import Order
from app.repositories import order_repo

logger = logging.getLogger(__name__)


async def release_expired_orders_once(batch_size: int = 100) -> int:
    """
    Memproses satu batch pesanan kedaluwarsa secara atomik tanpa memblokir transaksi lain:
    - Memanfaatkan partial index ix_orders_pending_expires_at.
    - Menggunakan FOR UPDATE SKIP LOCKED agar tidak bentrok dengan webhook aktif.
    - Mengunci ticket_tiers secara terurut (ORDER BY id ASC) untuk mencegah deadlock.
    Mengembalikan jumlah pesanan yang diubah menjadi 'expired'.
    """
    now = datetime.now(UTC)

    async with async_session_factory() as db:
        async with db.begin():
            query = (
                select(Order)
                .options(selectinload(Order.items))
                .where(
                    Order.payment_status == PaymentStatus.PENDING,
                    Order.expires_at <= now,
                )
                .order_by(Order.expires_at.asc())
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
            expired_orders = list((await db.execute(query)).scalars().all())
            if not expired_orders:
                return 0

            # Hitung total kuota terkunci yang harus dilepaskan per ticket_tier_id
            release_qty_by_tier: dict[UUID, int] = defaultdict(int)
            for order in expired_orders:
                for item in order.items:
                    release_qty_by_tier[item.ticket_tier_id] += item.quantity

            locked_tiers = await order_repo.get_tiers_by_ids(
                db, list(release_qty_by_tier.keys()), for_update=True
            )
            for tier_id, qty_to_release in release_qty_by_tier.items():
                tier = locked_tiers.get(tier_id)
                if tier is not None:
                    tier.quota_locked = max(0, tier.quota_locked - qty_to_release)

            for order in expired_orders:
                order.payment_status = PaymentStatus.EXPIRED

            return len(expired_orders)


async def run_expiration_loop(
    stop_event: asyncio.Event,
    *,
    interval_seconds: int = 60,
) -> None:
    """Menjalankan Expiration Worker secara berkala setiap 1 menit hingga dihentikan."""
    logger.info("Expiration Worker aktif (interval=%ds)", interval_seconds)

    while not stop_event.is_set():
        try:
            # Jika masih ada backlog penuh (100 order), kuras sampai habis sebelum tidur
            while not stop_event.is_set():
                released = await release_expired_orders_once(batch_size=100)
                if released > 0:
                    logger.info("Expiration Worker melepas %d pesanan kedaluwarsa", released)
                if released < 100:
                    break
        except Exception:
            logger.exception("Terjadi error saat menjalankan Expiration Worker")

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except TimeoutError:
            continue

    logger.info("Expiration Worker berhenti dengan rapi")
