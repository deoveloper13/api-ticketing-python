"""Service pencatatan jejak audit permanen (append-only) ke tabel audit_logs."""

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.operations import AuditLog


def mask_bank_account(account_number: str) -> str:
    """Menyamarkan nomor rekening agar nomor lengkap tidak tercatat di log audit."""
    cleaned = account_number.strip()
    if len(cleaned) <= 4:
        return "****"
    return f"{'*' * (len(cleaned) - 4)}{cleaned[-4:]}"


async def record_audit_log(
    db: AsyncSession,
    *,
    actor_id: UUID | None,
    actor_role: str,
    action: str,
    entity_type: str,
    entity_id: UUID | None = None,
    before_data: dict[str, Any] | None = None,
    after_data: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> AuditLog:
    """
    Menambahkan baris baru ke tabel audit_logs di dalam transaksi aktif pemanggil.
    Tabel audit_logs bersifat append-only (tidak pernah di-update atau di-delete).
    """
    entry = AuditLog(
        actor_id=actor_id,
        actor_role=actor_role,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before_data=before_data,
        after_data=after_data,
        ip_address=ip_address,
    )
    db.add(entry)
    await db.flush()
    return entry
