"""Repository untuk membaca dan memperbarui konfigurasi di tabel platform_settings."""

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.operations import PlatformSetting

DEFAULT_FEE_CONFIG: dict[str, int] = {
    "rate_bps": 500,
    "min_per_ticket": 3000,
}

DEFAULT_PG_FEE_CONFIG: dict[str, int] = {
    "qris_rate_bps": 70,
    "va_flat_fee": 4000,
    "va_min_cart_amount": 25000,
    "ewallet_rate_bps": 150,
}


async def get_setting_value(
    db: AsyncSession, key: str, default: dict[str, Any]
) -> dict[str, Any]:
    """Mengambil nilai JSON pengaturan berdasarkan key, atau fallback ke default."""
    query = select(PlatformSetting).where(PlatformSetting.key == key)
    row = (await db.execute(query)).scalar_one_or_none()
    if row is None or not isinstance(row.value, dict):
        return dict(default)
    return dict(row.value)


async def list_all_settings(db: AsyncSession) -> list[PlatformSetting]:
    """Mengambil seluruh baris konfigurasi platform."""
    query = select(PlatformSetting).order_by(PlatformSetting.key.asc())
    return list((await db.execute(query)).scalars().all())


async def upsert_setting(
    db: AsyncSession,
    *,
    key: str,
    value: dict[str, Any],
    updated_by: UUID,
) -> PlatformSetting:
    """Memperbarui atau menyisipkan baris pengaturan platform pada transaksi aktif."""
    query = select(PlatformSetting).where(PlatformSetting.key == key).with_for_update()
    row = (await db.execute(query)).scalar_one_or_none()
    if row is None:
        row = PlatformSetting(key=key, value=value, updated_by=updated_by)
        db.add(row)
    else:
        row.value = value
        row.updated_by = updated_by
    await db.flush()
    return row
