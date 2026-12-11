"""Model SQLAlchemy untuk Domain 3: Transaksi (orders, order_items) & E-Ticket (tickets)."""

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
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import FeeModel, PaymentMethod, PaymentStatus, TicketStatus

if TYPE_CHECKING:
    from app.models.event import Event, TicketTier
    from app.models.operations import LatePayment
    from app.models.user import User


def _enum_values(enum_cls: type) -> list[str]:
    return [member.value for member in enum_cls]


class Order(Base):
    """Tabel orders: kepala transaksi pembelian, snapshot biaya, dan status bayar."""

    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("subtotal_amount >= 0", name="subtotal_non_negative"),
        CheckConstraint("platform_fee >= 0", name="platform_fee_non_negative"),
        CheckConstraint("pg_fee >= 0", name="pg_fee_non_negative"),
        CheckConstraint("total_amount >= 0", name="total_amount_non_negative"),
        CheckConstraint(
            "(fee_model = 'buyer_pays' AND total_amount = subtotal_amount + platform_fee + pg_fee) "
            "OR (fee_model = 'eo_absorbs' AND total_amount = subtotal_amount + pg_fee)",
            name="total_amount_consistency",
        ),
        Index(
            "ix_orders_pending_expires_at",
            "expires_at",
            postgresql_where=text("payment_status = 'pending'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    buyer_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    event_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    order_code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True, index=True)
    fee_model: Mapped[FeeModel] = mapped_column(
        Enum(FeeModel, name="fee_model_enum", values_callable=_enum_values, create_type=False),
        nullable=False,
    )
    subtotal_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    platform_fee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    pg_fee: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    total_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payment_method: Mapped[PaymentMethod] = mapped_column(
        Enum(PaymentMethod, name="payment_method_enum", values_callable=_enum_values),
        nullable=False,
    )
    payment_status: Mapped[PaymentStatus] = mapped_column(
        Enum(PaymentStatus, name="payment_status_enum", values_callable=_enum_values),
        nullable=False,
        default=PaymentStatus.PENDING,
        server_default=PaymentStatus.PENDING.value,
    )
    payment_gateway_ref: Mapped[str | None] = mapped_column(String(150), nullable=True, unique=True)
    payment_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Relasi
    buyer: Mapped["User"] = relationship(back_populates="orders")
    event: Mapped["Event"] = relationship(back_populates="orders")
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order")
    late_payments: Mapped[list["LatePayment"]] = relationship(back_populates="order")


class OrderItem(Base):
    """Tabel order_items: rincian tier tiket per pesanan beserta snapshot peserta."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    ticket_tier_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ticket_tiers.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[int] = mapped_column(BigInteger, nullable=False)
    attendees_snapshot: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relasi
    order: Mapped["Order"] = relationship(back_populates="items")
    ticket_tier: Mapped["TicketTier"] = relationship()
    tickets: Mapped[list["Ticket"]] = relationship(back_populates="order_item")


class Ticket(Base):
    """Tabel tickets: e-ticket individual yang diterbitkan setelah pesanan lunas."""

    __tablename__ = "tickets"
    __table_args__ = (
        Index("ix_tickets_tier_status", "ticket_tier_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_item_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("order_items.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    ticket_tier_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("ticket_tiers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    attendee_name: Mapped[str] = mapped_column(String(150), nullable=False)
    attendee_email: Mapped[str] = mapped_column(String(150), nullable=False)
    qr_token: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True), nullable=False, unique=True, default=uuid4
    )
    status: Mapped[TicketStatus] = mapped_column(
        Enum(TicketStatus, name="ticket_status_enum", values_callable=_enum_values),
        nullable=False,
        default=TicketStatus.VALID,
        server_default=TicketStatus.VALID.value,
    )
    checked_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_in_by: Mapped[UUID | None] = mapped_column(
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
    order_item: Mapped["OrderItem"] = relationship(back_populates="tickets")
    ticket_tier: Mapped["TicketTier"] = relationship(back_populates="tickets")
