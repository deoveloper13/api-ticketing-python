"""Skema Pydantic v2 untuk modul Autentikasi & Sesi (/api/v1/auth/*)."""

from uuid import UUID

from pydantic import EmailStr, Field

from app.models.enums import KycStatus, UserRole
from app.schemas.common import ApiSchema


class RegisterRequest(ApiSchema):
    """Payload pendaftaran akun pengguna baru (role selalu default 'buyer')."""

    name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(ApiSchema):
    """Payload login pengguna."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class OrganizerProfileBrief(ApiSchema):
    """Ringkasan profil EO yang disematkan pada respons /auth/me."""

    id: UUID
    organization_name: str
    kyc_status: KycStatus
    completed_events_count: int


class UserProfileResponse(ApiSchema):
    """Profil pengguna aktif yang dikembalikan oleh /auth/register, /login, /me."""

    id: UUID
    name: str
    email: EmailStr
    role: UserRole
    organizer_profile: OrganizerProfileBrief | None = None
