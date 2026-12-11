"""Skema Pydantic v2 untuk Checkout, Orders, E-Ticket, Webhook PG, & Mock PG Simulator."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import EmailStr, Field, model_validator

from app.models.enums import FeeModel, PaymentMethod, PaymentStatus, TicketStatus
from app.schemas.common import ApiSchema

# --- Preview & Checkout ---


class OrderPreviewItemRequest(ApiSchema):
    """Item keranjang untuk pratinjau simulasi biaya checkout."""

    ticket_tier_id: UUID
    quantity: int = Field(ge=1, le=20)


class OrderPreviewRequest(ApiSchema):
    """Payload pratinjau perhitungan biaya sebelum membuat invoice."""

    event_id: UUID
    payment_method: PaymentMethod | None = None
    items: list[OrderPreviewItemRequest] = Field(min_length=1, max_length=10)


class PaymentMethodOption(ApiSchema):
    """Opsi metode pembayaran yang tersedia untuk keranjang saat ini."""

    code: PaymentMethod
    label: str
    estimated_pg_fee: int


class OrderPreviewResponse(ApiSchema):
    """Hasil perhitungan server-side untuk biaya layanan, PG fee, dan total tagihan."""

    fee_model: FeeModel
    subtotal_amount: int
    platform_fee: int
    pg_fee: int
    total_amount: int
    available_payment_methods: list[PaymentMethodOption]


class AttendeeInput(ApiSchema):
    """Data pemegang satu lembar tiket yang diisi saat checkout."""

    name: str = Field(min_length=2, max_length=150)
    email: EmailStr


class OrderCreateItemRequest(ApiSchema):
    """Satu kategori tiket yang dibeli beserta daftar pemegang tiket sejumlah quantity."""

    ticket_tier_id: UUID
    quantity: int = Field(ge=1, le=20)
    attendees: list[AttendeeInput] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_attendee_count(self) -> "OrderCreateItemRequest":
        if len(self.attendees) != self.quantity:
            raise ValueError(
                f"Jumlah data peserta ({len(self.attendees)}) harus sama dengan quantity ({self.quantity})."
            )
        return self


class OrderCreateRequest(ApiSchema):
    """Payload pembuatan pesanan baru & penguncian kuota 15 menit."""

    event_id: UUID
    payment_method: PaymentMethod
    items: list[OrderCreateItemRequest] = Field(min_length=1, max_length=10)


# --- Order & E-Ticket Responses ---


class OrderItemResponse(ApiSchema):
    """Rincian satu tier tiket di dalam pesanan."""

    id: UUID
    ticket_tier_id: UUID
    tier_name: str
    quantity: int
    unit_price: int
    attendees_snapshot: list[AttendeeInput]


class TicketResponse(ApiSchema):
    """Representasi e-ticket individual milik pembeli."""

    id: UUID
    order_code: str
    event_id: UUID
    event_title: str
    venue_name: str
    start_time: datetime
    tier_name: str
    attendee_name: str
    attendee_email: EmailStr
    qr_token: UUID
    status: TicketStatus
    checked_in_at: datetime | None = None


class OrderResponse(ApiSchema):
    """Ringkasan invoice pesanan (dikembalikan saat POST /orders & list /orders)."""

    id: UUID
    order_code: str
    event_id: UUID
    event_title: str
    fee_model: FeeModel
    subtotal_amount: int
    platform_fee: int
    pg_fee: int
    total_amount: int
    payment_method: PaymentMethod
    payment_status: PaymentStatus
    payment_gateway_ref: str | None = None
    payment_url: str | None = None
    expires_at: datetime
    paid_at: datetime | None = None
    created_at: datetime


class OrderDetailResponse(OrderResponse):
    """Detail lengkap pesanan beserta rincian item dan tiket (jika sudah lunas)."""

    items: list[OrderItemResponse] = []
    tickets: list[TicketResponse] = []


# --- Webhook & Mock PG ---


class WebhookOutcomeResponse(ApiSchema):
    """Hasil pemrosesan webhook Payment Gateway secara idempoten."""

    order_code: str
    outcome: Literal["paid", "already_paid", "late_payment_recorded", "ignored"]


class MockPgSimulateRequest(ApiSchema):
    """Payload simulator pembayaran lokal (khusus APP_ENV=development)."""

    order_code: str = Field(min_length=5, max_length=30)
    scenario: Literal["paid", "duplicate_paid", "late_payment"] = "paid"
