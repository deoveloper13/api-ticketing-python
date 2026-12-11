"""Router autentikasi & sesi berbasis HttpOnly Cookie (/api/v1/auth/*)."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, rate_limit
from app.core.security import REFRESH_COOKIE_NAME, clear_auth_cookies, set_auth_cookies
from app.models.user import User
from app.schemas.auth import LoginRequest, RegisterRequest, UserProfileResponse
from app.schemas.common import SuccessResponse
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Auth & Session"])


@router.post(
    "/register",
    response_model=SuccessResponse[UserProfileResponse],
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("auth_register", max_requests=10, window_seconds=60))],
)
async def register(
    payload: RegisterRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[UserProfileResponse]:
    """Mendaftarkan akun pengguna baru dan menerbitkan cookie sesi HttpOnly."""
    user, access_token, refresh_token = await auth_service.register_user(db, payload)
    set_auth_cookies(response, access_token, refresh_token)
    return SuccessResponse(
        message="Registrasi berhasil",
        data=UserProfileResponse.model_validate(user),
    )


@router.post(
    "/login",
    response_model=SuccessResponse[UserProfileResponse],
    dependencies=[Depends(rate_limit("auth_login", max_requests=10, window_seconds=60))],
)
async def login(
    payload: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[UserProfileResponse]:
    """Masuk ke akun dan menerbitkan cookie sesi HttpOnly."""
    user, access_token, refresh_token = await auth_service.login_user(db, payload)
    set_auth_cookies(response, access_token, refresh_token)
    return SuccessResponse(
        message="Login berhasil",
        data=UserProfileResponse.model_validate(user),
    )


@router.post(
    "/refresh",
    response_model=SuccessResponse[UserProfileResponse],
)
async def refresh(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> SuccessResponse[UserProfileResponse]:
    """Memperbarui access_token dan merotasi refresh_token dari HttpOnly cookie."""
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    user, access_token, refresh_token = await auth_service.refresh_session(db, raw_refresh)
    set_auth_cookies(response, access_token, refresh_token)
    return SuccessResponse(
        message="Sesi berhasil diperbarui",
        data=UserProfileResponse.model_validate(user),
    )


@router.post(
    "/logout",
    response_model=SuccessResponse[dict[str, bool]],
)
async def logout(
    request: Request,
    response: Response,
    _current_user: User = Depends(get_current_user),
) -> SuccessResponse[dict[str, bool]]:
    """Mencabut refresh_token di Redis dan menghapus cookie sesi."""
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    await auth_service.logout_session(raw_refresh)
    clear_auth_cookies(response)
    return SuccessResponse(message="Logout berhasil", data={"logged_out": True})


@router.get(
    "/me",
    response_model=SuccessResponse[UserProfileResponse],
)
async def me(
    current_user: User = Depends(get_current_user),
) -> SuccessResponse[UserProfileResponse]:
    """Mengembalikan profil pengguna yang sedang aktif."""
    return SuccessResponse(
        message="Profil pengguna aktif",
        data=UserProfileResponse.model_validate(current_user),
    )
