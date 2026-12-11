"""Model SQLAlchemy untuk Domain 5: Anomali (late_payments), Audit (audit_logs), & Pengaturan."""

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
from app.models.enums import LatePaymentStatus

if TYPE_CHECKING:
    from app.models.order import Order


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]


class LatePayment(Base):
    """Tabel late_payments: antrean anomali webhook pembayaran setelah order kedaluwarsa."""

    __tablename__ = "late_payments"
    __table_args__ = (
        CheckConstraint("paid_amount > 0", name="paid_amount_positive"),
        CheckConstraint("pg_fee_deducted >= 0", name="pg_fee_non_negative"),
        CheckConstraint("refund_amount IS NULL OR refund_amount >= 0", name="refund_non_negative"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payment_gateway_ref: Mapped[str] = mapped_column(String(150), nullable=False, unique=True)
    paid_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    pg_fee_deducted: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    refund_amount: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[LatePaymentStatus] = mapped_column(
        Enum(LatePaymentStatus, name="late_payment_status_enum", values_callable=_enum_values),
        nullable=False,
        default=LatePaymentStatus.PENDING_REVIEW,
        server_default=LatePaymentStatus.PENDING_REVIEW.value,
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Relasi
    order: Mapped["Order"] = relationship(back_populates="late_payments")


class AuditLog(Base):
    """Tabel audit_logs: jejak audit permanen (append-only) untuk seluruh aksi sensitif."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_entity_created", "entity_type", "entity_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    actor_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PlatformSetting(Base):
    """Tabel platform_settings: konfigurasi komisi & biaya PG bawaan yang dikelola Admin."""

    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
