"""Interface abstrak Payment Gateway agar service layer tidak terikat vendor tertentu."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class CreatedInvoice:
    """Hasil pembuatan invoice pembayaran dari Payment Gateway."""

    payment_gateway_ref: str
    payment_url: str
    expires_at: datetime


@dataclass(frozen=True)
class NormalizedWebhookEvent:
    """Payload webhook yang sudah dinormalisasi dari format vendor apa pun."""

    order_code: str
    payment_gateway_ref: str
    status: str  # contoh: 'settled', 'failed', 'expired'
    paid_amount: int
    pg_fee_actual: int
    paid_at: datetime


class PaymentGatewayAdapter(ABC):
    """Kontrak wajib bagi seluruh implementasi Payment Gateway (Mock, Midtrans, Xendit)."""

    @abstractmethod
    async def create_invoice(
        self,
        *,
        order_code: str,
        total_amount: int,
        payment_method: str,
        expires_at: datetime,
    ) -> CreatedInvoice:
        """Membuat tagihan pembayaran baru dan mengembalikan referensi & URL bayar."""

    @abstractmethod
    def verify_webhook_signature(self, raw_body: bytes, headers: Mapping[str, str]) -> bool:
        """Memverifikasi tanda tangan digital webhook menggunakan constant-time compare."""

    @abstractmethod
    def parse_webhook_payload(self, payload: dict[str, Any]) -> NormalizedWebhookEvent:
        """Mengubah payload JSON vendor menjadi objek NormalizedWebhookEvent."""
