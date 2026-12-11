"""Router Simulator Mock Payment Gateway (HANYA didaftarkan saat APP_ENV=development)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_client_ip, get_current_user
from app.models.user import User
from app.schemas.common import SuccessResponse
from app.schemas.order import MockPgSimulateRequest, WebhookOutcomeResponse
from app.services import webhook_service

router = APIRouter(prefix="/mock-pg", tags=["Mock PG Simulator (Dev Only)"])


@router.post(
    "/simulate",
    response_model=SuccessResponse[WebhookOutcomeResponse],
)
async def simulate_payment(
    payload: MockPgSimulateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[WebhookOutcomeResponse]:
    """
    Menstimulasikan pelunasan lokal ('paid', 'duplicate_paid', atau 'late_payment')
    dengan menandatangani payload memakai HMAC-SHA256 asli dan memanggil handler webhook.
    """
    outcome = await webhook_service.simulate_mock_payment(
        db,
        current_user=current_user,
        payload=payload,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(
        message="Simulasi pembayaran Mock PG selesai diproses",
        data=outcome,
    )
