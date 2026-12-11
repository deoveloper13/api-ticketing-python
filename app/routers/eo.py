"""Router Event Organizer (EO) — Profil, KYC, Event, Tier, Monitoring, & Payout (/api/v1/eo/*)."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_client_ip, require_roles, require_verified_eo
from app.core.exceptions import AppError
from app.core.security import ACCESS_COOKIE_NAME, create_access_token
from app.models.enums import EventStatus, PayoutStatus, TicketStatus, UserRole
from app.models.user import OrganizerProfile, User
from app.schemas.common import PaginatedResponse, SuccessResponse
from app.schemas.event import (
    EoEventResponse,
    EoTicketTierResponse,
    EventCreateRequest,
    EventUpdateRequest,
    TicketTierCreateRequest,
    TicketTierUpdateRequest,
)
from app.schemas.operations import (
    AttendeeListItemResponse,
    EventSalesSummaryResponse,
    PayoutCreateRequest,
    PayoutEligibilityResponse,
    PayoutResponse,
)
from app.schemas.organizer import (
    OrganizerProfileCreateRequest,
    OrganizerProfileResponse,
    OrganizerProfileUpdateRequest,
)
from app.services import checkin_service, event_service, organizer_service, payout_service

router = APIRouter(prefix="/eo", tags=["Event Organizer (EO)"])


def _get_organizer_profile_or_404(user: User) -> OrganizerProfile:
    """Memastikan user EO memiliki baris organizer_profile yang valid."""
    if user.organizer_profile is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profil Event Organizer belum ditemukan.",
            code="NOT_FOUND",
        )
    return user.organizer_profile


@router.post(
    "/profile",
    response_model=SuccessResponse[OrganizerProfileResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_eo_profile(
    payload: OrganizerProfileCreateRequest,
    request: Request,
    response: Response,
    current_user: User = Depends(require_roles(UserRole.BUYER)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrganizerProfileResponse]:
    """Mengajukan profil Event Organizer & data rekening bank untuk verifikasi KYC."""
    profile = await organizer_service.apply_organizer_profile(
        db,
        current_user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    # Perbarui claim role di access_token cookie agar langsung selaras menjadi 'eo'
    fresh_access = create_access_token(user_id=str(current_user.id), role=UserRole.EO.value)
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=fresh_access,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )
    return SuccessResponse(
        message="Pengajuan profil EO berhasil dikirim dan menunggu verifikasi KYC Admin",
        data=OrganizerProfileResponse.model_validate(profile),
    )


@router.get(
    "/profile",
    response_model=SuccessResponse[OrganizerProfileResponse],
)
async def get_eo_profile(
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrganizerProfileResponse]:
    """Melihat profil EO dan status verifikasi KYC saat ini."""
    profile = await organizer_service.get_my_organizer_profile(db, current_user.id)
    return SuccessResponse(
        message="Profil EO berhasil dimuat",
        data=OrganizerProfileResponse.model_validate(profile),
    )


@router.patch(
    "/profile",
    response_model=SuccessResponse[OrganizerProfileResponse],
)
async def update_eo_profile(
    payload: OrganizerProfileUpdateRequest,
    request: Request,
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrganizerProfileResponse]:
    """Memperbarui profil EO atau rekening bank (tunduk pada guardrail payout & review ulang KYC)."""
    profile = await organizer_service.update_my_organizer_profile(
        db,
        current_user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Profil EO berhasil diperbarui",
        data=OrganizerProfileResponse.model_validate(profile),
    )


# --- Manajemen Event & Ticket Tiers EO ---


@router.get(
    "/events",
    response_model=PaginatedResponse[EoEventResponse],
)
async def list_my_events(
    event_status: EventStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[EoEventResponse]:
    """Menampilkan daftar seluruh event milik EO yang sedang login."""
    organizer = _get_organizer_profile_or_404(current_user)
    items, meta = await event_service.list_eo_events(
        db,
        organizer_id=organizer.id,
        status_filter=event_status,
        page=page,
        per_page=per_page,
    )
    return PaginatedResponse(
        message="Daftar event EO berhasil dimuat",
        data=items,
        meta=meta,
    )


@router.post(
    "/events",
    response_model=SuccessResponse[EoEventResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_event(
    payload: EventCreateRequest,
    request: Request,
    organizer: OrganizerProfile = Depends(require_verified_eo),
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[EoEventResponse]:
    """Membuat draf event baru (hanya untuk EO dengan kyc_status == 'verified')."""
    created = await event_service.create_eo_event(
        db,
        organizer=organizer,
        current_user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Draf event berhasil dibuat",
        data=created,
    )


@router.get(
    "/events/{event_id}",
    response_model=SuccessResponse[EoEventResponse],
)
async def get_my_event_detail(
    event_id: UUID,
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[EoEventResponse]:
    """Melihat detail satu event milik EO beserta seluruh kategori tiketnya."""
    organizer = _get_organizer_profile_or_404(current_user)
    event = await event_service.get_eo_event(
        db, organizer_id=organizer.id, event_id=event_id
    )
    return SuccessResponse(
        message="Detail event EO berhasil dimuat",
        data=event,
    )


@router.patch(
    "/events/{event_id}",
    response_model=SuccessResponse[EoEventResponse],
)
async def update_my_event(
    event_id: UUID,
    payload: EventUpdateRequest,
    request: Request,
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[EoEventResponse]:
    """Memperbarui informasi event milik EO."""
    organizer = _get_organizer_profile_or_404(current_user)
    updated = await event_service.update_eo_event(
        db,
        organizer_id=organizer.id,
        current_user=current_user,
        event_id=event_id,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Event berhasil diperbarui",
        data=updated,
    )


@router.post(
    "/events/{event_id}/submit",
    response_model=SuccessResponse[EoEventResponse],
)
async def submit_event_for_review(
    event_id: UUID,
    request: Request,
    organizer: OrganizerProfile = Depends(require_verified_eo),
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[EoEventResponse]:
    """Mengajukan draf event untuk moderasi tayang oleh Admin (draft -> pending_review)."""
    submitted = await event_service.submit_eo_event_for_review(
        db,
        organizer_id=organizer.id,
        current_user=current_user,
        event_id=event_id,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Event berhasil diajukan untuk moderasi Admin",
        data=submitted,
    )


@router.post(
    "/events/{event_id}/tiers",
    response_model=SuccessResponse[EoTicketTierResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_event_tier(
    event_id: UUID,
    payload: TicketTierCreateRequest,
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[EoTicketTierResponse]:
    """Menambahkan kategori tiket baru pada event milik EO."""
    organizer = _get_organizer_profile_or_404(current_user)
    tier = await event_service.create_ticket_tier(
        db,
        organizer_id=organizer.id,
        event_id=event_id,
        payload=payload,
    )
    return SuccessResponse(
        message="Kategori tiket berhasil ditambahkan",
        data=tier,
    )


@router.patch(
    "/events/{event_id}/tiers/{tier_id}",
    response_model=SuccessResponse[EoTicketTierResponse],
)
async def update_event_tier(
    event_id: UUID,
    tier_id: UUID,
    payload: TicketTierUpdateRequest,
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[EoTicketTierResponse]:
    """Memperbarui kategori tiket (menjaga kuota & harga transaksi aktif tetap aman)."""
    organizer = _get_organizer_profile_or_404(current_user)
    tier = await event_service.update_ticket_tier(
        db,
        organizer_id=organizer.id,
        event_id=event_id,
        tier_id=tier_id,
        payload=payload,
    )
    return SuccessResponse(
        message="Kategori tiket berhasil diperbarui",
        data=tier,
    )


# --- Monitoring Penjualan & Peserta ---


@router.get(
    "/events/{event_id}/summary",
    response_model=SuccessResponse[EventSalesSummaryResponse],
)
async def get_event_sales_summary(
    event_id: UUID,
    current_user: User = Depends(require_roles(UserRole.EO, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[EventSalesSummaryResponse]:
    """Menampilkan metrik penjualan, pendapatan bersih, stok, dan check-in rate real-time."""
    summary = await checkin_service.get_event_sales_summary(
        db, current_user=current_user, event_id=event_id
    )
    return SuccessResponse(
        message="Ringkasan penjualan dimuat",
        data=summary,
    )


@router.get(
    "/events/{event_id}/attendees",
    response_model=PaginatedResponse[AttendeeListItemResponse],
)
async def list_or_export_event_attendees(
    event_id: UUID,
    q: str | None = Query(default=None, description="Cari nama, email, atau order_code"),
    tier_id: UUID | None = Query(default=None),
    ticket_status: TicketStatus | None = Query(default=None, alias="status"),
    output_format: Literal["json", "csv"] = Query(default="json", alias="format"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(require_roles(UserRole.EO, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
):
    """Melihat daftar peserta (JSON berhalaman) atau mengunduh daftar peserta sebagai CSV."""
    if output_format == "csv":
        csv_content, filename = await checkin_service.export_event_attendees_csv(
            db,
            current_user=current_user,
            event_id=event_id,
            q=q,
            tier_id=tier_id,
            ticket_status=ticket_status,
        )
        return PlainTextResponse(
            content=csv_content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    items, meta = await checkin_service.list_event_attendees(
        db,
        current_user=current_user,
        event_id=event_id,
        q=q,
        tier_id=tier_id,
        ticket_status=ticket_status,
        page=page,
        per_page=per_page,
    )
    return PaginatedResponse(
        message="Daftar peserta berhasil dimuat",
        data=items,
        meta=meta,
    )


# --- Pencairan Dana (Escrow & Payout) ---


@router.get(
    "/events/{event_id}/payout-eligibility",
    response_model=SuccessResponse[PayoutEligibilityResponse],
)
async def get_event_payout_eligibility(
    event_id: UUID,
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[PayoutEligibilityResponse]:
    """Mengecek jadwal H+1/H+5, termin (80%/20% vs 100%), dan estimasi dana bersih payout."""
    organizer = _get_organizer_profile_or_404(current_user)
    eligibility = await payout_service.get_payout_eligibility(
        db, organizer=organizer, event_id=event_id
    )
    return SuccessResponse(
        message="Kelayakan pencairan dana dimuat",
        data=eligibility,
    )


@router.post(
    "/payouts",
    response_model=SuccessResponse[PayoutResponse],
    status_code=status.HTTP_201_CREATED,
)
async def request_payout(
    payload: PayoutCreateRequest,
    request: Request,
    organizer: OrganizerProfile = Depends(require_verified_eo),
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[PayoutResponse]:
    """Mengajukan pencairan dana EO (wajib KYC verified, event published, dan >= H+1/H+5)."""
    payout = await payout_service.request_payout(
        db,
        organizer_id=organizer.id,
        current_user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Pengajuan pencairan dana berhasil dikirim dan menunggu verifikasi Admin",
        data=payout,
    )


@router.get(
    "/payouts",
    response_model=PaginatedResponse[PayoutResponse],
)
async def list_my_payouts(
    payout_status: PayoutStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(require_roles(UserRole.EO)),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[PayoutResponse]:
    """Menampilkan riwayat pengajuan pencairan dana milik EO."""
    organizer = _get_organizer_profile_or_404(current_user)
    items, meta = await payout_service.list_eo_payouts(
        db,
        organizer_id=organizer.id,
        status_filter=payout_status,
        page=page,
        per_page=per_page,
    )
    return PaginatedResponse(
        message="Riwayat pencairan dana dimuat",
        data=items,
        meta=meta,
    )
