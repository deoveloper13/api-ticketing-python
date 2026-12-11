"""Factory pemilihan PaymentGatewayAdapter berdasarkan variabel PG_PROVIDER."""

from functools import lru_cache

from app.adapters.payment.base import PaymentGatewayAdapter
from app.adapters.payment.mock_adapter import build_mock_adapter
from app.core.config import settings


@lru_cache
def get_payment_adapter() -> PaymentGatewayAdapter:
    """Mengembalikan adapter Payment Gateway yang dikonfigurasi di .env."""
    if settings.pg_provider == "mock":
        return build_mock_adapter()

    raise NotImplementedError(
        f"Payment Gateway provider '{settings.pg_provider}' belum diimplementasikan. "
        "Gunakan PG_PROVIDER=mock untuk Fase 1 lokal atau tambahkan adapter vendor terkait."
    )
