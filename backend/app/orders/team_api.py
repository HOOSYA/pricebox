"""Админка: команда менеджеров — закрепление клиентов, приём заказов, уведомления сотрудника."""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from app.core.audit import audit
from app.core.deps import DB, AssignStaff, CurrentStaff, CurrentTenant, SalesStaff
from app.models import Customer, Order, StaffUser
from app.orders import service, team

router = APIRouter(prefix="/api/admin", tags=["admin-team"])


@router.get("/team")
async def team_list(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Сотрудники для выпадающих списков (назначить менеджера, фильтры)."""
    rows = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id, StaffUser.is_active)
                             .order_by(StaffUser.role, StaffUser.name))).scalars()
    return {"me": {"id": staff.id, "role": staff.role, "senior": team.is_senior(staff)},
            "roles": team.ROLES,
            "staff": [{"id": s.id, "name": s.name or s.email, "role": s.role, "role_label": team.ROLES.get(s.role, s.role)}
                      for s in rows],
            "notify_events": team.NOTIFY_EVENTS}


class AssignIn(BaseModel):
    manager_id: int | None = None
    move_open_orders: bool = True


@router.put("/customers/{cid}/manager")
async def assign_manager(cid: int, body: AssignIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Закрепить клиента за менеджером. Старший — за любым; менеджер может только взять «ничейного» клиента себе."""
    c = await db.get(Customer, cid)
    if not c or c.tenant_id != tenant.id or not team.can_see_customer(staff, c):
        raise HTTPException(404, "Клиент не найден")
    if not team.is_senior(staff) and not (c.manager_id is None and body.manager_id == staff.id):
        raise HTTPException(403, "Назначать менеджера может старший менеджер")
    if body.manager_id is not None:
        m = await db.get(StaffUser, body.manager_id)
        if not m or m.tenant_id != tenant.id or not m.is_active or m.role not in team.SALES:
            raise HTTPException(422, "Выберите активного менеджера")
    old = c.manager_id
    c.manager_id = body.manager_id
    if body.move_open_orders:
        await db.execute(update(Order).where(Order.customer_id == c.id, Order.status.in_(list(service.ACTIVE)))
                         .values(manager_id=body.manager_id))
    from app.customers import orgs

    await orgs.sync_manager(db, c, body.manager_id, body.move_open_orders)  # владелец ИП — менеджер всей организации
    await service.adopt_orphan_orders(db, [c.id])  # заказы, оформленные без менеджера, — теперь его
    await audit(db, tenant.id, staff.id, "customer.manager", "customer", c.id, {"from": old, "to": body.manager_id}, request)
    await db.commit()
    return {"ok": True, "manager_id": c.manager_id}


class BulkAssignIn(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    manager_id: int | None = None


@router.post("/customers/assign")
async def assign_many(body: BulkAssignIn, request: Request, db: DB, tenant: CurrentTenant, staff: AssignStaff):
    if body.manager_id is not None:
        m = await db.get(StaffUser, body.manager_id)
        if not m or m.tenant_id != tenant.id or not m.is_active or m.role not in team.SALES:
            raise HTTPException(422, "Выберите активного менеджера")
    ids = list((await db.execute(select(Customer.id).where(Customer.tenant_id == tenant.id, Customer.id.in_(body.ids)))).scalars())
    await db.execute(update(Customer).where(Customer.id.in_(ids)).values(manager_id=body.manager_id))
    await db.execute(update(Order).where(Order.customer_id.in_(ids), Order.status.in_(list(service.ACTIVE)))
                     .values(manager_id=body.manager_id))
    from app.customers import orgs

    for c in (await db.execute(select(Customer).where(Customer.id.in_(ids)))).scalars():
        await orgs.sync_manager(db, c, body.manager_id)
    await service.adopt_orphan_orders(db, ids)
    await audit(db, tenant.id, staff.id, "customer.manager_bulk", "customer", None, {"ids": ids, "to": body.manager_id}, request)
    await db.commit()
    return {"ok": True, "count": len(ids)}


# ---------------- Приём заказов ----------------

class WindowIn(BaseModel):
    closed: bool = False
    message: str = Field(default="", max_length=500)
    schedule: bool = False
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4], max_length=7)
    from_: str = Field(default="00:00", alias="from", pattern=r"^\d{1,2}:\d{2}$")
    until: str = Field(default="23:59", pattern=r"^\d{1,2}:\d{2}$")


def _window_out(w: dict) -> dict:
    w = team.window(w)
    return {**w, "describe": team.describe(w)}


@router.get("/ordering")
async def get_ordering(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    shop = _window_out((tenant.settings or {}).get("ordering"))
    own = team.has(staff, "orders") and not team.is_senior(staff)  # менеджер своих клиентов
    mine = _window_out((staff.settings or {}).get("ordering")) if own else None
    me = staff if own else None
    return {"shop": shop, "mine": mine, "can_edit_shop": team.has(staff, "ordering_shop"),
            "state_shop": team.ordering_state(tenant, None), "state_mine": team.ordering_state(tenant, me) if me else None,
            "show_item_marks": service.marks_shown(tenant)}


class MarksIn(BaseModel):
    on: bool


@router.put("/ordering-marks")
async def set_item_marks(body: MarksIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Показывать ли клиентам отметки закупки в заказе (по умолчанию — нет)."""
    if not team.has(staff, "ordering_shop"):
        raise HTTPException(403, "Нет права «Приём заказов для всех»")
    tenant.settings = {**(tenant.settings or {}), "show_item_marks": body.on}
    await audit(db, tenant.id, staff.id, "ordering.marks", "tenant", tenant.id, {"on": body.on}, request)
    await db.commit()
    return await get_ordering(db, tenant, staff)


@router.put("/ordering/{scope}")
async def set_ordering(scope: str, body: WindowIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    data = team.window({**body.model_dump(by_alias=True)})
    if scope == "shop":
        if not team.has(staff, "ordering_shop"):
            raise HTTPException(403, "Нет права «Приём заказов для всех»")
        tenant.settings = {**(tenant.settings or {}), "ordering": data}
    elif scope == "mine":
        staff.settings = {**(staff.settings or {}), "ordering": data}
    else:
        raise HTTPException(404, "Неизвестная настройка")
    await audit(db, tenant.id, staff.id, f"ordering.{scope}", "tenant", tenant.id, data, request)
    await db.commit()
    return await get_ordering(db, tenant, staff)


# ---------------- Уведомления сотрудника ----------------

class NotifyIn(BaseModel):
    events: dict[str, bool]


@router.put("/me/notify")
async def set_notify(body: NotifyIn, db: DB, staff: CurrentStaff, tenant: CurrentTenant):
    cur = dict((staff.settings or {}).get("notify") or {})
    cur.update({k: bool(v) for k, v in body.events.items() if k in team.NOTIFY_EVENTS})
    staff.settings = {**(staff.settings or {}), "notify": cur}
    await db.commit()
    return {"notify": {k: cur.get(k, True) for k in team.NOTIFY_EVENTS}}


@router.get("/me/notify")
async def get_notify(staff: CurrentStaff):
    cur = (staff.settings or {}).get("notify") or {}
    return {"notify": {k: cur.get(k, True) for k in team.NOTIFY_EVENTS}, "events": team.NOTIFY_EVENTS,
            "telegram": bool(staff.telegram_id)}


# ---------------- Что клиент может сам сделать с заказом ----------------

def _rules_out(tenant, staff) -> dict:
    from app.orders import rules

    own = team.has(staff, "orders") and not team.is_senior(staff)
    return {
        "shop": rules.merged(tenant, None),
        "mine": rules.merged(tenant, staff) if own else None,
        "mine_set": rules.clean((staff.settings or {}).get("client_rules")) if own else None,
        "can_edit_shop": team.has(staff, "ordering_shop"),
        "labels": rules.LABELS,
    }


@router.get("/client-rules")
async def get_client_rules(tenant: CurrentTenant, staff: CurrentStaff):
    return _rules_out(tenant, staff)


class ClientRulesIn(BaseModel):
    rules: dict
    reset: bool = False  # «мои»: вернуться к настройкам компании


@router.put("/client-rules/{scope}")
async def set_client_rules(scope: str, body: ClientRulesIn, request: Request, db: DB, tenant: CurrentTenant,
                           staff: SalesStaff):
    from app.orders import rules

    data = rules.clean(body.rules)
    if scope == "shop":
        if not team.has(staff, "ordering_shop"):
            raise HTTPException(403, "Нет права «Приём заказов для всех»")
        tenant.settings = {**(tenant.settings or {}), "client_rules": {
            **rules.clean((tenant.settings or {}).get("client_rules")), **data}}
    elif scope == "mine":
        cur = {} if body.reset else rules.clean((staff.settings or {}).get("client_rules"))
        staff.settings = {**(staff.settings or {}), "client_rules": {**cur, **data}}
    else:
        raise HTTPException(404, "Неизвестная настройка")
    await audit(db, tenant.id, staff.id, f"client_rules.{scope}", "tenant", tenant.id, data, request)
    await db.commit()
    return _rules_out(tenant, staff)
