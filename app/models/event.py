"""Model SQLAlchemy untuk Domain 2: Event (events) & Kategori Tiket (ticket_tiers)."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import EventStatus, FeeModel

if TYPE_CHECKING:
    from app.models.order import Order, Ticket
    from app.models.payout import Payout
    from app.models.user import OrganizerProfile


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]


class Event(Base):
    """Tabel events: informasi utama acara, snapshot aturan komisi, dan status moderasi."""

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("end_time > start_time", name="end_after_start"),
        CheckConstraint("platform_fee_rate_bps >= 0", name="fee_rate_non_negative"),
        CheckConstraint("platform_fee_min_per_ticket >= 0", name="fee_min_non_negative"),
        Index("ix_events_status_start_time", "status", "start_time"),
        Index("ix_events_status_category_city", "status", "category", "city"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    organizer_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizer_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(220), nullable=False, unique=True, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False)
    venue_name: Mapped[str] = mapped_column(String(200), nullable=False)
    banner_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fee_model: Mapped[FeeModel] = mapped_column(
        Enum(FeeModel, name="fee_model_enum", values_callable=_enum_values),
        nullable=False,
        default=FeeModel.BUYER_PAYS,
        server_default=FeeModel.BUYER_PAYS.value,
    )
    platform_fee_rate_bps: Mapped[int] = mapped_column(
        Integer, nullable=False, default=500, server_default="500"
    )
    platform_fee_min_per_ticket: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=3000, server_default="3000"
    )
    status: Mapped[EventStatus] = mapped_column(
        Enum(EventStatus, name="event_status_enum", values_callable=_enum_values),
        nullable=False,
        default=EventStatus.DRAFT,
        server_default=EventStatus.DRAFT.value,
    )
    moderation_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Relasi
    organizer: Mapped["OrganizerProfile"] = relationship(back_populates="events")
    ticket_tiers: Mapped[list["TicketTier"]] = relationship(back_populates="event")
    orders: Mapped[list["Order"]] = relationship(back_populates="event")
    payouts: Mapped[list["Payout"]] = relationship(back_populates="event")


class TicketTier(Base):
    """Tabel ticket_tiers: kategori tiket dan penghitung stok anti-overselling."""

    __tablename__ = "ticket_tiers"
    __table_args__ = (
        CheckConstraint("price >= 0", name="price_non_negative"),
        CheckConstraint("quota_total >= 0", name="quota_total_non_negative"),
        CheckConstraint("quota_locked >= 0", name="quota_locked_non_negative"),
        CheckConstraint("quota_sold >= 0", name="quota_sold_non_negative"),
        CheckConstraint("quota_sold + quota_locked <= quota_total", name="anti_overselling"),
        CheckConstraint("sales_end > sales_start", name="sales_end_after_start"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quota_total: Mapped[int] = mapped_column(Integer, nullable=False)
    quota_locked: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    quota_sold: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    sales_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sales_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Relasi
    event: Mapped["Event"] = relationship(back_populates="ticket_tiers")
    tickets: Mapped[list["Ticket"]] = relationship(back_populates="ticket_tier")

    @property
    def quota_available(self) -> int:
        """Sisa kuota yang tersedia untuk dibeli secara real-time."""
        return max(0, self.quota_total - self.quota_locked - self.quota_sold)
