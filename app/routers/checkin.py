"""Router Check-In Lapangan Atomik (/api/v1/check-in)."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import rate_limit, require_roles
from app.models.enums import UserRole
from app.models.user import User
from app.schemas.common import SuccessResponse
from app.schemas.operations import CheckInRequest, CheckInResponse
from app.services import checkin_service

router = APIRouter(tags=["Check-In Lapangan"])


@router.post(
    "/check-in",
    response_model=SuccessResponse[CheckInResponse],
    dependencies=[Depends(rate_limit("checkin_scan", max_requests=60, window_seconds=60))],
)
async def scan_checkin(
    payload: CheckInRequest,
    scanner_user: User = Depends(require_roles(UserRole.EO, UserRole.ADMIN)),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[CheckInResponse]:
    """
    Memvalidasi QR Code peserta secara atomik (< 1 detik).
    Menolak pemindaian ganda dengan HTTP 409 ALREADY_CHECKED_IN.
    """
    result = await checkin_service.perform_atomic_checkin(
        db, scanner_user=scanner_user, payload=payload
    )
    return SuccessResponse(
        message="Check-in berhasil",
        data=result,
    )
