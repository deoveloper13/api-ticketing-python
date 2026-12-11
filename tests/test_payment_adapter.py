"""Unit test MockPaymentGatewayAdapter & verifikasi HMAC-SHA256 webhook."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.adapters.payment.mock_adapter import MockPaymentGatewayAdapter


@pytest.mark.asyncio
async def test_mock_adapter_create_invoice() -> None:
    adapter = MockPaymentGatewayAdapter(
        webhook_secret="super-secret-key",
        frontend_base_url="http://localhost:5173/",
    )
    expires = datetime.now(UTC) + timedelta(minutes=15)

    invoice = await adapter.create_invoice(
        order_code="INV-20261210-ABC123",
        total_amount=105_735,
        payment_method="qris",
        expires_at=expires,
    )

    assert invoice.payment_gateway_ref == "MOCK-PG-INV-20261210-ABC123"
    assert invoice.payment_url == "http://localhost:5173/mock-pay/INV-20261210-ABC123"
    assert invoice.expires_at == expires


def test_mock_adapter_hmac_signature_verification() -> None:
    adapter = MockPaymentGatewayAdapter(
        webhook_secret="super-secret-key",
        frontend_base_url="http://localhost:5173",
    )
    payload = {
        "order_code": "INV-20261210-ABC123",
        "payment_gateway_ref": "MOCK-PG-INV-20261210-ABC123",
        "status": "settled",
        "paid_amount": 105_735,
        "pg_fee_actual": 735,
        "paid_at": "2026-12-10T15:35:00Z",
    }
    raw_body = json.dumps(payload).encode("utf-8")
    valid_sig = adapter.sign_payload(raw_body)

    # Header case-insensitive harus lolos
    assert adapter.verify_webhook_signature(raw_body, {"X-PG-Signature": valid_sig}) is True
    assert adapter.verify_webhook_signature(raw_body, {"x-pg-signature": valid_sig}) is True

    # Signature salah, hilang, atau body diubah harus ditolak
    assert adapter.verify_webhook_signature(raw_body, {"X-PG-Signature": "invalid"}) is False
    assert adapter.verify_webhook_signature(raw_body, {}) is False
    tampered_body = raw_body.replace(b"105735", b"1000")
    assert adapter.verify_webhook_signature(tampered_body, {"X-PG-Signature": valid_sig}) is False


def test_mock_adapter_parse_webhook_payload() -> None:
    adapter = MockPaymentGatewayAdapter(
        webhook_secret="super-secret-key",
        frontend_base_url="http://localhost:5173",
    )
    normalized = adapter.parse_webhook_payload(
        {
            "order_code": "INV-20261210-ABC123",
            "payment_gateway_ref": "MOCK-PG-INV-20261210-ABC123",
            "status": "settled",
            "paid_amount": 105_735,
            "pg_fee_actual": 735,
            "paid_at": "2026-12-10T15:35:00Z",
        }
    )

    assert normalized.order_code == "INV-20261210-ABC123"
    assert normalized.status == "settled"
    assert normalized.paid_amount == 105_735
    assert normalized.pg_fee_actual == 735
    assert normalized.paid_at.tzinfo is not None
