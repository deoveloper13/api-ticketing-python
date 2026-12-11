"""Notification & QR Worker: merender QR Code e-ticket dari Redis queue dan mengirim email SMTP."""

import asyncio
import html
import io
import json
import logging
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from uuid import UUID

import aiosmtplib
import segno
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.redis import NOTIFICATION_QUEUE_KEY, get_redis
from app.models.order import Order, OrderItem

logger = logging.getLogger(__name__)


def _render_qr_png(qr_token: str) -> bytes:
    """Merender qr_token (UUIDv4) menjadi gambar PNG QR Code di memori."""
    qr = segno.make(qr_token, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=6, border=2)
    return buf.getvalue()


def _build_eticket_email(order: Order) -> MIMEMultipart:
    """Menyusun email HTML invoice + lampiran gambar QR Code inline untuk seluruh tiket."""
    message = MIMEMultipart("related")
    message["From"] = settings.smtp_from
    message["To"] = order.buyer.email
    message["Subject"] = f"E-Ticket Anda — {order.event.title} ({order.order_code})"

    ticket_blocks: list[str] = []
    qr_images: list[tuple[str, bytes, str]] = []

    ticket_index = 0
    for item in order.items:
        for ticket in item.tickets:
            ticket_index += 1
            cid = f"qr_{ticket_index}"
            png_bytes = _render_qr_png(str(ticket.qr_token))
            qr_images.append((cid, png_bytes, f"ticket-{ticket_index}.png"))

            ticket_blocks.append(
                f"""
                <div style="border:1px solid #e5e7eb;border-radius:8px;padding:16px;margin:12px 0;">
                  <p style="margin:0 0 4px;"><strong>{html.escape(ticket.attendee_name)}</strong>
                    ({html.escape(ticket.attendee_email)})</p>
                  <p style="margin:0 0 8px;color:#4b5563;">Kategori: {html.escape(item.ticket_tier.name)}</p>
                  <img src="cid:{cid}" alt="QR Code Tiket" style="width:180px;height:180px;" />
                  <p style="margin:8px 0 0;font-family:monospace;font-size:12px;color:#6b7280;">
                    Kode Manual: {ticket.qr_token}
                  </p>
                </div>
                """
            )

    html_body = f"""
    <html>
      <body style="font-family:sans-serif;color:#111827;max-width:600px;margin:0 auto;">
        <h2>Pembayaran Berhasil — E-Ticket Anda Siap!</h2>
        <p>Halo <strong>{html.escape(order.buyer.name)}</strong>,</p>
        <p>Terima kasih telah memesan tiket untuk <strong>{html.escape(order.event.title)}</strong>.</p>
        <ul>
          <li><strong>Kode Invoice:</strong> {html.escape(order.order_code)}</li>
          <li><strong>Lokasi:</strong> {html.escape(order.event.venue_name)}</li>
          <li><strong>Total Dibayar:</strong> Rp {order.total_amount:,}</li>
        </ul>
        <p>Tunjukkan QR Code di bawah ini kepada panitia saat check-in di pintu masuk:</p>
        {''.join(ticket_blocks)}
      </body>
    </html>
    """
    message.attach(MIMEText(html_body, "html", "utf-8"))

    for cid, png_bytes, filename in qr_images:
        img = MIMEImage(png_bytes, _subtype="png")
        img.add_header("Content-ID", f"<{cid}>")
        img.add_header("Content-Disposition", "inline", filename=filename)
        message.attach(img)

    return message


async def _send_email_with_retry(message: MIMEMultipart, *, max_attempts: int = 3) -> None:
    """Mengirim email via SMTP async dengan retry exponential backoff (1s, 2s, 4s)."""
    for attempt in range(1, max_attempts + 1):
        try:
            await aiosmtplib.send(
                message,
                hostname=settings.smtp_host,
                port=settings.smtp_port,
                username=settings.smtp_username or None,
                password=settings.smtp_password or None,
                start_tls=settings.smtp_use_tls,
                timeout=15,
            )
            return
        except Exception:
            if attempt == max_attempts:
                raise
            backoff_seconds = 2 ** (attempt - 1)
            logger.warning(
                "Pengiriman SMTP gagal (percobaan %d/%d), ulangi dalam %ds...",
                attempt,
                max_attempts,
                backoff_seconds,
            )
            await asyncio.sleep(backoff_seconds)


async def process_notification_job(raw_job: str) -> None:
    """Memproses satu payload job pengiriman e-ticket dari antrean Redis."""
    job = json.loads(raw_job)
    order_id = UUID(str(job["order_id"]))

    async with async_session_factory() as db:
        query = (
            select(Order)
            .options(
                selectinload(Order.buyer),
                selectinload(Order.event),
                selectinload(Order.items).selectinload(OrderItem.ticket_tier),
                selectinload(Order.items).selectinload(OrderItem.tickets),
            )
            .where(Order.id == order_id)
        )
        order = (await db.execute(query)).scalar_one_or_none()

    if order is None:
        logger.warning("Notification Worker: order %s tidak ditemukan, lewati job", order_id)
        return

    email_message = _build_eticket_email(order)
    await _send_email_with_retry(email_message)
    logger.info("E-ticket berhasil dikirim ke %s untuk order %s", order.buyer.email, order.order_code)


async def run_notification_loop(stop_event: asyncio.Event) -> None:
    """Consumer loop yang memantau antrean Redis untuk pengiriman email & QR e-ticket."""
    logger.info("Notification & QR Worker aktif (queue=%s)", NOTIFICATION_QUEUE_KEY)
    redis_client = get_redis()

    while not stop_event.is_set():
        try:
            popped = await redis_client.blpop(NOTIFICATION_QUEUE_KEY, timeout=5)
            if popped is None:
                continue
            _queue_name, raw_job = popped
            await process_notification_job(raw_job)
        except Exception:
            logger.exception("Terjadi error saat memproses job Notification Worker")
            await asyncio.sleep(2)

    logger.info("Notification & QR Worker berhenti dengan rapi")
