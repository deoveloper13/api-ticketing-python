"""Router Katalog Event Publik (/api/v1/events/*)."""

from datetime import datetime

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.common import PaginatedResponse, SuccessResponse
from app.schemas.event import PublicEventDetailResponse, PublicEventListItem
from app.services import event_service

router = APIRouter(prefix="/events", tags=["Public Catalog"])


@router.get(
    "",
    response_model=PaginatedResponse[PublicEventListItem],
)
async def list_public_events(
    q: str | None = Query(default=None, description="Cari judul acara atau nama venue"),
    category: str | None = Query(default=None, description="Filter kategori acara"),
    city: str | None = Query(default=None, description="Filter kota atau 'Online'"),
    date_from: datetime | None = Query(default=None, description="Mulai dari tanggal (ISO-8601)"),
    date_to: datetime | None = Query(default=None, description="Sampai tanggal (ISO-8601)"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=12, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[PublicEventListItem]:
    """Menampilkan daftar event berstatus published untuk seluruh pengunjung."""
    items, meta = await event_service.list_public_events(
        db,
        q=q,
        category=category,
        city=city,
        date_from=date_from,
        date_to=date_to,
        page=page,
        per_page=per_page,
    )
    return PaginatedResponse(
        message="Daftar event dimuat",
        data=items,
        meta=meta,
    )


@router.get(
    "/{slug}",
    response_model=SuccessResponse[PublicEventDetailResponse],
)
async def get_public_event_detail(
    slug: str,
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[PublicEventDetailResponse]:
    """Menampilkan detail event published beserta ketersediaan kuota tier real-time."""
    detail = await event_service.get_public_event_detail(db, slug)
    return SuccessResponse(
        message="Detail event dimuat",
        data=detail,
    )
