"""Router Webhook Payment Gateway (/api/v1/webhooks/payment)."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_client_ip
from app.schemas.common import SuccessResponse
from app.schemas.order import WebhookOutcomeResponse
from app.services import webhook_service

router = APIRouter(prefix="/webhooks", tags=["Payment Webhooks"])


@router.post(
    "/payment",
    response_model=SuccessResponse[WebhookOutcomeResponse],
)
async def receive_payment_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[WebhookOutcomeResponse]:
    """
    Endpoint server-to-server penerima notifikasi pelunasan Payment Gateway.
    Tidak menggunakan cookie sesi; wajib diverifikasi via tanda tangan HMAC-SHA256.
    """
    raw_body = await request.body()
    outcome = await webhook_service.process_payment_webhook(
        db,
        raw_body=raw_body,
        headers=request.headers,
        ip_address=get_client_ip(request),
    )
    return SuccessResponse(message="Webhook diproses", data=outcome)
