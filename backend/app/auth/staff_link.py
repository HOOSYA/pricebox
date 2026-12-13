"""Единый вход: аккаунт сайта ↔ сотрудник.

Связь ищется так:
1) явная привязка StaffUser.customer_id (сделана из админки или кнопкой «Сделать сотрудником» в CRM);
2) автоматически — по Telegram: если клиент вошёл через Telegram (подпись Telegram проверена сервером)
   и этот Telegram ID записан у активного сотрудника, аккаунты связываются. Telegram ID сотруднику
   записывает владелец/администратор, поэтому чужой человек так доступ не получит.
По email автоматически НЕ связываем: email на сайте может быть не подтверждён.
"""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import audit
from app.models import AuthIdentity, Customer, StaffUser

from app.orders.team import RANK as ROLE_RANK


async def staff_for_customer(db: AsyncSession, customer: Customer, *, link: bool = True) -> StaffUser | None:
    u = (await db.execute(select(StaffUser).where(
        StaffUser.tenant_id == customer.tenant_id, StaffUser.customer_id == customer.id))).scalar_one_or_none()
    if u:
        return u if u.is_active else None
    tg = [int(x) for x in (await db.execute(select(AuthIdentity.provider_uid).where(
        AuthIdentity.customer_id == customer.id, AuthIdentity.provider == "telegram"))).scalars() if x.isdigit()]
    if not tg:
        return None
    cands = list((await db.execute(select(StaffUser).where(
        StaffUser.tenant_id == customer.tenant_id, StaffUser.is_active, StaffUser.customer_id.is_(None),
        StaffUser.telegram_id.in_(tg)))).scalars())
    if not cands:
        return None
    u = sorted(cands, key=lambda s: ROLE_RANK.get(s.role, 9))[0]
    if link:
        u.customer_id = customer.id
        if not u.name and customer.name:
            u.name = customer.name
        await audit(db, customer.tenant_id, u.id, "staff.link", "customer", customer.id, {"via": "telegram"})
        await db.flush()
    return u


async def grant_access(db: AsyncSession, customer: Customer, role: str, *, notify: bool = True) -> StaffUser:
    """Сделать аккаунт сайта сотрудником (или сменить роль). Пароль не нужен: вход — тем же аккаунтом сайта."""
    import secrets

    from app.core.security import hash_password

    u = (await db.execute(select(StaffUser).where(
        StaffUser.tenant_id == customer.tenant_id, StaffUser.customer_id == customer.id))).scalar_one_or_none() \
        or await staff_for_customer(db, customer)
    if u:
        u.role, u.is_active = role, True
    else:
        email = (customer.email or "").lower()
        taken = email and (await db.execute(select(StaffUser.id).where(
            StaffUser.tenant_id == customer.tenant_id, StaffUser.email == email))).first()
        if not email or taken:
            email = f"customer{customer.id}@staff.local"  # служебное поле; входят через аккаунт сайта
        u = StaffUser(tenant_id=customer.tenant_id, email=email, password_hash=hash_password(secrets.token_urlsafe(32)),
                      name=customer.name or "", role=role, customer_id=customer.id, is_active=True)
        db.add(u)
    tg = (await db.execute(select(AuthIdentity.provider_uid).where(
        AuthIdentity.customer_id == customer.id, AuthIdentity.provider == "telegram"))).scalars().first()
    if tg and tg.isdigit():
        u.telegram_id = int(tg) if notify else None
    await db.flush()
    return u
