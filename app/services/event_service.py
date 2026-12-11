"""Service layer untuk Katalog Event Publik, Manajemen Event/Tier EO, & Moderasi Admin."""

import math
import re
import secrets
from datetime import UTC, datetime
from uuid import UUID

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.models.enums import EventStatus
from app.models.event import Event, TicketTier
from app.models.user import OrganizerProfile, User
from app.repositories import event_repo, setting_repo
from app.schemas.common import PaginationMeta
from app.schemas.event import (
    AdminEventItemResponse,
    AdminEventModerateRequest,
    EoEventResponse,
    EoTicketTierResponse,
    EventCreateRequest,
    EventUpdateRequest,
    PublicEventDetailResponse,
    PublicEventListItem,
    PublicOrganizerBrief,
    PublicTicketTierResponse,
    TicketTierCreateRequest,
    TicketTierUpdateRequest,
)
from app.services.audit_service import record_audit_log


def _make_pagination_meta(page: int, per_page: int, total_items: int) -> PaginationMeta:
    total_pages = math.ceil(total_items / per_page) if total_items > 0 else 0
    return PaginationMeta(
        page=page,
        per_page=per_page,
        total_items=total_items,
        total_pages=total_pages,
    )


def _slugify(text: str) -> str:
    """Mengubah judul acara menjadi slug ramah URL (lowercase, huruf-angka-strip)."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug[:180] or "event"


async def _generate_unique_slug(db: AsyncSession, title: str) -> str:
    """Membuat slug unik di tabel events (menambah akhiran acak jika sudah dipakai)."""
    base_slug = _slugify(title)
    candidate = base_slug
    for _ in range(5):
        if not await event_repo.slug_exists(db, candidate):
            return candidate
        candidate = f"{base_slug}-{secrets.token_hex(3)}"
    return f"{base_slug}-{secrets.token_hex(5)}"


def _to_eo_tier(tier: TicketTier) -> EoTicketTierResponse:
    return EoTicketTierResponse(
        id=tier.id,
        event_id=tier.event_id,
        name=tier.name,
        price=tier.price,
        quota_total=tier.quota_total,
        quota_locked=tier.quota_locked,
        quota_sold=tier.quota_sold,
        quota_available=tier.quota_available,
        sales_start=tier.sales_start,
        sales_end=tier.sales_end,
        created_at=tier.created_at,
        updated_at=tier.updated_at,
    )


def _to_eo_event(event: Event) -> EoEventResponse:
    sorted_tiers = sorted(event.ticket_tiers, key=lambda t: (t.price, t.created_at))
    return EoEventResponse(
        id=event.id,
        organizer_id=event.organizer_id,
        title=event.title,
        slug=event.slug,
        description=event.description,
        category=event.category,
        city=event.city,
        venue_name=event.venue_name,
        banner_url=event.banner_url,
        start_time=event.start_time,
        end_time=event.end_time,
        fee_model=event.fee_model,
        platform_fee_rate_bps=event.platform_fee_rate_bps,
        platform_fee_min_per_ticket=event.platform_fee_min_per_ticket,
        status=event.status,
        moderation_note=event.moderation_note,
        approved_by=event.approved_by,
        ticket_tiers=[_to_eo_tier(t) for t in sorted_tiers],
        created_at=event.created_at,
        updated_at=event.updated_at,
    )


def _to_admin_event(event: Event) -> AdminEventItemResponse:
    base = _to_eo_event(event)
    return AdminEventItemResponse(
        **base.model_dump(),
        organizer_name=event.organizer.organization_name,
    )


def _ensure_event_ownership(event: Event | None, organizer_id: UUID) -> Event:
    """Memastikan event ada dan benar-benar dimiliki oleh EO pemanggil."""
    if event is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event tidak ditemukan.",
            code="NOT_FOUND",
        )
    if event.organizer_id != organizer_id:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Anda tidak memiliki izin untuk mengelola event ini.",
            code="FORBIDDEN",
        )
    return event


# ==============================================================================
# 1. KATALOG EVENT PUBLIK
# ==============================================================================


async def list_public_events(
    db: AsyncSession,
    *,
    q: str | None = None,
    category: str | None = None,
    city: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    per_page: int = 12,
) -> tuple[list[PublicEventListItem], PaginationMeta]:
    """Mengembalikan katalog event berstatus published beserta harga terendah."""
    events, total_items = await event_repo.list_public_events(
        db,
        q=q,
        category=category,
        city=city,
        date_from=date_from,
        date_to=date_to,
        page=page,
        per_page=per_page,
    )

    items: list[PublicEventListItem] = []
    for event in events:
        min_price = min((t.price for t in event.ticket_tiers), default=None)
        items.append(
            PublicEventListItem(
                id=event.id,
                slug=event.slug,
                title=event.title,
                category=event.category,
                city=event.city,
                venue_name=event.venue_name,
                banner_url=event.banner_url,
                start_time=event.start_time,
                end_time=event.end_time,
                min_price=min_price,
                organizer_name=event.organizer.organization_name,
            )
        )

    return items, _make_pagination_meta(page, per_page, total_items)


async def get_public_event_detail(db: AsyncSession, slug: str) -> PublicEventDetailResponse:
    """Mengembalikan detail event published dan ketersediaan kuota tier real-time."""
    event = await event_repo.get_public_event_by_slug(db, slug)
    if event is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event tidak ditemukan atau belum tayang.",
            code="NOT_FOUND",
        )

    now = datetime.now(UTC)
    sorted_tiers = sorted(event.ticket_tiers, key=lambda t: (t.price, t.created_at))

    public_tiers = [
        PublicTicketTierResponse(
            id=tier.id,
            name=tier.name,
            price=tier.price,
            quota_total=tier.quota_total,
            quota_available=tier.quota_available,
            sales_start=tier.sales_start,
            sales_end=tier.sales_end,
            is_on_sale=(tier.sales_start <= now <= tier.sales_end) and (tier.quota_available > 0),
        )
        for tier in sorted_tiers
    ]

    return PublicEventDetailResponse(
        id=event.id,
        slug=event.slug,
        title=event.title,
        description=event.description,
        category=event.category,
        city=event.city,
        venue_name=event.venue_name,
        banner_url=event.banner_url,
        start_time=event.start_time,
        end_time=event.end_time,
        fee_model=event.fee_model,
        organizer=PublicOrganizerBrief(
            id=event.organizer.id,
            organization_name=event.organizer.organization_name,
        ),
        ticket_tiers=public_tiers,
    )


# ==============================================================================
# 2. MANAJEMEN EVENT & TIER OLEH EVENT ORGANIZER (EO)
# ==============================================================================


async def list_eo_events(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    status_filter: EventStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[EoEventResponse], PaginationMeta]:
    """Mengembalikan daftar seluruh event milik EO tertentu."""
    events, total_items = await event_repo.list_eo_events(
        db,
        organizer_id=organizer_id,
        status_filter=status_filter,
        page=page,
        per_page=per_page,
    )
    return [_to_eo_event(e) for e in events], _make_pagination_meta(page, per_page, total_items)


async def create_eo_event(
    db: AsyncSession,
    *,
    organizer: OrganizerProfile,
    current_user: User,
    payload: EventCreateRequest,
    ip_address: str,
) -> EoEventResponse:
    """Membuat draf event baru dengan snapshot tarif komisi dari platform_settings."""
    async with db.begin():
        fee_cfg = await setting_repo.get_setting_value(
            db, "default_fee_config", setting_repo.DEFAULT_FEE_CONFIG
        )
        rate_bps = int(fee_cfg.get("rate_bps", 500))
        min_per_ticket = int(fee_cfg.get("min_per_ticket", 3000))

        slug = await _generate_unique_slug(db, payload.title)
        new_event = Event(
            organizer_id=organizer.id,
            title=payload.title.strip(),
            slug=slug,
            description=payload.description.strip(),
            category=payload.category,
            city=payload.city.strip(),
            venue_name=payload.venue_name.strip(),
            banner_url=payload.banner_url.strip() if payload.banner_url else None,
            start_time=payload.start_time,
            end_time=payload.end_time,
            fee_model=payload.fee_model,
            platform_fee_rate_bps=rate_bps,
            platform_fee_min_per_ticket=min_per_ticket,
            status=EventStatus.DRAFT,
        )
        db.add(new_event)
        await db.flush()

        await record_audit_log(
            db,
            actor_id=current_user.id,
            actor_role=current_user.role.value,
            action="event.created",
            entity_type="event",
            entity_id=new_event.id,
            before_data=None,
            after_data={
                "title": new_event.title,
                "slug": new_event.slug,
                "fee_model": new_event.fee_model.value,
                "status": new_event.status.value,
            },
            ip_address=ip_address,
        )
        event_id = new_event.id

    loaded = await event_repo.get_event_by_id(db, event_id)
    if loaded is None:
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memuat event yang baru dibuat.",
            code="INTERNAL_SERVER_ERROR",
        )
    return _to_eo_event(loaded)


async def get_eo_event(
    db: AsyncSession, *, organizer_id: UUID, event_id: UUID
) -> EoEventResponse:
    """Mengambil detail satu event milik EO."""
    event = _ensure_event_ownership(await event_repo.get_event_by_id(db, event_id), organizer_id)
    return _to_eo_event(event)


async def update_eo_event(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    current_user: User,
    event_id: UUID,
    payload: EventUpdateRequest,
    ip_address: str,
) -> EoEventResponse:
    """Memperbarui event milik EO (melarang perubahan fee_model setelah published)."""
    async with db.begin():
        event = _ensure_event_ownership(
            await event_repo.get_event_by_id(db, event_id, for_update=True),
            organizer_id,
        )

        if event.status == EventStatus.CANCELLED:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Event yang sudah dibatalkan tidak dapat diubah.",
                code="CONFLICT",
            )

        if (
            payload.fee_model is not None
            and payload.fee_model != event.fee_model
            and event.status == EventStatus.PUBLISHED
        ):
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Model pembebanan komisi (fee_model) tidak dapat diubah setelah event tayang.",
                code="CONFLICT",
            )

        new_start = payload.start_time if payload.start_time is not None else event.start_time
        new_end = payload.end_time if payload.end_time is not None else event.end_time
        if new_end <= new_start:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Waktu selesai acara (end_time) harus lebih besar dari start_time.",
                code="BAD_REQUEST",
            )

        before_data = {
            "title": event.title,
            "venue_name": event.venue_name,
            "fee_model": event.fee_model.value,
            "status": event.status.value,
        }

        if payload.title is not None:
            event.title = payload.title.strip()
        if payload.description is not None:
            event.description = payload.description.strip()
        if payload.category is not None:
            event.category = payload.category
        if payload.city is not None:
            event.city = payload.city.strip()
        if payload.venue_name is not None:
            event.venue_name = payload.venue_name.strip()
        if payload.banner_url is not None:
            event.banner_url = payload.banner_url.strip() or None
        event.start_time = new_start
        event.end_time = new_end
        if payload.fee_model is not None:
            event.fee_model = payload.fee_model

        await db.flush()

        await record_audit_log(
            db,
            actor_id=current_user.id,
            actor_role=current_user.role.value,
            action="event.updated",
            entity_type="event",
            entity_id=event.id,
            before_data=before_data,
            after_data={
                "title": event.title,
                "venue_name": event.venue_name,
                "fee_model": event.fee_model.value,
                "status": event.status.value,
            },
            ip_address=ip_address,
        )

    return await get_eo_event(db, organizer_id=organizer_id, event_id=event_id)


async def submit_eo_event_for_review(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    current_user: User,
    event_id: UUID,
    ip_address: str,
) -> EoEventResponse:
    """Mengajukan draf event ke Admin untuk moderasi tayang (draft -> pending_review)."""
    async with db.begin():
        event = _ensure_event_ownership(
            await event_repo.get_event_by_id(db, event_id, for_update=True),
            organizer_id,
        )

        if event.status != EventStatus.DRAFT:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Hanya event berstatus 'draft' yang dapat diajukan untuk moderasi.",
                code="CONFLICT",
            )

        if len(event.ticket_tiers) == 0:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tambahkan minimal satu kategori tiket sebelum mengajukan moderasi.",
                code="BAD_REQUEST",
            )

        event.status = EventStatus.PENDING_REVIEW
        event.moderation_note = None
        await db.flush()

        await record_audit_log(
            db,
            actor_id=current_user.id,
            actor_role=current_user.role.value,
            action="event.submitted",
            entity_type="event",
            entity_id=event.id,
            before_data={"status": EventStatus.DRAFT.value},
            after_data={"status": EventStatus.PENDING_REVIEW.value},
            ip_address=ip_address,
        )

    return await get_eo_event(db, organizer_id=organizer_id, event_id=event_id)


async def create_ticket_tier(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    event_id: UUID,
    payload: TicketTierCreateRequest,
) -> EoTicketTierResponse:
    """Menambahkan kategori tiket baru ke event milik EO."""
    async with db.begin():
        event = _ensure_event_ownership(
            await event_repo.get_event_by_id(db, event_id),
            organizer_id,
        )
        if event.status == EventStatus.CANCELLED:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Tidak dapat menambah kategori tiket pada event yang dibatalkan.",
                code="CONFLICT",
            )

        tier = TicketTier(
            event_id=event.id,
            name=payload.name.strip(),
            price=payload.price,
            quota_total=payload.quota_total,
            sales_start=payload.sales_start,
            sales_end=payload.sales_end,
        )
        db.add(tier)
        await db.flush()
        tier_id = tier.id

    loaded = await event_repo.get_tier_by_id(db, tier_id=tier_id, event_id=event_id)
    if loaded is None:
        raise AppError(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Gagal memuat kategori tiket yang baru dibuat.",
            code="INTERNAL_SERVER_ERROR",
        )
    return _to_eo_tier(loaded)


async def update_ticket_tier(
    db: AsyncSession,
    *,
    organizer_id: UUID,
    event_id: UUID,
    tier_id: UUID,
    payload: TicketTierUpdateRequest,
) -> EoTicketTierResponse:
    """
    Memperbarui kategori tiket dengan guardrail integritas stok & harga:
    - quota_total tidak boleh diturunkan di bawah (quota_sold + quota_locked).
    - price tidak boleh diubah jika sudah ada tiket terjual atau terkunci.
    """
    async with db.begin():
        event = _ensure_event_ownership(
            await event_repo.get_event_by_id(db, event_id),
            organizer_id,
        )
        if event.status == EventStatus.CANCELLED:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Tidak dapat mengubah kategori tiket pada event yang dibatalkan.",
                code="CONFLICT",
            )

        tier = await event_repo.get_tier_by_id(
            db, tier_id=tier_id, event_id=event_id, for_update=True
        )
        if tier is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Kategori tiket tidak ditemukan.",
                code="NOT_FOUND",
            )

        committed_quota = tier.quota_sold + tier.quota_locked

        if payload.quota_total is not None and payload.quota_total < committed_quota:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Total kuota tidak boleh kurang dari jumlah tiket terjual dan terkunci "
                    f"saat ini ({committed_quota})."
                ),
                code="CONFLICT",
            )

        if payload.price is not None and payload.price != tier.price and committed_quota > 0:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Harga tiket tidak dapat diubah karena sudah ada transaksi pada kategori ini.",
                code="CONFLICT",
            )

        new_sales_start = (
            payload.sales_start if payload.sales_start is not None else tier.sales_start
        )
        new_sales_end = payload.sales_end if payload.sales_end is not None else tier.sales_end
        if new_sales_end <= new_sales_start:
            raise AppError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Waktu akhir penjualan (sales_end) harus setelah sales_start.",
                code="BAD_REQUEST",
            )

        if payload.name is not None:
            tier.name = payload.name.strip()
        if payload.price is not None:
            tier.price = payload.price
        if payload.quota_total is not None:
            tier.quota_total = payload.quota_total
        tier.sales_start = new_sales_start
        tier.sales_end = new_sales_end

        await db.flush()

    loaded = await event_repo.get_tier_by_id(db, tier_id=tier_id, event_id=event_id)
    if loaded is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Kategori tiket tidak ditemukan.",
            code="NOT_FOUND",
        )
    return _to_eo_tier(loaded)


# ==============================================================================
# 3. MODERASI & PEMBATALAN EVENT OLEH ADMIN
# ==============================================================================


async def list_events_for_admin(
    db: AsyncSession,
    *,
    status_filter: EventStatus | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[list[AdminEventItemResponse], PaginationMeta]:
    """Mengembalikan daftar seluruh event untuk panel moderasi Admin."""
    events, total_items = await event_repo.list_admin_events(
        db, status_filter=status_filter, page=page, per_page=per_page
    )
    return [_to_admin_event(e) for e in events], _make_pagination_meta(page, per_page, total_items)


async def moderate_event(
    db: AsyncSession,
    *,
    admin_user: User,
    event_id: UUID,
    payload: AdminEventModerateRequest,
    ip_address: str,
) -> AdminEventItemResponse:
    """
    Memproses moderasi event oleh Admin:
    - approve: pending_review -> published
    - request_revision: pending_review -> draft (+ moderation_note)
    - cancel: -> cancelled, bekukan payout aktif & batalkan tiket valid secara atomik
    """
    async with db.begin():
        event = await event_repo.get_event_by_id(db, event_id, for_update=True)
        if event is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Event tidak ditemukan.",
                code="NOT_FOUND",
            )

        before_status = event.status.value
        note = payload.moderation_note.strip() if payload.moderation_note else None
        extra_audit_data: dict[str, int | str | None] = {}

        if payload.action == "approve":
            if event.status != EventStatus.PENDING_REVIEW:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Hanya event berstatus 'pending_review' yang dapat disetujui tayang.",
                    code="CONFLICT",
                )
            if len(event.ticket_tiers) == 0:
                raise AppError(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Event belum memiliki kategori tiket sehingga tidak dapat ditayangkan.",
                    code="BAD_REQUEST",
                )
            event.status = EventStatus.PUBLISHED
            event.approved_by = admin_user.id
            event.moderation_note = note
            audit_action = "event.approved"

        elif payload.action == "request_revision":
            if event.status != EventStatus.PENDING_REVIEW:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Permintaan revisi hanya berlaku untuk event berstatus 'pending_review'.",
                    code="CONFLICT",
                )
            event.status = EventStatus.DRAFT
            event.moderation_note = note
            audit_action = "event.revision_requested"

        else:  # payload.action == "cancel"
            if event.status == EventStatus.CANCELLED:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Event ini sudah berstatus dibatalkan.",
                    code="CONFLICT",
                )
            event.status = EventStatus.CANCELLED
            event.moderation_note = note
            frozen_payouts, cancelled_tickets = (
                await event_repo.freeze_event_payouts_and_cancel_tickets(
                    db,
                    event_id=event.id,
                    reason=note or "Event dibatalkan oleh Admin",
                )
            )
            extra_audit_data = {
                "frozen_payouts_count": frozen_payouts,
                "cancelled_tickets_count": cancelled_tickets,
            }
            audit_action = "event.cancelled"

        await db.flush()

        await record_audit_log(
            db,
            actor_id=admin_user.id,
            actor_role=admin_user.role.value,
            action=audit_action,
            entity_type="event",
            entity_id=event.id,
            before_data={"status": before_status},
            after_data={
                "status": event.status.value,
                "moderation_note": event.moderation_note,
                **extra_audit_data,
            },
            ip_address=ip_address,
        )

    loaded = await event_repo.get_event_by_id(db, event_id)
    if loaded is None:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Event tidak ditemukan.",
            code="NOT_FOUND",
        )
    return _to_admin_event(loaded)
