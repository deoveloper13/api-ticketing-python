"""Router Admin Platform — KYC, Moderasi Event, Late Payment, Payout, Settings & Audit (/api/v1/admin/*)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_client_ip, require_roles
from app.models.enums import EventStatus, KycStatus, LatePaymentStatus, PayoutStatus, UserRole
from app.models.user import User
from app.schemas.common import PaginatedResponse, SuccessResponse
from app.schemas.event import AdminEventItemResponse, AdminEventModerateRequest
from app.schemas.operations import (
    AdminLatePaymentItemResponse,
    AdminLatePaymentResolveRequest,
    AdminPayoutItemResponse,
    AdminPayoutProcessRequest,
    AuditLogResponse,
    PlatformSettingResponse,
    PlatformSettingUpdateRequest,
)
from app.schemas.organizer import (
    AdminKycReviewRequest,
    AdminOrganizerItemResponse,
    OrganizerProfileResponse,
)
from app.services import admin_ops_service, event_service, organizer_service, payout_service

router = APIRouter(prefix="/admin", tags=["Admin Platform"])


@router.get(
    "/organizers",
    response_model=PaginatedResponse[AdminOrganizerItemResponse],
)
async def list_organizers(
    kyc_status: KycStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    _admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[AdminOrganizerItemResponse]:
    """Melihat daftar pengajuan profil EO dengan filter status KYC."""
    items, meta = await organizer_service.list_organizers_for_admin(
        db, kyc_status=kyc_status, page=page, per_page=per_page
    )
    return PaginatedResponse(
        message="Daftar profil EO berhasil dimuat",
        data=items,
        meta=meta,
    )


@router.post(
    "/organizers/{organizer_id}/review",
    response_model=SuccessResponse[OrganizerProfileResponse],
)
async def review_organizer_kyc(
    organizer_id: UUID,
    payload: AdminKycReviewRequest,
    request: Request,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrganizerProfileResponse]:
    """Menyetujui atau menolak verifikasi KYC Event Organizer (tercatat di audit_logs)."""
    profile = await organizer_service.review_organizer_kyc(
        db,
        admin_user=admin_user,
        organizer_id=organizer_id,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    message = (
        "KYC Event Organizer disetujui"
        if payload.action == "approve"
        else "KYC Event Organizer ditolak"
    )
    return SuccessResponse(
        message=message,
        data=OrganizerProfileResponse.model_validate(profile),
    )


# --- Moderasi & Pembatalan Event ---


@router.get(
    "/events",
    response_model=PaginatedResponse[AdminEventItemResponse],
)
async def list_events_for_admin(
    event_status: EventStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    _admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[AdminEventItemResponse]:
    """Melihat daftar seluruh event dengan filter status untuk moderasi Admin."""
    items, meta = await event_service.list_events_for_admin(
        db, status_filter=event_status, page=page, per_page=per_page
    )
    return PaginatedResponse(
        message="Daftar event berhasil dimuat",
        data=items,
        meta=meta,
    )


@router.post(
    "/events/{event_id}/moderate",
    response_model=SuccessResponse[AdminEventItemResponse],
)
async def moderate_event(
    event_id: UUID,
    payload: AdminEventModerateRequest,
    request: Request,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[AdminEventItemResponse]:
    """Menyetujui tayang, meminta revisi, atau membatalkan event (+ bekukan payout & batal tiket)."""
    event = await event_service.moderate_event(
        db,
        admin_user=admin_user,
        event_id=event_id,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    message_map = {
        "approve": "Event disetujui dan resmi tayang di katalog publik",
        "request_revision": "Permintaan revisi dikirim ke EO (status kembali ke draft)",
        "cancel": "Event dibatalkan, payout aktif dibekukan, dan tiket valid ditandai cancelled",
    }
    return SuccessResponse(
        message=message_map[payload.action],
        data=event,
    )


# --- Pusat Kendali Anomali (Late Payment Queue) ---


@router.get(
    "/late-payments",
    response_model=PaginatedResponse[AdminLatePaymentItemResponse],
)
async def list_late_payments(
    lp_status: LatePaymentStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    _admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[AdminLatePaymentItemResponse]:
    """Menampilkan daftar anomali pembayaran terlambat untuk ditindaklanjuti Admin."""
    items, meta = await admin_ops_service.list_late_payments(
        db, status_filter=lp_status, page=page, per_page=per_page
    )
    return PaginatedResponse(
        message="Antrean pembayaran terlambat berhasil dimuat",
        data=items,
        meta=meta,
    )


@router.post(
    "/late-payments/{late_payment_id}/resolve",
    response_model=SuccessResponse[AdminLatePaymentItemResponse],
)
async def resolve_late_payment(
    late_payment_id: UUID,
    payload: AdminLatePaymentResolveRequest,
    request: Request,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[AdminLatePaymentItemResponse]:
    """Mengonversi pembayaran terlambat ke tiket sah (jika stok cukup) atau memproses refund."""
    resolved = await admin_ops_service.resolve_late_payment(
        db,
        admin_user=admin_user,
        late_payment_id=late_payment_id,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Resolusi pembayaran terlambat berhasil disimpan",
        data=resolved,
    )


# --- Manajemen Payout ---


@router.get(
    "/payouts",
    response_model=PaginatedResponse[AdminPayoutItemResponse],
)
async def list_admin_payouts(
    payout_status: PayoutStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    _admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[AdminPayoutItemResponse]:
    """Menampilkan daftar pengajuan pencairan dana EO untuk panel keuangan Admin."""
    items, meta = await payout_service.list_admin_payouts(
        db, status_filter=payout_status, page=page, per_page=per_page
    )
    return PaginatedResponse(
        message="Daftar pengajuan payout berhasil dimuat",
        data=items,
        meta=meta,
    )


@router.post(
    "/payouts/{payout_id}/process",
    response_model=SuccessResponse[AdminPayoutItemResponse],
)
async def process_payout(
    payout_id: UUID,
    payload: AdminPayoutProcessRequest,
    request: Request,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[AdminPayoutItemResponse]:
    """Menyetujui, menandai sudah ditransfer, atau menolak pengajuan payout EO."""
    processed = await payout_service.process_payout_by_admin(
        db,
        admin_user=admin_user,
        payout_id=payout_id,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    message_map = {
        "approve": "Pengajuan payout disetujui dan siap ditransfer",
        "transfer": "Payout ditandai selesai ditransfer",
        "reject": "Pengajuan payout ditolak",
    }
    return SuccessResponse(
        message=message_map[payload.action],
        data=processed,
    )


# --- Pengaturan Platform & Jejak Audit ---


@router.get(
    "/settings",
    response_model=SuccessResponse[list[PlatformSettingResponse]],
)
async def list_platform_settings(
    _admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[list[PlatformSettingResponse]]:
    """Menampilkan seluruh pengaturan operasional bawaan platform."""
    items = await admin_ops_service.list_platform_settings(db)
    return SuccessResponse(
        message="Pengaturan platform dimuat",
        data=items,
    )


@router.patch(
    "/settings/{key}",
    response_model=SuccessResponse[PlatformSettingResponse],
)
async def update_platform_setting(
    key: str,
    payload: PlatformSettingUpdateRequest,
    request: Request,
    admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[PlatformSettingResponse]:
    """Memperbarui pengaturan komisi/biaya platform (berlaku untuk event/transaksi baru)."""
    updated = await admin_ops_service.update_platform_setting(
        db,
        admin_user=admin_user,
        key=key,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Pengaturan platform berhasil diperbarui",
        data=updated,
    )


@router.get(
    "/audit-logs",
    response_model=PaginatedResponse[AuditLogResponse],
)
async def list_audit_logs(
    entity_type: str | None = Query(default=None),
    entity_id: UUID | None = Query(default=None),
    action: str | None = Query(default=None),
    actor_id: UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=100),
    _admin_user: User = Depends(require_roles(UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[AuditLogResponse]:
    """Menampilkan jejak audit permanen (read-only) untuk seluruh aksi sensitif platform."""
    items, meta = await admin_ops_service.list_audit_logs(
        db,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        actor_id=actor_id,
        page=page,
        per_page=per_page,
    )
    return PaginatedResponse(
        message="Log audit berhasil dimuat",
        data=items,
        meta=meta,
    )
