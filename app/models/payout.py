"""Model SQLAlchemy untuk Domain 4: Keuangan & Pencairan Dana (payouts)."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import PayoutStatus, PayoutTerm

if TYPE_CHECKING:
    from app.models.event import Event
    from app.models.user import OrganizerProfile


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]


class Payout(Base):
    """Tabel payouts: pengajuan & riwayat pencairan dana penjualan event ke EO."""

    __tablename__ = "payouts"
    __table_args__ = (
        CheckConstraint("gross_amount >= 0", name="gross_non_negative"),
        CheckConstraint("platform_fee_total >= 0", name="fee_total_non_negative"),
        CheckConstraint("net_amount >= 0", name="net_non_negative"),
        CheckConstraint("net_amount = gross_amount - platform_fee_total", name="net_consistency"),
        Index("ix_payouts_organizer_status", "organizer_id", "status"),
        Index(
            "uq_payouts_active_event_term",
            "event_id",
            "payout_term",
            unique=True,
            postgresql_where=text("status IN ('requested', 'approved', 'transferred')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    organizer_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("organizer_profiles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    event_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payout_term: Mapped[PayoutTerm] = mapped_column(
        Enum(PayoutTerm, name="payout_term_enum", values_callable=_enum_values),
        nullable=False,
        default=PayoutTerm.FULL,
        server_default=PayoutTerm.FULL.value,
    )
    eligible_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    gross_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    platform_fee_total: Mapped[int] = mapped_column(BigInteger, nullable=False)
    net_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    bank_snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[PayoutStatus] = mapped_column(
        Enum(PayoutStatus, name="payout_status_enum", values_callable=_enum_values),
        nullable=False,
        default=PayoutStatus.REQUESTED,
        server_default=PayoutStatus.REQUESTED.value,
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    transfer_reference: Mapped[str | None] = mapped_column(String(150), nullable=True)
    processed_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    transferred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Relasi
    organizer: Mapped["OrganizerProfile"] = relationship(back_populates="payouts")
    event: Mapped["Event"] = relationship(back_populates="payouts")
