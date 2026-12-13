"""Мастер первой настройки: компания, направление, владелец — в браузере сразу после установки.

Установщик создаёт компанию и одноразовый ключ (python -m app.cli setup-key) и печатает ссылку
https://<домен>/setup?key=…  Мастер работает, только пока у компании нет ни одного владельца:
после него ключ стирается, а страница /setup отвечает «уже настроено».
"""
import hashlib
import hmac
import secrets
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app import modules
from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, rate_limit
from app.core.security import hash_password, utcnow
from app.models import AuthIdentity, Customer, StaffUser, Tenant

router = APIRouter(prefix="/api/setup", tags=["setup"])
KEY_TTL = timedelta(days=7)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_key(tenant: Tenant) -> str:
    """Одноразовый ключ мастера; в базе — только его хеш."""
    key = secrets.token_urlsafe(18)
    s = dict(tenant.settings or {})
    s["setup"] = {"key": _hash(key), "until": (utcnow() + KEY_TTL).isoformat()}
    tenant.settings = s
    flag_modified(tenant, "settings")
    return key


async def _has_owner(db, tenant: Tenant) -> bool:
    return (await db.execute(select(StaffUser.id).where(
        StaffUser.tenant_id == tenant.id, StaffUser.role.in_(("owner", "developer")), StaffUser.is_active))).first() is not None


def _pending(tenant: Tenant) -> dict | None:
    from datetime import datetime

    st = (tenant.settings or {}).get("setup") or {}
    if not st.get("key") or datetime.fromisoformat(st["until"]) < utcnow():
        return None
    return st


@router.get("")
async def state(db: DB, tenant: CurrentTenant):
    """Нужна ли первая настройка (страница /setup показывает мастер или «уже настроено»)."""
    return {"needed": bool(_pending(tenant)) and not await _has_owner(db, tenant), "name": tenant.name,
            "presets": modules.presets()}


class SetupIn(BaseModel):
    key: str = Field(min_length=8, max_length=100)
    company: str = Field(min_length=1, max_length=200)
    tagline: str = Field("", max_length=120)
    phone: str = Field("", max_length=40)
    preset: str = Field("", max_length=40)  # модуль отрасли из presets (пусто — обычный опт)
    flowers: bool = False  # старое поле мастера: то же, что preset="flowers"
    name: str = Field(min_length=1, max_length=200)
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)


@router.post("", dependencies=[rate_limit("setup", 10, 600)])
async def finish(body: SetupIn, request: Request, db: DB, tenant: CurrentTenant):
    from app.auth.router import _finish
    from app.auth.staff_link import grant_access

    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant.id).with_for_update())).scalar_one()
    st = _pending(tenant)
    if not st or await _has_owner(db, tenant):
        raise HTTPException(409, "Сайт уже настроен — войдите в управление")
    if not hmac.compare_digest(st["key"], _hash(body.key.strip())):
        raise HTTPException(403, "Ключ не подходит — возьмите ссылку из вывода установщика")

    email = body.email.lower()
    tenant.name = body.company.strip()
    s = dict(tenant.settings or {})
    s.pop("setup", None)
    s["brand"] = {**(s.get("brand") or {}), "tagline": body.tagline.strip(), "phone": body.phone.strip(), "email": email}
    host = (request.headers.get("host") or "").split(":")[0].lower()
    if host and not tenant.domain and not host.replace(".", "").isdigit() and host != "localhost":
        tenant.domain = host
    tenant.settings = s
    flag_modified(tenant, "settings")
    preset = body.preset or ("flowers" if body.flowers else "")
    if preset and preset not in {p["module"] for p in modules.presets()}:
        raise HTTPException(422, "Неизвестная отрасль")
    if preset:
        await modules.turn_on(db, tenant, preset)  # модуль сам подготовит данные (категории и т. п.)

    # Владелец — обычный аккаунт сайта (почта + пароль) с ролью «Владелец»
    ident = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.tenant_id == tenant.id, AuthIdentity.provider == "email", AuthIdentity.provider_uid == email))).scalar_one_or_none()
    if ident:
        customer = await db.get(Customer, ident.customer_id)
        ident.secret_hash, ident.verified_at = hash_password(body.password), ident.verified_at or utcnow()
    else:
        customer = Customer(tenant_id=tenant.id, name=body.name.strip(), email=email, access="approved", contacts=[])
        db.add(customer)
        await db.flush()
        db.add(AuthIdentity(tenant_id=tenant.id, customer_id=customer.id, provider="email", provider_uid=email,
                            secret_hash=hash_password(body.password), verified_at=utcnow(), data={}))
    customer.name = customer.name or body.name.strip()
    customer.access = "approved"
    u = await grant_access(db, customer, "owner", notify=False)
    u.name = body.name.strip()
    await audit(db, tenant.id, u.id, "setup.done", "tenant", tenant.id, {"preset": preset})
    return await _finish(db, request, tenant, customer)
