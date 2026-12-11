"""Skema Pydantic v2 untuk Check-In, Monitoring EO, Payout, Late Payment, Settings & Audit Logs."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import EmailStr, Field, model_validator

from app.models.enums import LatePaymentStatus, PayoutStatus, PayoutTerm, TicketStatus
from app.schemas.common import ApiSchema

# --- EO Monitoring Penjualan & Peserta ---


class TierSalesSummary(ApiSchema):
    """Metrik penjualan & kehadiran per kategori tiket."""

    tier_id: UUID
    name: str
    quota_total: int
    quota_locked: int
    quota_sold: int
    checked_in: int


class EventSalesSummaryResponse(ApiSchema):
    """Ringkasan performa penjualan & rasio check-in sebuah event (GET /eo/events/{id}/summary)."""

    event_id: UUID
    gross_sales: int
    platform_fee_eo_portion: int
    estimated_net_revenue: int
    total_quota: int
    total_locked: int
    total_sold: int
    total_checked_in: int
    check_in_rate_percent: float
    tiers: list[TierSalesSummary]


class AttendeeListItemResponse(ApiSchema):
    """Satu baris peserta pada daftar attendee event."""

    ticket_id: UUID
    order_code: str
    tier_id: UUID
    tier_name: str
    attendee_name: str
    attendee_email: EmailStr
    status: TicketStatus
    checked_in_at: datetime | None = None
    created_at: datetime


# --- Check-In Atomik ---


class CheckInRequest(ApiSchema):
    """Payload pemindaian QR Code atau input token manual di pintu masuk."""

    event_id: UUID
    qr_token: UUID


class CheckInResponse(ApiSchema):
    """Respons sukses validasi check-in atomik."""

    ticket_id: UUID
    attendee_name: str
    attendee_email: EmailStr
    tier_name: str
    checked_in_at: datetime


# --- Escrow & Payout ---


class PayoutTermEligibility(ApiSchema):
    """Kelayakan dan perhitungan dana untuk satu termin payout."""

    payout_term: PayoutTerm
    eligible_at: datetime
    is_eligible_now: bool
    gross_amount: int
    platform_fee_total: int
    net_amount: int
    existing_status: PayoutStatus | None = None


class PayoutEligibilityResponse(ApiSchema):
    """Status kelayakan pencairan dana EO (EO baru 80%/20% vs EO lama 100%)."""

    event_id: UUID
    event_title: str
    event_end_time: datetime
    is_new_organizer: bool
    event_gross_sales: int
    event_platform_fee_eo_portion: int
    event_net_revenue: int
    terms: list[PayoutTermEligibility]


class PayoutCreateRequest(ApiSchema):
    """Payload pengajuan pencairan dana oleh EO terverifikasi."""

    event_id: UUID
    payout_term: PayoutTerm


class PayoutResponse(ApiSchema):
    """Detail satu pengajuan/riwayat payout EO."""

    id: UUID
    organizer_id: UUID
    event_id: UUID
    event_title: str
    payout_term: PayoutTerm
    eligible_at: datetime
    gross_amount: int
    platform_fee_total: int
    net_amount: int
    bank_snapshot: dict[str, Any]
    status: PayoutStatus
    rejection_reason: str | None = None
    transfer_reference: str | None = None
    processed_by: UUID | None = None
    transferred_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AdminPayoutItemResponse(PayoutResponse):
    """Representasi payout pada panel keuangan Admin (dilengkapi nama organisasi EO)."""

    organization_name: str


class AdminPayoutProcessRequest(ApiSchema):
    """Payload aksi Admin untuk memproses pengajuan payout."""

    action: Literal["approve", "transfer", "reject"]
    transfer_reference: str | None = Field(default=None, max_length=150)
    rejection_reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def validate_required_fields(self) -> "AdminPayoutProcessRequest":
        if self.action == "transfer" and (
            not self.transfer_reference or not self.transfer_reference.strip()
        ):
            raise ValueError("Nomor referensi transfer wajib diisi saat menandai payout transferred.")
        if self.action == "reject" and (
            not self.rejection_reason or not self.rejection_reason.strip()
        ):
            raise ValueError("Alasan penolakan (rejection_reason) wajib diisi saat menolak payout.")
        return self


# --- Admin Late-Payment Queue ---


class AdminLatePaymentItemResponse(ApiSchema):
    """Satu entri anomali pembayaran terlambat pada antrean Admin."""

    id: UUID
    order_id: UUID
    order_code: str
    event_id: UUID
    event_title: str
    buyer_email: EmailStr
    payment_gateway_ref: str
    paid_amount: int
    pg_fee_deducted: int
    refund_amount: int | None = None
    status: LatePaymentStatus
    resolution_note: str | None = None
    resolved_by: UUID | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AdminLatePaymentResolveRequest(ApiSchema):
    """Payload resolusi anomali pembayaran terlambat oleh Admin."""

    action: Literal["convert_to_ticket", "mark_refund_in_progress", "mark_refunded"]
    resolution_note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def require_note_on_refunded(self) -> "AdminLatePaymentResolveRequest":
        if self.action == "mark_refunded" and (
            not self.resolution_note or not self.resolution_note.strip()
        ):
            raise ValueError(
                "Catatan bukti refund (resolution_note) wajib diisi saat menandai refunded."
            )
        return self


# --- Admin Platform Settings & Audit Logs ---


class PlatformSettingResponse(ApiSchema):
    """Satu baris konfigurasi operasional platform."""

    key: str
    value: dict[str, Any]
    updated_by: UUID | None = None
    updated_at: datetime


class PlatformSettingUpdateRequest(ApiSchema):
    """Payload pembaruan nilai pengaturan platform."""

    value: dict[str, Any]


class AuditLogResponse(ApiSchema):
    """Satu entri jejak audit permanen (read-only)."""

    id: UUID
    actor_id: UUID | None = None
    actor_role: str
    action: str
    entity_type: str
    entity_id: UUID | None = None
    before_data: dict[str, Any] | None = None
    after_data: dict[str, Any] | None = None
    ip_address: str | None = None
    created_at: datetime
