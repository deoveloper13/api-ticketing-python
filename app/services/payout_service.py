"""Service layer untuk Escrow, Kelayakan Payout (H+1/H+5, 80%/20% vs 100%), & Proses Admin."""

import math
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.exceptions import AppError
from app.models.enums import EventStatus, FeeModel, KycStatus, PaymentStatus, PayoutStatus, PayoutTerm
from app.models.event import Event
from app.models.order import Order
from app.models.payout import Payout
from app.models.user import OrganizerProfile, User
from app.repositories import event_repo, organizer_repo
from app.schemas.common import PaginationMeta
from app.schemas.operations import (
    AdminPayoutItemResponse,
    AdminPayoutProcessRequest,
    PayoutCreateRequest,
    PayoutEligibilityResponse,
    PayoutResponse,
    PayoutTermEligibility,
)
from app.services.audit_service import mask_bank_account, record_audit_log

ACTIVE_PAYOUT_STATUSES = {
    PayoutStatus.REQUESTED,
    PayoutStatus.APPROVED,
    PayoutStatus.TRANSFERRED,
}


def _make_pagination_meta(page: int, per_page: int, total_items: int) -> PaginationMeta:
    total_pages = math.ceil(total_items / per_page) if total_items > 0 else 0
    return PaginationMeta(
        page=page,
        per_page=per_page,
        total_items=total_items,
        total_pages=total_pages,
    )


def _to_payout_response(payout: Payout) -> PayoutResponse:
    return PayoutResponse(
        id=payout.id,
        organizer_id=payout.organizer_id,
        event_id=payout.event_id,
        event_title=payout.event.title,
        payout_term=payout.payout_term,
        eligible_at=payout.eligible_at,
        gross_amount=payout.gross_amount,
        platform_fee_total=payout.platform_fee_total,
        net_amount=payout.net_amount,
        bank_snapshot=payout.bank_snapshot,
        status=payout.status,
        rejection_reason=payout.rejection_reason,
        transfer_reference=payout.transfer_reference,
        processed_by=payout.processed_by,
        transferred_at=payout.transferred_at,
        created_at=payout.created_at,
        updated_at=payout.updated_at,
    )


def _to_admin_payout_response(payout: Payout) -> AdminPayoutItemResponse:
    base = _to_payout_response(payout)
    return AdminPayoutItemResponse(
        **base.model_dump(),
        organization_name=payout.organizer.organization_name,
    )


async def _get_event_sales_totals(db: AsyncSession, event: Event) -> tuple[int, int]:
    """Menghitung total gross_sales & potongan platform_fee bagian EO dari order 'paid'."""
    query = select(
        func.coalesce(func.sum(Order.subtotal_amount), 0),
        func.coalesce(func.sum(Order.platform_fee), 0),
    ).where(
        Order.event_id == event.id,
        Order.payment_status == PaymentStatus.PAID,
    )
    gross_raw, fee_raw = (await db.execute(query)).one()
    gross_sales = int(gross_raw)
    eo_fee = 0 if event.fee_model == FeeModel.BUYER_PAYS else int(fee_raw)
    return gross_sales, eo_fee


async def _get_event_payouts(db: AsyncSession, event_id: UUID) -> list[Payout]:
    query = (
        select(Payout)
        .where(Payout.event_id == event_id)
        .order_by(Payout.created_at.desc())
    )
    return list((await db.execute(query)).scalars().all())


def _build_payout_terms(
    *,
    event: Event,
    organizer: OrganizerProfile,
    gross_sales: int,
    eo_fee_total: int,
    existing_payouts: list[Payout],
    now: datetime,
) -> list[PayoutTermEligibility]:
    """
    Menghitung rincian termin payout sesuai BUSINESS_FINANCE_SOP.md:
    - EO baru (completed_events_count == 0): 80% di H+1 & 20% di H+5 (tanpa selisih pembulatan).
    - EO berpengalaman (completed_events_count >= 1): 100% di H+1.
    """
    # Ambil status terbaru per termin (prioritaskan yang aktif jika pernah ditolak lalu diajukan ulang)
    status_by_term: dict[PayoutTerm, PayoutStatus] = {}
    for p in existing_payouts:
        if p.payout_term not in status_by_term or p.status in ACTIVE_PAYOUT_STATUSES:
            status_by_term[p.payout_term] = p.status

    h_plus_1 = event.end_time + timedelta(days=1)
    h_plus_5 = event.end_time + timedelta(days=5)

    # Jika sebelumnya sudah ada pengajuan bertahap untuk event ini, tetap pertahankan mode bertahap
    already_split = (
        PayoutTerm.TERM_1_80 in status_by_term or PayoutTerm.TERM_2_20 in status_by_term
    )
    is_new_eo = (organizer.completed_events_count == 0) or already_split

    if is_new_eo:
        t1_gross = (gross_sales * 80) // 100
        t1_fee = (eo_fee_total * 80) // 100
        t1_net = t1_gross - t1_fee

        t2_gross = gross_sales - t1_gross
        t2_fee = eo_fee_total - t1_fee
        t2_net = t2_gross - t2_fee

        return [
            PayoutTermEligibility(
                payout_term=PayoutTerm.TERM_1_80,
                eligible_at=h_plus_1,
                is_eligible_now=(
                    event.status == EventStatus.PUBLISHED
                    and now >= h_plus_1
                    and t1_net > 0
                    and status_by_term.get(PayoutTerm.TERM_1_80) not in ACTIVE_PAYOUT_STATUSES
                ),
                gross_amount=t1_gross,
                platform_fee_total=t1_fee,
                net_amount=t1_net,
                existing_status=status_by_term.get(PayoutTerm.TERM_1_80),
            ),
            PayoutTermEligibility(
                payout_term=PayoutTerm.TERM_2_20,
                eligible_at=h_plus_5,
                is_eligible_now=(
                    event.status == EventStatus.PUBLISHED
                    and now >= h_plus_5
                    and t2_net > 0
                    and status_by_term.get(PayoutTerm.TERM_2_20) not in ACTIVE_PAYOUT_STATUSES
                ),
                gross_amount=t2_gross,
                platform_fee_total=t2_fee,
                net_amount=t2_net,
                existing_status=status_by_term.get(PayoutTerm.TERM_2_20),
            ),
        ]

    full_net = gross_sales - eo_fee_total
    return [
        PayoutTermEligibility(
            payout_term=PayoutTerm.FULL,
            eligible_at=h_plus_1,
            is_eligible_now=(
                event.status == EventStatus.PUBLISHED
                and now >= h_plus_1
                and full_net > 0
                and status_by_term.get(PayoutTerm.FULL) not in ACTIVE_PAYOUT_STATUSES
            ),
            gross_amount=gross_sales,
            platform_fee_total=eo_fee_total,
            net_amount=full_net,
            existing_status=status_by_term.get(PayoutTerm.FULL),
        )
    ]


# ==============================================================================
# 1. EO PAYOUT ELIGIBILITY, PENGAJUAN & RIWAYAT
# ==============================================================================


async def get_payout_eligibility(
    db: AsyncSession,
    *,
    organizer: OrganizerProfile,
    event_id: UUID,
) -> PayoutEligibilityResponse:
    """Menampilkan rincian kelayakan pencairan dana untuk sebuah event milik EO."""
    event = await event_repo.get_event_by_id(db, event_id)
    if event is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event tidak ditemukan.",
            code="NOT_FOUND",
        )
    if event.organizer_id != organizer.id:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak memiliki izin untuk melihat data payout event ini.",
            code="FORBIDDEN",
        )

    gross_sales, eo_fee_total = await _get_event_sales_totals(db, event)
    existing_payouts = await _get_event_payouts(db, event.id)
    now = datetime.now(UTC)

    terms = _build_payout_terms(
        event=event,
        organizer=organizer,
        gross_sales=gross_sales,
        eo_fee_total=eo_fee_total,
        existing_payouts=existing_payouts,
        now=now,
    )
    return PayoutEligibilityResponse(
        event_id=event.id,
        event_title=event.title,
        event_end_time=event.end_time,
        is_new_organizer=organizer.completed_events_count == 0,
        event_gross_sales=gross_sales,
        event_platform_fee_eo_portion=eo_fee_total,
        event_net_revenue=gross_sales - eo_fee_total,
        terms=terms,
    )


async def request_payout(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    current_user: User,
    payload: PayoutCreateRequest,
    ip_address: str,
) -> PayoutResponse:
    """Mengajukan pencairan dana EO setelah memenuhi seluruh guardrail SOP Finansial."""
    now = datetime.now(UTC)
    created_payout_id: UUID

    async with db.begin():
        organizer = await organizer_repo.get_organizer_by_id(db, organizer_id, for_update=True)
        if organizer is None or organizer.kyc_status != KycStatus.VERIFIED:
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Profil EO Anda harus berstatus KYC 'verified' untuk mengajukan payout.",
                code="KYC_NOT_VERIFIED",
            )

        event = await event_repo.get_event_by_id(db, payload.event_id, for_update=True)
        if event is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Event tidak ditemukan.",
                code="NOT_FOUND",
            )
        if event.organizer_id != organizer.id:
            raise AppError(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Anda tidak memiliki izin mengajukan payout untuk event ini.",
                code="FORBIDDEN",
            )
        if event.status != EventStatus.PUBLISHED:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Payout hanya dapat diajukan untuk event berstatus 'published'.",
                code="CONFLICT",
            )

        gross_sales, eo_fee_total = await _get_event_sales_totals(db, event)
        existing_payouts = await _get_event_payouts(db, event.id)
        terms = _build_payout_terms(
            event=event,
            organizer=organizer,
            gross_sales=gross_sales,
            eo_fee_total=eo_fee_total,
            existing_payouts=existing_payouts,
            now=now,
        )

        selected_term = next((t for t in terms if t.payout_term == payload.payout_term), None)
        if selected_term is None:
            allowed_names = ", ".join(t.payout_term.value for t in terms)
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Termin payout tidak sesuai untuk akun EO Anda. Termin tersedia: {allowed_names}.",
                code="BAD_REQUEST",
            )

        if selected_term.existing_status in ACTIVE_PAYOUT_STATUSES:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Termin payout untuk acara ini sudah pernah diajukan atau telah ditransfer.",
                code="DUPLICATE_PAYOUT_TERM",
            )

        if now < selected_term.eligible_at:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Belum memasuki jadwal pencairan. Termin '{selected_term.payout_term.value}' "
                    f"baru dapat diajukan mulai {selected_term.eligible_at.isoformat()}."
                ),
                code="BAD_REQUEST",
            )

        if selected_term.net_amount <= 0:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tidak terdapat dana bersih yang dapat dicairkan pada acara ini.",
                code="BAD_REQUEST",
            )

        bank_snapshot = {
            "bank_name": organizer.bank_name,
            "bank_account_number": organizer.bank_account_number,
            "bank_account_holder": organizer.bank_account_holder,
        }
        payout = Payout(
            organizer_id=organizer.id,
            event_id=event.id,
            payout_term=selected_term.payout_term,
            eligible_at=selected_term.eligible_at,
            gross_amount=selected_term.gross_amount,
            platform_fee_total=selected_term.platform_fee_total,
            net_amount=selected_term.net_amount,
            bank_snapshot=bank_snapshot,
            status=PayoutStatus.REQUESTED,
        )
        db.add(payout)
        await db.flush()
        created_payout_id = payout.id

        await record_audit_log(
            db,
            actor_id=current_user.id,
            actor_role=current_user.role.value,
            action="payout.requested",
            entity_type="payout",
            entity_id=payout.id,
            before_data=None,
            after_data={
                "event_id": str(event.id),
                "payout_term": payout.payout_term.value,
                "net_amount": payout.net_amount,
                "bank_name": organizer.bank_name,
                "bank_account_number": mask_bank_account(organizer.bank_account_number),
            },
            ip_address=ip_address,
        )

    loaded = await _load_payout_with_relations(db, created_payout_id)
    if loaded is None:
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memuat pengajuan payout yang baru dibuat.",
            code="INTERNAL_SERVER_ERROR",
        )
    return _to_payout_response(loaded)


async def _load_payout_with_relations(
    db: AsyncSession, payout_id: UUID, *, for_update: bool = False
) -> Payout | None:
    query = (
        select(Payout)
        .options(
            selectinload(Payout.event),
            selectinload(Payout.organizer),
        )
        .where(Payout.id == payout_id)
    )
    if for_update:
        query = query.with_for_update()
    return (await db.execute(query)).scalar_one_or_none()


async def list_eo_payouts(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    status_filter: PayoutStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[PayoutResponse], PaginationMeta]:
    """Mengembalikan riwayat pengajuan pencairan dana milik EO."""
    filters = [Payout.organizer_id == organizer_id]
    if status_filter is not None:
        filters.append(Payout.status == status_filter)

    total_items = int((await db.execute(select(func.count(Payout.id)).where(*filters))).scalar_one())
    offset = (page - 1) * per_page
    query = (
        select(Payout)
        .options(selectinload(Payout.event))
        .where(*filters)
        .order_by(Payout.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(query)).scalars().all())
    return [_to_payout_response(p) for p in items], _make_pagination_meta(page, per_page, total_items)


# ==============================================================================
# 2. MANAJEMEN PAYOUT OLEH ADMIN
# ==============================================================================


async def list_admin_payouts(
    db: AsyncSession,
    *,
    status_filter: PayoutStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[AdminPayoutItemResponse], PaginationMeta]:
    """Mengembalikan daftar seluruh pengajuan payout untuk panel keuangan Admin."""
    filters = []
    if status_filter is not None:
        filters.append(Payout.status == status_filter)

    total_items = int((await db.execute(select(func.count(Payout.id)).where(*filters))).scalar_one())
    offset = (page - 1) * per_page
    query = (
        select(Payout)
        .options(selectinload(Payout.event), selectinload(Payout.organizer))
        .where(*filters)
        .order_by(Payout.created_at.desc())
        .offset(offset)
        .limit(per_page)
    )
    items = list((await db.execute(query)).scalars().all())
    return [_to_admin_payout_response(p) for p in items], _make_pagination_meta(
        page, per_page, total_items
    )


async def process_payout_by_admin(
    db: AsyncSession,
    *,
    admin_user: User,
    payout_id: UUID,
    payload: AdminPayoutProcessRequest,
    ip_address: str,
) -> AdminPayoutItemResponse:
    """
    Memproses payout oleh Admin:
    - approve: requested -> approved
    - transfer: approved -> transferred (+ increment completed_events_count jika seluruh termin lunas)
    - reject: requested/approved -> rejected
    """
    now = datetime.now(UTC)

    async with db.begin():
        payout = await _load_payout_with_relations(db, payout_id, for_update=True)
        if payout is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Pengajuan payout tidak ditemukan.",
                code="NOT_FOUND",
            )

        before_status = payout.status.value

        if payload.action == "approve":
            if payout.status != PayoutStatus.REQUESTED:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Hanya payout berstatus 'requested' yang dapat disetujui.",
                    code="CONFLICT",
                )
            payout.status = PayoutStatus.APPROVED
            payout.processed_by = admin_user.id
            audit_action = "payout.approved"

        elif payload.action == "transfer":
            if payout.status != PayoutStatus.APPROVED:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Payout harus berstatus 'approved' sebelum ditandai 'transferred'.",
                    code="CONFLICT",
                )
            payout.status = PayoutStatus.TRANSFERRED
            payout.transfer_reference = payload.transfer_reference.strip()  # type: ignore[union-attr]
            payout.transferred_at = now
            payout.processed_by = admin_user.id
            audit_action = "payout.transferred"

            await db.flush()

            # Periksa apakah seluruh termin payout untuk event ini sudah tuntas ditransfer
            event_payouts = await _get_event_payouts(db, payout.event_id)
            transferred_terms = {
                p.payout_term for p in event_payouts if p.status == PayoutStatus.TRANSFERRED
            }
            event_fully_settled = (payout.payout_term == PayoutTerm.FULL) or (
                PayoutTerm.TERM_1_80 in transferred_terms
                and PayoutTerm.TERM_2_20 in transferred_terms
            )
            if event_fully_settled:
                org = await organizer_repo.get_organizer_by_id(
                    db, payout.organizer_id, for_update=True
                )
                if org is not None:
                    org.completed_events_count += 1

        else:  # reject
            if payout.status not in (PayoutStatus.REQUESTED, PayoutStatus.APPROVED):
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Hanya payout berstatus 'requested' atau 'approved' yang dapat ditolak.",
                    code="CONFLICT",
                )
            payout.status = PayoutStatus.REJECTED
            payout.rejection_reason = payload.rejection_reason.strip()  # type: ignore[union-attr]
            payout.processed_by = admin_user.id
            audit_action = "payout.rejected"

        await db.flush()

        await record_audit_log(
            db,
            actor_id=admin_user.id,
            actor_role=admin_user.role.value,
            action=audit_action,
            entity_type="payout",
            entity_id=payout.id,
            before_data={"status": before_status},
            after_data={
                "status": payout.status.value,
                "transfer_reference": payout.transfer_reference,
                "rejection_reason": payout.rejection_reason,
                "net_amount": payout.net_amount,
            },
            ip_address=ip_address,
        )

    reloaded = await _load_payout_with_relations(db, payout_id)
    if reloaded is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Pengajuan payout tidak ditemukan.",
            code="NOT_FOUND",
        )
    return _to_admin_payout_response(reloaded)
