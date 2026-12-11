"""Skema Pydantic v2 untuk Profil EO & Verifikasi KYC (/api/v1/eo/profile & /api/v1/admin/organizers)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import EmailStr, Field, field_validator, model_validator

from app.models.enums import KycStatus
from app.schemas.common import ApiSchema


class OrganizerProfileCreateRequest(ApiSchema):
    """Payload pengajuan profil Event Organizer beserta rekening tujuan pencairan."""

    organization_name: str = Field(min_length=2, max_length=150)
    bank_name: str = Field(min_length=2, max_length=50)
    bank_account_number: str = Field(min_length=5, max_length=50)
    bank_account_holder: str = Field(min_length=2, max_length=150)

    @field_validator("bank_account_number")
    @classmethod
    def validate_account_number(cls, value: str) -> str:
        """Memastikan nomor rekening hanya berisi angka atau tanda hubung/spasi yang dibersihkan."""
        cleaned = value.replace(" ", "").replace("-", "")
        if not cleaned.isdigit():
            raise ValueError("Nomor rekening bank hanya boleh berisi angka.")
        if len(cleaned) < 5:
            raise ValueError("Nomor rekening bank minimal 5 digit.")
        return cleaned


class OrganizerProfileUpdateRequest(ApiSchema):
    """Payload pembaruan profil EO / data rekening bank."""

    organization_name: str | None = Field(default=None, min_length=2, max_length=150)
    bank_name: str | None = Field(default=None, min_length=2, max_length=50)
    bank_account_number: str | None = Field(default=None, min_length=5, max_length=50)
    bank_account_holder: str | None = Field(default=None, min_length=2, max_length=150)

    @field_validator("bank_account_number")
    @classmethod
    def validate_account_number(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.replace(" ", "").replace("-", "")
        if not cleaned.isdigit():
            raise ValueError("Nomor rekening bank hanya boleh berisi angka.")
        if len(cleaned) < 5:
            raise ValueError("Nomor rekening bank minimal 5 digit.")
        return cleaned


class OrganizerProfileResponse(ApiSchema):
    """Representasi lengkap profil EO untuk endpoint EO & Admin."""

    id: UUID
    user_id: UUID
    organization_name: str
    kyc_status: KycStatus
    kyc_note: str | None = None
    bank_name: str
    bank_account_number: str
    bank_account_holder: str
    completed_events_count: int
    verified_by: UUID | None = None
    created_at: datetime
    updated_at: datetime


class AdminOrganizerItemResponse(OrganizerProfileResponse):
    """Representasi profil EO pada daftar moderasi KYC Admin (dilengkapi data pemilik akun)."""

    user_name: str
    user_email: EmailStr


class AdminKycReviewRequest(ApiSchema):
    """Payload keputusan Admin saat meninjau KYC EO."""

    action: Literal["approve", "reject"]
    kyc_note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def require_note_on_reject(self) -> "AdminKycReviewRequest":
        """Catatan wajib diisi jika Admin menolak pengajuan KYC agar EO tahu apa yang harus diperbaiki."""
        if self.action == "reject" and (not self.kyc_note or not self.kyc_note.strip()):
            raise ValueError("Catatan alasan penolakan (kyc_note) wajib diisi saat menolak KYC.")
        return self
