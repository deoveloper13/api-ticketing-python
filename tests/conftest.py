"""Fixtures bersama untuk unit tests dan integration tests backend."""

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app


@pytest.fixture
def default_pg_fee_config() -> dict[str, int]:
    """Konfigurasi biaya Payment Gateway bawaan sesuai BUSINESS_FINANCE_SOP.md."""
    return {
        "qris_rate_bps": 70,
        "va_flat_fee": 4000,
        "va_min_cart_amount": 25000,
        "ewallet_rate_bps": 150,
    }


@pytest.fixture
async def live_api_client() -> AsyncIterator[AsyncClient]:
    """
    HTTP client async (ASGI) yang terhubung ke PostgreSQL & Redis lokal.
    Hanya berjalan jika environment variable RUN_INTEGRATION_TESTS=1 diaktifkan.
    """
    if os.getenv("RUN_INTEGRATION_TESTS") != "1":
        pytest.skip("Integration test dilewati (set RUN_INTEGRATION_TESTS=1 untuk menjalankan).")

    app = create_app()
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport,
            base_url="http://testserver",
            headers={"Origin": "http://localhost:5173"},
        ) as client:
            yield client
