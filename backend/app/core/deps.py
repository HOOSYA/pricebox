import logging
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.db import get_db
from app.core.security import token_hash, utcnow
from app.models import Customer, Session, StaffUser, Tenant

DB = Annotated[AsyncSession, Depends(get_db)]

_redis: Redis | None = None


def get_redis() -> Redis:
    global _redis
    if _redis is None:
        # Redis лёг — быстрый отказ, а не зависший запрос
        _redis = Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=3)
    return _redis


async def get_tenant(request: Request, db: DB, x_tenant: Annotated[str | None, Header()] = None) -> Tenant:
    """Арендатор: заголовок X-Tenant → домен запроса → арендатор по умолчанию."""
    host = (request.headers.get("host") or "").split(":")[0].lower()
    q = select(Tenant)
    if x_tenant:
        q = q.where(Tenant.slug == x_tenant)
    else:
        tenant = (await db.execute(select(Tenant).where(Tenant.domain == host))).scalar_one_or_none()
        if tenant:
            return tenant
        q = q.where(Tenant.slug == settings.default_tenant)
    tenant = (await db.execute(q)).scalar_one_or_none()
    if not tenant:
        raise HTTPException(404, "Организация не найдена")
    return tenant


CurrentTenant = Annotated[Tenant, Depends(get_tenant)]


def _bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


async def _session(request: Request, db: AsyncSession, tenant: Tenant, subject_type: str) -> Session | None:
    token = _bearer(request)
    if not token:
        return None
    s = (await db.execute(select(Session).where(Session.token_hash == token_hash(token)))).scalar_one_or_none()
    if not s or s.subject_type != subject_type or s.tenant_id != tenant.id or s.expires_at < utcnow():
        return None
    return s


async def optional_customer(request: Request, db: DB, tenant: CurrentTenant) -> Customer | None:
    s = await _session(request, db, tenant, "customer")
    return await db.get(Customer, s.subject_id) if s else None


async def require_customer(customer: Annotated[Customer | None, Depends(optional_customer)]) -> Customer:
    if not customer:
        raise HTTPException(401, "Требуется вход")
    return customer


async def require_staff(request: Request, db: DB, tenant: CurrentTenant) -> StaffUser:
    s = await _session(request, db, tenant, "staff")
    user = await db.get(StaffUser, s.subject_id) if s else None
    if not user or not user.is_active:
        raise HTTPException(401, "Требуется вход в админку")
    from app.orders.team import attach

    user = attach(tenant, user)  # права роли с учётом настроек разработчика
    perms = set(getattr(user, "_perms", set())) - {"dev"}
    if perms == {"warehouse"} and not request.url.path.startswith(KEEPER_PATHS):
        # Только склад: без цен, сумм и контактов — сервер не отдаёт остальные разделы управления
        raise HTTPException(403, "Недостаточно прав")
    return user


# Кладовщику (только право «Склад») доступны: склад, свой профиль и уведомления, поток событий
KEEPER_PATHS = ("/api/admin/warehouse", "/api/admin/auth/", "/api/admin/events", "/api/admin/team/me/", "/api/admin/me/")


def require_perm(perm: str):
    """Право из настройки прав ролей (app.orders.team.PERMS). Разработчик проходит всегда."""
    async def dep(user: Annotated[StaffUser, Depends(require_staff)]) -> StaffUser:
        from app.orders.team import has

        if not has(user, perm):
            raise HTTPException(403, "Недостаточно прав")
        return user

    return dep


def require_role(*roles: str):
    async def dep(user: Annotated[StaffUser, Depends(require_staff)]) -> StaffUser:
        if user.role not in roles and user.role != "developer":  # разработчик — полный доступ ко всему
            raise HTTPException(403, "Недостаточно прав")
        return user

    return dep


OptCustomer = Annotated[Customer | None, Depends(optional_customer)]
CurrentCustomer = Annotated[Customer, Depends(require_customer)]
CurrentStaff = Annotated[StaffUser, Depends(require_staff)]
AdminStaff = Annotated[StaffUser, Depends(require_role("owner", "admin"))]  # владелец и старший менеджер
# Права — настраиваемые (Настройки → Права, у разработчика)
SalesStaff = Annotated[StaffUser, Depends(require_perm("orders"))]  # заказы и клиенты
CatalogAdmin = Annotated[StaffUser, Depends(require_perm("catalog"))]  # прайс, каталог
StaffAdmin = Annotated[StaffUser, Depends(require_perm("staff"))]  # сотрудники и приглашения
DeleteStaff = Annotated[StaffUser, Depends(require_perm("delete"))]  # удаление заказов и клиентов
NotifyAdmin = Annotated[StaffUser, Depends(require_perm("notify_settings"))]  # получатели уведомлений
ApproveStaff = Annotated[StaffUser, Depends(require_perm("approve"))]  # одобрение регистраций
AssignStaff = Annotated[StaffUser, Depends(require_perm("all_clients"))]  # назначение менеджеров списком
OwnerStaff = Annotated[StaffUser, Depends(require_role("owner"))]
# Подключения (Telegram-боты, почта, webhook, DNS) — только разработчик
DevStaff = Annotated[StaffUser, Depends(require_role("developer"))]


def _hit_key(key: str) -> str:
    import hashlib

    return "rl:k:" + hashlib.sha256(key.encode()).hexdigest()[:32]


async def hit(key: str, limit: int, window_s: int, message: str = "Слишком много попыток, попробуйте позже") -> None:
    """Счётчик по произвольному ключу (например, по email): защищает от перебора с многих IP и от
    засыпания одного адреса письмами. В Redis — только хеш ключа. Redis недоступен — не считаем (как rate_limit)."""
    r = get_redis()
    k = _hit_key(key)
    try:
        n = await r.incr(k)
        if n == 1:
            await r.expire(k, window_s)
    except (RedisError, OSError):
        return
    if n > limit:
        raise HTTPException(429, message)


async def hits(key: str) -> int:
    try:
        return int(await get_redis().get(_hit_key(key)) or 0)
    except (RedisError, OSError):
        return 0


async def clear_hits(key: str) -> None:
    try:
        await get_redis().delete(_hit_key(key))
    except (RedisError, OSError):
        pass


def rate_limit(key: str, limit: int, window_s: int):
    """Ограничение частоты запросов по IP (фиксированное окно в Redis)."""

    async def dep(request: Request):
        ip = request.headers.get("x-real-ip") or (request.client.host if request.client else "?")
        r = get_redis()
        k = f"rl:{key}:{ip}"
        try:
            n = await r.incr(k)
            if n == 1:
                await r.expire(k, window_s)
        except (RedisError, OSError) as e:
            # без Redis лимит не считаем — лучше пропустить запрос, чем отказать клиенту (заказ, вход)
            logging.getLogger("app").warning("rate limit %s: Redis недоступен (%s)", key, type(e).__name__)
            return
        if n > limit:
            raise HTTPException(429, "Слишком много запросов, попробуйте позже")

    return Depends(dep)
