"""Токен сотрудника для сквозных тестов: вход по паролю в админку отключён (единый вход через аккаунт сайта),
поэтому тест создаёт сессию напрямую — так же, как её выдаёт кнопка «Управление»."""
from sqlalchemy import select

from app.core.db import SessionLocal
from app.core.security import expires_in, new_token, token_hash
from app.models import Session, StaffUser, Tenant


async def staff_token(slug: str, email: str) -> str:
    async with SessionLocal() as db:
        tenant_id = (await db.execute(select(Tenant.id).where(Tenant.slug == slug))).scalar_one()
        u = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant_id, StaffUser.email == email))).scalar_one()
        tok = new_token()
        db.add(Session(token_hash=token_hash(tok), tenant_id=tenant_id, subject_type="staff", subject_id=u.id, expires_at=expires_in(hours=2)))
        await db.commit()
        return tok
