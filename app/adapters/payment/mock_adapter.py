"""Implementasi Mock Payment Gateway lokal dengan verifikasi HMAC-SHA256 asli."""

import hashlib
import hmac
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.adapters.payment.base import (
    CreatedInvoice,
    NormalizedWebhookEvent,
    PaymentGatewayAdapter,
)
from app.core.config import settings

MOCK_SIGNATURE_HEADER = "x-pg-signature"


class MockPaymentGatewayAdapter(PaymentGatewayAdapter):
    """
    Simulator Payment Gateway untuk pengembangan dan pengujian lokal Fase 1.
    Menggunakan HMAC-SHA256 agar alur verifikasi signature webhook tetap realistis.
    """

    def __init__(self, webhook_secret: str, frontend_base_url: str) -> None:
        self._webhook_secret = webhook_secret.encode("utf-8")
        self._frontend_base_url = frontend_base_url.rstrip("/")

    def sign_payload(self, raw_body: bytes) -> str:
        """Menghasilkan hex digest HMAC-SHA256 untuk payload webhook."""
        return hmac.new(self._webhook_secret, raw_body, hashlib.sha256).hexdigest()

    async def create_invoice(
        self,
        *,
        order_code: str,
        total_amount: int,
        payment_method: str,
        expires_at: datetime,
    ) -> CreatedInvoice:
        # Di mode mock tidak ada panggilan HTTP eksternal; referensi tetap unik per order_code
        _ = (total_amount, payment_method)
        return CreatedInvoice(
            payment_gateway_ref=f"MOCK-PG-{order_code}",
            payment_url=f"{self._frontend_base_url}/mock-pay/{order_code}",
            expires_at=expires_at,
        )

    def verify_webhook_signature(self, raw_body: bytes, headers: Mapping[str, str]) -> bool:
        # Ambil header secara case-insensitive
        provided_signature = ""
        for key, value in headers.items():
            if key.lower() == MOCK_SIGNATURE_HEADER:
                provided_signature = value.strip()
                break

        if not provided_signature:
            return False

        expected_signature = self.sign_payload(raw_body)
        return hmac.compare_digest(expected_signature, provided_signature)

    def parse_webhook_payload(self, payload: dict[str, Any]) -> NormalizedWebhookEvent:
        paid_at_raw = payload["paid_at"]
        paid_at = (
            datetime.fromisoformat(paid_at_raw.replace("Z", "+00:00"))
            if isinstance(paid_at_raw, str)
            else paid_at_raw
        )
        return NormalizedWebhookEvent(
            order_code=str(payload["order_code"]),
            payment_gateway_ref=str(payload["payment_gateway_ref"]),
            status=str(payload["status"]),
            paid_amount=int(payload["paid_amount"]),
            pg_fee_actual=int(payload.get("pg_fee_actual", 0)),
            paid_at=paid_at,
        )


def build_mock_adapter() -> MockPaymentGatewayAdapter:
    """Helper membuat instance MockPaymentGatewayAdapter dari konfigurasi aktif."""
    return MockPaymentGatewayAdapter(
        webhook_secret=settings.pg_webhook_secret,
        frontend_base_url=settings.frontend_base_url,
    )
