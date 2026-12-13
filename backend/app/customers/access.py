"""Доступ клиентов к ценам и заказу: подтверждение email и одобрение регистрации администрацией.

Настройки (Настройки → Доступ, у разработчика) — tenant.settings["access"]:
  email_verify — регистрация по email требует подтверждения почты: до перехода по ссылке войти нельзя;
  approval     — новые аккаунты ждут одобрения: до него (и гостям) каталог без цен, заказ закрыт.
Статус клиента — customers.access: approved | pending | rejected.
"""
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Customer, StaffUser, Tenant

DEFAULTS = {"email_verify": False, "approval": False}
LABEL = {"approved": "Одобрен", "pending": "Ждёт одобрения", "rejected": "Отклонён"}


def settings_of(tenant: Tenant | None) -> dict:
    return {**DEFAULTS, **(((tenant.settings or {}) if tenant else {}).get("access") or {})}


def new_status(tenant: Tenant) -> str:
    """Статус только что созданного аккаунта."""
    return "pending" if settings_of(tenant)["approval"] else "approved"


async def is_open(db: AsyncSession, tenant: Tenant, customer: Customer | None) -> bool:
    """Видны ли цены и доступен ли заказ."""
    if not settings_of(tenant)["approval"]:
        return True
    if not customer:
        return False
    if customer.access == "approved":
        return True
    # сотрудник магазина, зашедший как покупатель, видит цены всегда
    s = (await db.execute(select(StaffUser.id).where(StaffUser.customer_id == customer.id,
                                                     StaffUser.is_active))).first()
    return s is not None


async def require_open(db: AsyncSession, tenant: Tenant, customer: Customer | None) -> None:
    if await is_open(db, tenant, customer):
        return
    if not customer:
        raise HTTPException(403, {"code": "login_required", "message": "Войдите, чтобы видеть цены и оформить заказ"})
    msg = ("Регистрация отклонена — свяжитесь с менеджером" if customer.access == "rejected"
           else "Аккаунт на проверке — цены и заказ откроются после одобрения менеджером")
    raise HTTPException(403, {"code": "not_approved", "access": customer.access, "message": msg})
