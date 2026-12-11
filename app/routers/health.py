"""Router informasi dasar API (GET /) dan pemeriksaan kesehatan sistem (GET /api/v1/health)."""

from fastapi import APIRouter

from app.core.config import settings
from app.core.database import check_database_health
from app.core.redis import check_redis_health
from app.schemas.common import ApiInfoData, HealthData, SuccessResponse

root_router = APIRouter(tags=["System"])
router = APIRouter(tags=["System"])


@root_router.get("/", response_model=SuccessResponse[ApiInfoData])
async def api_root() -> SuccessResponse[ApiInfoData]:
    """Mengembalikan informasi nama dan versi API pada path root."""
    data = ApiInfoData(
        name=settings.app_name,
        version=settings.app_version,
    )
    return SuccessResponse(message=f"{settings.app_name} is running", data=data)


@router.get("/health", response_model=SuccessResponse[HealthData])
async def health_check() -> SuccessResponse[HealthData]:
    """Memeriksa status layanan API, PostgreSQL, Redis, dan provider PG aktif."""
    db_ok = await check_database_health()
    redis_ok = await check_redis_health()

    data = HealthData(
        api="ok",
        database="ok" if db_ok else "degraded",
        redis="ok" if redis_ok else "degraded",
        pg_provider=settings.pg_provider,
    )
    return SuccessResponse(message="Service healthy", data=data)
