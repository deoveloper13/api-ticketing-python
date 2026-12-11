"""Router Checkout, Preview Biaya, Riwayat Pesanan, & Pembatalan (/api/v1/orders/*)."""

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, rate_limit
from app.models.enums import PaymentStatus
from app.models.user import User
from app.schemas.common import PaginatedResponse, SuccessResponse
from app.schemas.order import (
    OrderCreateRequest,
    OrderDetailResponse,
    OrderPreviewRequest,
    OrderPreviewResponse,
    OrderResponse,
)
from app.services import order_service

router = APIRouter(prefix="/orders", tags=["Orders & Checkout"])


@router.post(
    "/preview",
    response_model=SuccessResponse[OrderPreviewResponse],
)
async def preview_order(
    payload: OrderPreviewRequest,
    _current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrderPreviewResponse]:
    """Menghitung simulasi biaya layanan, biaya PG, dan opsi kanal bayar yang tersedia."""
    preview = await order_service.preview_order(db, payload)
    return SuccessResponse(
        message="Simulasi tagihan berhasil dihitung",
        data=preview,
    )


@router.post(
    "",
    response_model=SuccessResponse[OrderResponse],
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("orders_create", max_requests=10, window_seconds=60))],
)
async def create_order(
    payload: OrderCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrderResponse]:
    """Membuat pesanan baru dan mengunci kuota tiket selama 15 menit (atau langsung lunas jika gratis)."""
    order = await order_service.create_order(
        db,
        buyer=current_user,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    message = (
        "Tiket gratis berhasil diterbitkan"
        if order.payment_status == PaymentStatus.PAID
        else "Pesanan dibuat, silakan selesaikan pembayaran dalam 15 menit"
    )
    return SuccessResponse(message=message, data=order)


@router.get(
    "",
    response_model=PaginatedResponse[OrderResponse],
)
async def list_my_orders(
    payment_status: PaymentStatus | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PaginatedResponse[OrderResponse]:
    """Menampilkan riwayat pesanan milik pembeli aktif."""
    items, meta = await order_service.list_my_orders(
        db,
        buyer=current_user,
        payment_status=payment_status,
        page=page,
        per_page=per_page,
    )
    return PaginatedResponse(
        message="Daftar pesanan berhasil dimuat",
        data=items,
        meta=meta,
    )


@router.get(
    "/{order_code}",
    response_model=SuccessResponse[OrderDetailResponse],
)
async def get_order_detail(
    order_code: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrderDetailResponse]:
    """Menampilkan detail lengkap pesanan beserta item dan e-ticket (jika lunas)."""
    detail = await order_service.get_order_detail(
        db, current_user=current_user, order_code=order_code
    )
    return SuccessResponse(
        message="Detail pesanan berhasil dimuat",
        data=detail,
    )


@router.post(
    "/{order_code}/cancel",
    response_model=SuccessResponse[OrderResponse],
)
async def cancel_pending_order(
    order_code: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[OrderResponse]:
    """Membatalkan pesanan pending (misal untuk ganti metode bayar) & melepas kuota terkunci."""
    cancelled = await order_service.cancel_pending_order(
        db, buyer=current_user, order_code=order_code
    )
    return SuccessResponse(
        message="Pesanan berhasil dibatalkan dan kuota telah dilepaskan",
        data=cancelled,
    )
