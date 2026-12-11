"""Router E-Ticket Pembeli (/api/v1/tickets/*)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.enums import TicketStatus
from app.models.user import User
from app.schemas.common import PaginatedResponse, SuccessResponse
from app.schemas.order import TicketResponse
from app.services import order_service

router = APIRouter(prefix="/tickets", tags=["Buyer E-Tickets"])


@router.get(
    "",
    response_model=PaginatedResponse[TicketResponse],
)
async def list_my_tickets(
    ticket_status: TicketStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[TicketResponse]:
    """Menampilkan daftar seluruh e-ticket milik pembeli aktif."""
    items, meta = await order_service.list_my_tickets(
        db,
        buyer=current_user,
        ticket_status=ticket_status,
        page=page,
        per_page=per_page,
    )
    return PaginatedResponse(
        message="Daftar e-ticket berhasil dimuat",
        data=items,
        meta=meta,
    )


@router.get(
    "/{ticket_id}",
    response_model=SuccessResponse[TicketResponse],
)
async def get_ticket_detail(
    ticket_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[TicketResponse]:
    """Menampilkan detail satu e-ticket beserta qr_token untuk dirender menjadi QR Code."""
    ticket = await order_service.get_ticket_detail(
        db, current_user=current_user, ticket_id=ticket_id
    )
    return SuccessResponse(
        message="Detail e-ticket dimuat",
        data=ticket,
    )
