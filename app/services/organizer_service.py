"""Service layer untuk pengajuan profil EO, guardrail rekening, dan verifikasi KYC Admin."""

import math
from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.models.enums import KycStatus, UserRole
from app.models.user import OrganizerProfile, User
from app.repositories import organizer_repo, user_repo
from app.schemas.common import PaginationMeta
from app.schemas.organizer import (
    AdminKycReviewRequest,
    AdminOrganizerItemResponse,
    OrganizerProfileCreateRequest,
    OrganizerProfileUpdateRequest,
)
from app.services.audit_service import mask_bank_account, record_audit_log


def _snapshot_profile(profile: OrganizerProfile) -> dict[str, str | None]:
    """Membuat ringkasan profil aman (nomor rekening disamarkan) untuk audit_logs."""
    return {
        "organization_name": profile.organization_name,
        "kyc_status": profile.kyc_status.value,
        "kyc_note": profile.kyc_note,
        "bank_name": profile.bank_name,
        "bank_account_number": mask_bank_account(profile.bank_account_number),
        "bank_account_holder": profile.bank_account_holder,
    }


async def apply_organizer_profile(
    db: AsyncSession,
    *,
    current_user: User,
    payload: OrganizerProfileCreateRequest,
    ip_address: str,
) -> OrganizerProfile:
    """
    Mendaftarkan profil Event Organizer dari akun buyer.
    Mengubah users.role -> 'eo' dengan kyc_status = 'pending' dan mencatat audit log.
    """
    if current_user.role == UserRole.ADMIN:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Akun Admin tidak dapat mendaftar sebagai Event Organizer.",
            code="FORBIDDEN",
        )

    async with db.begin():
        existing_profile = await organizer_repo.get_organizer_by_user_id(db, current_user.id)
        if existing_profile is not None:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Profil Event Organizer untuk akun ini sudah terdaftar.",
                code="CONFLICT",
            )

        db_user = await user_repo.get_user_by_id(db, current_user.id)
        if db_user is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Akun pengguna tidak ditemukan.",
                code="NOT_FOUND",
            )

        profile = OrganizerProfile(
            user_id=db_user.id,
            organization_name=payload.organization_name.strip(),
            kyc_status=KycStatus.PENDING,
            bank_name=payload.bank_name.strip(),
            bank_account_number=payload.bank_account_number,
            bank_account_holder=payload.bank_account_holder.strip(),
        )
        db.add(profile)

        # Upgrade peran akun menjadi EO (akses buat event tetap menunggu KYC verified)
        db_user.role = UserRole.EO
        await db.flush()

        await record_audit_log(
            db,
            actor_id=db_user.id,
            actor_role=UserRole.EO.value,
            action="kyc.submitted",
            entity_type="organizer_profile",
            entity_id=profile.id,
            before_data=None,
            after_data=_snapshot_profile(profile),
            ip_address=ip_address,
        )

    refreshed = await organizer_repo.get_organizer_by_user_id(db, current_user.id)
    if refreshed is None:
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memuat profil EO yang baru dibuat.",
            code="INTERNAL_SERVER_ERROR",
        )
    return refreshed


async def get_my_organizer_profile(db: AsyncSession, user_id: UUID) -> OrganizerProfile:
    """Mengambil profil EO milik pengguna yang sedang login."""
    profile = await organizer_repo.get_organizer_by_user_id(db, user_id)
    if profile is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profil Event Organizer belum ditemukan.",
            code="NOT_FOUND",
        )
    return profile


async def update_my_organizer_profile(
    db: AsyncSession,
    *,
    current_user: User,
    payload: OrganizerProfileUpdateRequest,
    ip_address: str,
) -> OrganizerProfile:
    """
    Memperbarui profil EO dan data rekening dengan guardrail SOP Finansial:
    1. Tolak 409 jika data bank diubah saat ada payout berstatus 'requested' atau 'approved'.
    2. Jika data bank diubah saat kyc_status == 'verified', otomatis kembalikan ke 'pending'.
    3. Jika profil sebelumnya 'rejected' lalu diperbaiki, kembalikan ke 'pending' untuk review ulang.
    """
    async with db.begin():
        profile = await organizer_repo.get_organizer_by_user_id(
            db, current_user.id, for_update=True
        )
        if profile is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Profil Event Organizer tidak ditemukan.",
                code="NOT_FOUND",
            )

        new_org_name = (
            payload.organization_name.strip()
            if payload.organization_name is not None
            else profile.organization_name
        )
        new_bank_name = (
            payload.bank_name.strip() if payload.bank_name is not None else profile.bank_name
        )
        new_bank_account_number = (
            payload.bank_account_number
            if payload.bank_account_number is not None
            else profile.bank_account_number
        )
        new_bank_account_holder = (
            payload.bank_account_holder.strip()
            if payload.bank_account_holder is not None
            else profile.bank_account_holder
        )

        bank_changed = (
            new_bank_name != profile.bank_name
            or new_bank_account_number != profile.bank_account_number
            or new_bank_account_holder != profile.bank_account_holder
        )
        org_changed = new_org_name != profile.organization_name

        if not bank_changed and not org_changed:
            return profile

        # Guardrail 1: Rekening terkunci jika ada pengajuan payout aktif
        if bank_changed and await organizer_repo.has_active_payouts(db, profile.id):
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Nomor rekening tidak dapat diubah karena masih ada pengajuan "
                    "pencairan dana (payout) yang sedang diproses."
                ),
                code="BANK_LOCKED_BY_PAYOUT",
            )

        before_data = _snapshot_profile(profile)
        previous_kyc_status = profile.kyc_status

        profile.organization_name = new_org_name
        profile.bank_name = new_bank_name
        profile.bank_account_number = new_bank_account_number
        profile.bank_account_holder = new_bank_account_holder

        audit_action = "organizer_profile.updated"

        # Guardrail 2: Perubahan rekening saat sudah verified -> wajib review ulang Admin
        if bank_changed and previous_kyc_status == KycStatus.VERIFIED:
            profile.kyc_status = KycStatus.PENDING
            profile.verified_by = None
            profile.kyc_note = "Perubahan data rekening memerlukan peninjauan ulang KYC."
            audit_action = "bank_account.changed"
        # Guardrail 3: Perbaikan data setelah ditolak -> ajukan ulang otomatis
        elif previous_kyc_status == KycStatus.REJECTED:
            profile.kyc_status = KycStatus.PENDING
            profile.kyc_note = None
            audit_action = "kyc.resubmitted"

        await db.flush()

        await record_audit_log(
            db,
            actor_id=current_user.id,
            actor_role=current_user.role.value,
            action=audit_action,
            entity_type="organizer_profile",
            entity_id=profile.id,
            before_data=before_data,
            after_data=_snapshot_profile(profile),
            ip_address=ip_address,
        )

    return await get_my_organizer_profile(db, current_user.id)


async def list_organizers_for_admin(
    db: AsyncSession,
    *,
    kyc_status: KycStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[AdminOrganizerItemResponse], PaginationMeta]:
    """Mengembalikan daftar profil EO berhalaman untuk panel verifikasi KYC Admin."""
    profiles, total_items = await organizer_repo.list_organizers(
        db, kyc_status=kyc_status, page=page, per_page=per_page
    )

    items = [
        AdminOrganizerItemResponse(
            id=p.id,
            user_id=p.user_id,
            organization_name=p.organization_name,
            kyc_status=p.kyc_status,
            kyc_note=p.kyc_note,
            bank_name=p.bank_name,
            bank_account_number=p.bank_account_number,
            bank_account_holder=p.bank_account_holder,
            completed_events_count=p.completed_events_count,
            verified_by=p.verified_by,
            created_at=p.created_at,
            updated_at=p.updated_at,
            user_name=p.user.name,
            user_email=p.user.email,
        )
        for p in profiles
    ]

    total_pages = math.ceil(total_items / per_page) if total_items > 0 else 0
    meta = PaginationMeta(
        page=page,
        per_page=per_page,
        total_items=total_items,
        total_pages=total_pages,
    )
    return items, meta


async def review_organizer_kyc(
    db: AsyncSession,
    *,
    admin_user: User,
    organizer_id: UUID,
    payload: AdminKycReviewRequest,
    ip_address: str,
) -> OrganizerProfile:
    """Memproses keputusan Admin (approve / reject) terhadap KYC EO + audit log."""
    async with db.begin():
        profile = await organizer_repo.get_organizer_by_id(
            db, organizer_id, for_update=True
        )
        if profile is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Profil Event Organizer tidak ditemukan.",
                code="NOT_FOUND",
            )

        before_data = _snapshot_profile(profile)

        if payload.action == "approve":
            profile.kyc_status = KycStatus.VERIFIED
            profile.verified_by = admin_user.id
            profile.kyc_note = payload.kyc_note.strip() if payload.kyc_note else None
            audit_action = "kyc.approved"
        else:
            profile.kyc_status = KycStatus.REJECTED
            profile.verified_by = None
            profile.kyc_note = payload.kyc_note.strip() if payload.kyc_note else None
            audit_action = "kyc.rejected"

        await db.flush()

        await record_audit_log(
            db,
            actor_id=admin_user.id,
            actor_role=admin_user.role.value,
            action=audit_action,
            entity_type="organizer_profile",
            entity_id=profile.id,
            before_data=before_data,
            after_data=_snapshot_profile(profile),
            ip_address=ip_address,
        )

    refreshed = await organizer_repo.get_organizer_by_id(db, organizer_id)
    if refreshed is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profil Event Organizer tidak ditemukan.",
            code="NOT_FOUND",
        )
    return refreshed
