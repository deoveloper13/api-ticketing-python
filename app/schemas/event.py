"""Skema Pydantic v2 untuk Katalog Event Publik, Manajemen Event/Tier EO, & Moderasi Admin."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from app.models.enums import EventStatus, FeeModel
from app.schemas.common import ApiSchema

ALLOWED_EVENT_CATEGORIES = Literal[
    "music", "seminar", "workshop", "sports", "community", "other"
]


# --- Katalog Publik ---


class PublicEventListItem(ApiSchema):
    """Ringkasan event published untuk halaman katalog publik (GET /api/v1/events)."""

    id: UUID
    slug: str
    title: str
    category: str
    city: str
    venue_name: str
    banner_url: str | None = None
    start_time: datetime
    end_time: datetime
    min_price: int | None = None
    organizer_name: str


class PublicOrganizerBrief(ApiSchema):
    """Identitas ringkas EO pada halaman detail event publik."""

    id: UUID
    organization_name: str


class PublicTicketTierResponse(ApiSchema):
    """Informasi tier tiket publik dengan sisa kuota real-time."""

    id: UUID
    name: str
    price: int
    quota_total: int
    quota_available: int
    sales_start: datetime
    sales_end: datetime
    is_on_sale: bool


class PublicEventDetailResponse(ApiSchema):
    """Detail lengkap event published beserta seluruh kategori tiketnya."""

    id: UUID
    slug: str
    title: str
    description: str
    category: str
    city: str
    venue_name: str
    banner_url: str | None = None
    start_time: datetime
    end_time: datetime
    fee_model: FeeModel
    organizer: PublicOrganizerBrief
    ticket_tiers: list[PublicTicketTierResponse]


# --- Event Organizer (EO) ---


class EventCreateRequest(ApiSchema):
    """Payload pembuatan draf event baru oleh EO terverifikasi KYC."""

    title: str = Field(min_length=3, max_length=200)
    description: str = Field(min_length=10, max_length=10000)
    category: ALLOWED_EVENT_CATEGORIES = "other"
    city: str = Field(min_length=2, max_length=100)
    venue_name: str = Field(min_length=2, max_length=200)
    banner_url: str | None = Field(default=None, max_length=2000)
    start_time: datetime
    end_time: datetime
    fee_model: FeeModel = FeeModel.BUYER_PAYS

    @model_validator(mode="after")
    def validate_schedule(self) -> "EventCreateRequest":
        if self.end_time <= self.start_time:
            raise ValueError("Waktu selesai acara (end_time) harus lebih besar dari start_time.")
        return self


class EventUpdateRequest(ApiSchema):
    """Payload pembaruan event oleh EO pemilik."""

    title: str | None = Field(default=None, min_length=3, max_length=200)
    description: str | None = Field(default=None, min_length=10, max_length=10000)
    category: ALLOWED_EVENT_CATEGORIES | None = None
    city: str | None = Field(default=None, min_length=2, max_length=100)
    venue_name: str | None = Field(default=None, min_length=2, max_length=200)
    banner_url: str | None = Field(default=None, max_length=2000)
    start_time: datetime | None = None
    end_time: datetime | None = None
    fee_model: FeeModel | None = None


class TicketTierCreateRequest(ApiSchema):
    """Payload penambahan kategori tiket baru pada sebuah event."""

    name: str = Field(min_length=2, max_length=100)
    price: int = Field(ge=0)
    quota_total: int = Field(ge=1)
    sales_start: datetime
    sales_end: datetime

    @model_validator(mode="after")
    def validate_sales_window(self) -> "TicketTierCreateRequest":
        if self.sales_end <= self.sales_start:
            raise ValueError("Waktu akhir penjualan (sales_end) harus setelah sales_start.")
        return self


class TicketTierUpdateRequest(ApiSchema):
    """Payload pembaruan kategori tiket oleh EO pemilik."""

    name: str | None = Field(default=None, min_length=2, max_length=100)
    price: int | None = Field(default=None, ge=0)
    quota_total: int | None = Field(default=None, ge=0)
    sales_start: datetime | None = None
    sales_end: datetime | None = None


class EoTicketTierResponse(ApiSchema):
    """Detail tier tiket untuk dashboard EO & Admin (termasuk quota_locked & quota_sold)."""

    id: UUID
    event_id: UUID
    name: str
    price: int
    quota_total: int
    quota_locked: int
    quota_sold: int
    quota_available: int
    sales_start: datetime
    sales_end: datetime
    created_at: datetime
    updated_at: datetime


class EoEventResponse(ApiSchema):
    """Detail event lengkap untuk dashboard EO."""

    id: UUID
    organizer_id: UUID
    title: str
    slug: str
    description: str
    category: str
    city: str
    venue_name: str
    banner_url: str | None = None
    start_time: datetime
    end_time: datetime
    fee_model: FeeModel
    platform_fee_rate_bps: int
    platform_fee_min_per_ticket: int
    status: EventStatus
    moderation_note: str | None = None
    approved_by: UUID | None = None
    ticket_tiers: list[EoTicketTierResponse] = []
    created_at: datetime
    updated_at: datetime


# --- Admin Platform ---


class AdminEventItemResponse(EoEventResponse):
    """Detail event untuk panel moderasi Admin (dilengkapi nama organisasi EO)."""

    organizer_name: str


class AdminEventModerateRequest(ApiSchema):
    """Payload keputusan moderasi event oleh Admin."""

    action: Literal["approve", "request_revision", "cancel"]
    moderation_note: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def require_note_for_revision_or_cancel(self) -> "AdminEventModerateRequest":
        if self.action in ("request_revision", "cancel") and (
            not self.moderation_note or not self.moderation_note.strip()
        ):
            raise ValueError(
                "Catatan (moderation_note) wajib diisi saat meminta revisi atau membatalkan event."
            )
        return self
