"""Model SQLAlchemy untuk Domain 1: Pengguna (users) & Profil EO (organizer_profiles)."""

from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.enums import KycStatus, UserRole

if TYPE_CHECKING:
    from app.models.event import Event
    from app.models.order import Order
    from app.models.payout import Payout


def _enum_values(enum_cls: type) -> list[str]:
    """Mengambil nilai lowercase dari StrEnum untuk kolom ENUM PostgreSQL."""
    return [member.value for member in enum_cls]


class User(Base):
    """Tabel users: menyimpan akun pembeli, EO, dan admin."""

    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    email: Mapped[str] = mapped_column(String(150), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[UserRole] = mapped_column(
        Enum(UserRole, name="user_role_enum", values_callable=_enum_values),
        nullable=False,
        default=UserRole.BUYER,
        server_default=UserRole.BUYER.value,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    # Relasi
    organizer_profile: Mapped["OrganizerProfile | None"] = relationship(
        back_populates="user",
        foreign_keys="OrganizerProfile.user_id",
        uselist=False,
    )
    orders: Mapped[list["Order"]] = relationship(back_populates="buyer")


class OrganizerProfile(Base):
    """Tabel organizer_profiles: profil penyelenggara acara, KYC, dan rekening bank."""

    __tablename__ = "organizer_profiles"

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    organization_name: Mapped[str] = mapped_column(String(150), nullable=False)
    kyc_status: Mapped[KycStatus] = mapped_column(
        Enum(KycStatus, name="kyc_status_enum", values_callable=_enum_values),
        nullable=False,
        default=KycStatus.PENDING,
        server_default=KycStatus.PENDING.value,
    )
    kyc_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    bank_name: Mapped[str] = mapped_column(String(50), nullable=False)
    bank_account_number: Mapped[str] = mapped_column(String(50), nullable=False)
    bank_account_holder: Mapped[str] = mapped_column(String(150), nullable=False)
    completed_events_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    verified_by: Mapped[UUID | None] = mapped_column(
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
    user: Mapped["User"] = relationship(
        back_populates="organizer_profile",
        foreign_keys=[user_id],
    )
    events: Mapped[list["Event"]] = relationship(back_populates="organizer")
    payouts: Mapped[list["Payout"]] = relationship(back_populates="organizer")
