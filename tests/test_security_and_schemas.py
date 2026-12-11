"""Unit test utilitas keamanan (Argon2id, JWT, masking, CSV) & validasi skema Pydantic v2."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.exceptions import AppError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.schemas.event import AdminEventModerateRequest, EventCreateRequest
from app.schemas.operations import AdminLatePaymentResolveRequest, AdminPayoutProcessRequest
from app.schemas.order import AttendeeInput, OrderCreateItemRequest
from app.schemas.organizer import AdminKycReviewRequest, OrganizerProfileCreateRequest
from app.services.audit_service import mask_bank_account
from app.services.checkin_service import _sanitize_csv_cell


def test_argon2_password_hashing_and_verification() -> None:
    hashed = hash_password("RahasiaKuat123!")
    assert hashed != "RahasiaKuat123!"
    assert hashed.startswith("$argon2")
    assert verify_password("RahasiaKuat123!", hashed) is True
    assert verify_password("SalahPassword!", hashed) is False


def test_jwt_access_and_refresh_token_type_isolation() -> None:
    user_id = str(uuid4())
    access = create_access_token(user_id=user_id, role="buyer")
    refresh, jti = create_refresh_token(user_id=user_id)

    access_payload = decode_token(access, expected_type="access")
    assert access_payload["sub"] == user_id
    assert access_payload["role"] == "buyer"

    refresh_payload = decode_token(refresh, expected_type="refresh")
    assert refresh_payload["sub"] == user_id
    assert refresh_payload["jti"] == jti

    # Refresh token tidak boleh dipakai sebagai access token (begitu pula sebaliknya)
    with pytest.raises(AppError) as exc_info:
        decode_token(refresh, expected_type="access")
    assert exc_info.value.status_code == 401


def test_mask_bank_account_and_csv_sanitization() -> None:
    assert mask_bank_account("1234567890") == "******7890"
    assert mask_bank_account("1234") == "****"

    assert _sanitize_csv_cell("=CMD|' /C calc'!A0").startswith("'")
    assert _sanitize_csv_cell("+12345").startswith("'")
    assert _sanitize_csv_cell("Budi Santoso") == "Budi Santoso"


def test_pydantic_schema_business_validators() -> None:
    # 1. Nomor rekening dibersihkan dari spasi/strip dan wajib angka
    org_req = OrganizerProfileCreateRequest(
        organization_name="Nusantara Live",
        bank_name="BCA",
        bank_account_number="1234-5678 90",
        bank_account_holder="PT Nusantara Live",
    )
    assert org_req.bank_account_number == "1234567890"

    # 2. Tolak KYC wajib mengisi kyc_note
    with pytest.raises(ValidationError):
        AdminKycReviewRequest(action="reject", kyc_note="   ")

    # 3. Event end_time wajib setelah start_time
    now = datetime.now(UTC)
    with pytest.raises(ValidationError):
        EventCreateRequest(
            title="Konser Uji",
            description="Deskripsi acara minimal sepuluh karakter.",
            category="music",
            city="Jakarta",
            venue_name="GBK",
            start_time=now + timedelta(days=5),
            end_time=now + timedelta(days=4),
        )

    # 4. Moderasi event request_revision / cancel wajib mengisi moderation_note
    with pytest.raises(ValidationError):
        AdminEventModerateRequest(action="cancel", moderation_note=None)

    # 5. Jumlah attendees pada checkout wajib sama dengan quantity
    with pytest.raises(ValidationError):
        OrderCreateItemRequest(
            ticket_tier_id=uuid4(),
            quantity=2,
            attendees=[AttendeeInput(name="Budi", email="budi@example.com")],
        )

    # 6. Payout transfer wajib transfer_reference; reject wajib rejection_reason
    with pytest.raises(ValidationError):
        AdminPayoutProcessRequest(action="transfer", transfer_reference=None)
    with pytest.raises(ValidationError):
        AdminPayoutProcessRequest(action="reject", rejection_reason="")

    # 7. Late payment mark_refunded wajib resolution_note
    with pytest.raises(ValidationError):
        AdminLatePaymentResolveRequest(action="mark_refunded", resolution_note=None)
