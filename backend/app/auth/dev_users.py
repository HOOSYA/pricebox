"""Раздел «Пользователи» — только для роли «Разработчик».

Полный список всех аккаунтов магазина: клиенты (со способами входа) и сотрудники, в том числе сотрудники
без аккаунта сайта. Правка, удаление, отвязка способа входа, выход со всех устройств, новый пароль для email.
Любое изменение пишется в журнал аудита.
"""
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, or_, select

from app.auth.staff import staff_full
from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, DevStaff
from app.core.security import hash_password, utcnow
from app.customers.phone import normalize_phone
from app.models import AuthIdentity, Customer, Order, Session, StaffUser
from app.orders import team

router = APIRouter(prefix="/api/admin/dev/users", tags=["dev-users"])
PROVIDER = {"telegram": "Telegram", "vk": "VK", "max": "MAX", "email": "Email"}


def _ident(i: AuthIdentity) -> dict:
    d = i.data or {}
    return {"id": i.id, "provider": i.provider, "provider_label": PROVIDER.get(i.provider, i.provider),
            "uid": i.provider_uid, "username": d.get("username"), "name": d.get("name"),
            "verified": bool(i.verified_at), "has_password": bool(i.secret_hash), "created_at": i.created_at}


def _staff_brief(s: StaffUser | None) -> dict | None:
    if not s:
        return None
    return {"id": s.id, "role": s.role, "role_label": team.ROLES.get(s.role, s.role), "is_active": s.is_active,
            "email": s.email, "name": s.name, "telegram_id": str(s.telegram_id) if s.telegram_id else None,
            "last_login_at": s.last_login_at}


async def _sessions(db, tenant_id: int, kind: str, sid: int) -> int:
    return (await db.execute(select(func.count()).select_from(Session).where(
        Session.tenant_id == tenant_id, Session.subject_type == kind, Session.subject_id == sid,
        Session.expires_at > utcnow()))).scalar()


@router.get("")
async def list_users(db: DB, tenant: CurrentTenant, me: DevStaff, q: str = "", kind: str = "all",
                     limit: int = 50, offset: int = 0):
    """kind: all | clients (без роли) | staff (с ролью, включая отключённых)."""
    limit = max(1, min(limit, 200))
    staff_all = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars())
    by_customer = {s.customer_id: s for s in staff_all if s.customer_id}
    managers = {s.id: s.name or s.email for s in staff_all}
    ql = q.strip().lower()

    conds = [Customer.tenant_id == tenant.id]
    if ql:
        like = f"%{ql}%"
        ident_match = select(AuthIdentity.customer_id).where(
            AuthIdentity.tenant_id == tenant.id,
            or_(func.lower(AuthIdentity.provider_uid).like(like), func.lower(AuthIdentity.data["username"].astext).like(like)))
        conds.append(or_(func.lower(Customer.name).like(like), func.lower(Customer.email).like(like),
                         Customer.phone.like(f"%{ql.lstrip('+')}%"), func.lower(Customer.company).like(like),
                         Customer.id.in_(ident_match),
                         *([Customer.id == int(ql)] if ql.isdigit() and len(ql) < 10 else [])))
    if kind == "staff":
        conds.append(Customer.id.in_([c for c in by_customer] or [0]))
    elif kind == "clients":
        conds.append(Customer.id.not_in([c for c in by_customer] or [0]))

    # Сотрудники без аккаунта сайта — отдельными строками в начале (их немного)
    orphans = []
    if kind in ("all", "staff") and offset == 0:
        for s in staff_all:
            if s.customer_id:
                continue
            hay = " ".join(str(x or "") for x in (s.name, s.email, s.telegram_id)).lower()
            if not ql or ql in hay:
                orphans.append({"key": f"s:{s.id}", "customer_id": None, "staff": _staff_brief(s), "name": s.name or s.email,
                                "email": s.email, "phone": None, "company": None, "logins": [], "orders": 0, "manager": None,
                                "created_at": s.created_at, "last_seen_at": s.last_login_at})

    total = (await db.execute(select(func.count()).select_from(Customer).where(*conds))).scalar()
    rows = list((await db.execute(select(Customer).where(*conds).order_by(Customer.id.desc())
                                  .limit(limit).offset(offset))).scalars())
    ids = [c.id for c in rows] or [0]
    idents: dict[int, list] = {}
    for i in (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id.in_(ids)))).scalars():
        idents.setdefault(i.customer_id, []).append({"provider": i.provider, "label": PROVIDER.get(i.provider, i.provider),
                                                     "uid": i.provider_uid, "username": (i.data or {}).get("username")})
    orders = dict((await db.execute(select(Order.customer_id, func.count()).where(Order.customer_id.in_(ids))
                                    .group_by(Order.customer_id))).all())
    items = orphans + [{
        "key": f"c:{c.id}", "customer_id": c.id, "staff": _staff_brief(by_customer.get(c.id)), "name": c.name,
        "email": c.email, "phone": c.phone, "company": c.company, "logins": idents.get(c.id, []),
        "orders": orders.get(c.id, 0), "manager": managers.get(c.manager_id), "created_at": c.created_at,
        "last_seen_at": c.last_seen_at} for c in rows]
    counts = {
        "all": (await db.execute(select(func.count()).select_from(Customer).where(Customer.tenant_id == tenant.id))).scalar()
        + sum(1 for s in staff_all if not s.customer_id),
        "staff": len(staff_all),
    }
    counts["clients"] = counts["all"] - len(staff_all)
    return {"items": items, "total": total + len(orphans), "counts": counts, "me": me.id,
            "roles": team.ROLES, "managers": [{"id": s.id, "name": s.name or s.email} for s in staff_all
                                              if s.is_active and s.role in team.SALES]}


async def _get_customer(db, tenant, cid: int) -> Customer:
    c = await db.get(Customer, cid)
    if not c or c.tenant_id != tenant.id:
        raise HTTPException(404, "Пользователь не найден")
    return c


async def _get_staff(db, tenant, sid: int) -> StaffUser:
    s = await db.get(StaffUser, sid)
    if not s or s.tenant_id != tenant.id:
        raise HTTPException(404, "Сотрудник не найден")
    return s


@router.get("/c/{cid}")
async def customer_detail(cid: int, db: DB, tenant: CurrentTenant, me: DevStaff):
    c = await _get_customer(db, tenant, cid)
    idents = list((await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == c.id)
                                    .order_by(AuthIdentity.id))).scalars())
    s = (await db.execute(select(StaffUser).where(StaffUser.customer_id == c.id))).scalar_one_or_none()
    n_orders = (await db.execute(select(func.count()).select_from(Order).where(Order.customer_id == c.id))).scalar()
    return {"customer_id": c.id, "name": c.name, "email": c.email, "phone": c.phone, "company": c.company,
            "notes": c.notes, "manager_id": c.manager_id, "created_at": c.created_at, "last_seen_at": c.last_seen_at,
            "identities": [_ident(i) for i in idents], "orders": n_orders,
            "sessions": await _sessions(db, tenant.id, "customer", c.id),
            "staff": _staff_brief(s) | {"sessions": await _sessions(db, tenant.id, "staff", s.id)} if s else None}


@router.get("/s/{sid}")
async def staff_detail(sid: int, db: DB, tenant: CurrentTenant, me: DevStaff):
    s = await _get_staff(db, tenant, sid)
    return {"staff": _staff_brief(s) | {"sessions": await _sessions(db, tenant.id, "staff", s.id)}}


class CustomerPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=32)
    company: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=5000)
    manager_id: int | None = None
    clear_manager: bool = False
    clear_email: bool = False


@router.patch("/c/{cid}")
async def patch_customer(cid: int, body: CustomerPatch, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    c = await _get_customer(db, tenant, cid)
    changed = body.model_dump(exclude_none=True)
    if body.name is not None:
        c.name = body.name.strip()
    if body.clear_email:
        c.email = None
    elif body.email is not None:
        c.email = body.email.lower()
    if body.phone is not None:
        c.phone = normalize_phone(body.phone)  # пусто → None, кривой номер → 422
    if body.company is not None:
        c.company = body.company.strip() or None
    if body.notes is not None:
        c.notes = body.notes.strip() or None
    if body.clear_manager:
        c.manager_id = None
    elif body.manager_id is not None:
        m = await _get_staff(db, tenant, body.manager_id)
        if not m.is_active or m.role not in team.SALES:
            raise HTTPException(422, "Этот сотрудник не может вести клиентов")
        c.manager_id = m.id
    await audit(db, tenant.id, me.id, "dev.user_edit", "customer", c.id, changed, request)
    await db.commit()
    return await customer_detail(cid, db, tenant, me)


@router.delete("/c/{cid}")
async def delete_customer(cid: int, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff,
                          with_orders: bool = False, with_staff: bool = False):
    """Удалить аккаунт: способы входа, сессии, заметки; заказы — только с with_orders.
    Если аккаунт — сотрудник: with_staff удаляет и сотрудника, иначе сотрудник остаётся без аккаунта сайта."""
    from app.orders.admin import delete_customer as crm_delete

    c = await _get_customer(db, tenant, cid)
    s = (await db.execute(select(StaffUser).where(StaffUser.customer_id == c.id))).scalar_one_or_none()
    if s and s.id == me.id:
        raise HTTPException(422, "Это ваш собственный аккаунт — удалить его отсюда нельзя")
    if s and with_staff:
        await _drop_staff(db, tenant, me, s, request)
    return await crm_delete(cid, request, db, tenant, me, with_orders=with_orders)


async def _drop_staff(db, tenant, me: StaffUser, s: StaffUser, request: Request) -> None:
    if s.id == me.id:
        raise HTTPException(422, "Нельзя удалить самого себя")
    if not team.can_touch(me.role, s.role):
        raise HTTPException(403, "Недостаточно прав")
    if s.role == "owner" and s.is_active:
        owners = (await db.execute(select(func.count()).select_from(StaffUser).where(
            StaffUser.tenant_id == tenant.id, StaffUser.role == "owner", StaffUser.is_active))).scalar()
        if owners <= 1:
            raise HTTPException(422, "Должен остаться хотя бы один активный владелец")
    await db.execute(delete(Session).where(Session.tenant_id == tenant.id, Session.subject_type == "staff",
                                           Session.subject_id == s.id))
    await audit(db, tenant.id, me.id, "dev.staff_delete", "staff", s.id,
                {"email": s.email, "name": s.name, "role": s.role}, request)
    await db.delete(s)
    await db.flush()


@router.delete("/s/{sid}")
async def delete_staff(sid: int, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    """Удалить сотрудника полностью (аккаунт сайта, если есть, остаётся клиентом). История заказов сохраняется."""
    s = await _get_staff(db, tenant, sid)
    await _drop_staff(db, tenant, me, s, request)
    await db.commit()
    return {"ok": True}


class StaffPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    role: str | None = Field(default=None, pattern="^(developer|owner|admin|manager|purchasing|storekeeper)$")
    is_active: bool | None = None
    telegram_id: str | None = Field(default=None, max_length=20)


@router.patch("/s/{sid}")
async def patch_staff(sid: int, body: StaffPatch, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    from app.auth.staff import _email_taken, _tg_id

    s = await _get_staff(db, tenant, sid)
    if s.id == me.id and (body.role not in (None, s.role) or body.is_active is False):
        raise HTTPException(422, "Нельзя сменить роль или отключить самого себя")
    if not team.can_touch(me.role, s.role) or not team.can_touch(me.role, body.role):
        raise HTTPException(403, "Недостаточно прав")
    if body.name is not None:
        s.name = body.name.strip()
    if body.email is not None and body.email.lower() != s.email:
        if await _email_taken(db, tenant.id, body.email.lower(), s.id):
            raise HTTPException(409, "Этот email уже у другого сотрудника")
        s.email = body.email.lower()
    if body.role is not None:
        s.role = body.role
    if body.telegram_id is not None:
        tg = _tg_id(body.telegram_id)
        if tg and (await db.execute(select(StaffUser.id).where(
                StaffUser.tenant_id == tenant.id, StaffUser.telegram_id == tg, StaffUser.id != s.id))).first():
            raise HTTPException(409, "Этот Telegram уже привязан к другому сотруднику")
        s.telegram_id = tg
    if body.is_active is not None and body.is_active != s.is_active:
        s.is_active = body.is_active
        if not body.is_active:
            await db.execute(delete(Session).where(Session.tenant_id == tenant.id, Session.subject_type == "staff",
                                                   Session.subject_id == s.id))
    await audit(db, tenant.id, me.id, "dev.staff_edit", "staff", s.id, body.model_dump(exclude_none=True), request)
    await db.commit()
    return {"staff": staff_full(s)}


@router.delete("/c/{cid}/identities/{iid}")
async def unlink_identity(cid: int, iid: int, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    """Отвязать способ входа (например, чужой Telegram). Человек сможет войти им заново — появится новый аккаунт."""
    c = await _get_customer(db, tenant, cid)
    i = await db.get(AuthIdentity, iid)
    if not i or i.customer_id != c.id:
        raise HTTPException(404, "Способ входа не найден")
    await audit(db, tenant.id, me.id, "dev.identity_unlink", "customer", c.id,
                {"provider": i.provider, "uid": i.provider_uid}, request)
    await db.delete(i)
    await db.commit()
    return await customer_detail(cid, db, tenant, me)


class PasswordIn(BaseModel):
    password: str = Field(min_length=10, max_length=128)


@router.post("/c/{cid}/password")
async def set_password(cid: int, body: PasswordIn, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    """Новый пароль для входа по email (если у аккаунта есть email-вход). Все сессии аккаунта закрываются."""
    c = await _get_customer(db, tenant, cid)
    i = (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == c.id,
                                                     AuthIdentity.provider == "email"))).scalars().first()
    if not i:
        raise HTTPException(422, "У этого аккаунта нет входа по email")
    i.secret_hash = hash_password(body.password)
    i.verified_at = i.verified_at or datetime.now().astimezone()
    await db.execute(delete(Session).where(Session.tenant_id == tenant.id, Session.subject_type == "customer",
                                           Session.subject_id == c.id))
    await audit(db, tenant.id, me.id, "dev.password_set", "customer", c.id, {"email": i.provider_uid}, request)
    await db.commit()
    return {"ok": True}


@router.post("/{kind}/{uid}/logout")
async def logout_everywhere(kind: str, uid: int, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    """Закрыть все сессии: kind c — аккаунт сайта (и связанный сотрудник), s — сотрудник."""
    if kind == "c":
        c = await _get_customer(db, tenant, uid)
        subjects = [("customer", c.id)]
        s = (await db.execute(select(StaffUser).where(StaffUser.customer_id == c.id))).scalar_one_or_none()
        if s:
            subjects.append(("staff", s.id))
    elif kind == "s":
        s = await _get_staff(db, tenant, uid)
        subjects = [("staff", s.id)]
    else:
        raise HTTPException(404)
    if ("staff", me.id) in subjects:
        raise HTTPException(422, "Это вы — выйти можно кнопкой «Выйти из управления»")
    n = 0
    for t, i in subjects:
        n += (await db.execute(delete(Session).where(Session.tenant_id == tenant.id, Session.subject_type == t,
                                                     Session.subject_id == i))).rowcount or 0
    await audit(db, tenant.id, me.id, "dev.logout_all", kind, uid, {"sessions": n}, request)
    await db.commit()
    return {"ok": True, "sessions": n}
