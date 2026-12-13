from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


async def audit(
    db: AsyncSession,
    tenant_id: int,
    staff_user_id: int | None,
    action: str,
    entity: str | None = None,
    entity_id=None,
    data: dict | None = None,
    request: Request | None = None,
) -> None:
    """Журнал действий сотрудников. Записывается в той же транзакции, что и само действие."""
    ip = None
    if request is not None:
        ip = request.headers.get("x-real-ip") or (request.client.host if request.client else None)
    db.add(AuditLog(tenant_id=tenant_id, staff_user_id=staff_user_id, action=action, entity=entity,
                    entity_id=str(entity_id) if entity_id is not None else None, data=data or {}, ip=ip))
