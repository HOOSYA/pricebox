"""Доставка и точки клиента.

У одного клиента (ИП) может быть много магазинов-точек со своими адресами и закупщиками.
В заказ кладётся снимок доставки (тип + адрес + контакт точки), чтобы правка точки
не меняла уже оформленные заказы. Кладовщику контакт точки не показывается.
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.audit import audit
from app.core.deps import DB, CurrentCustomer, CurrentTenant, SalesStaff
from app.core.security import utcnow
from app.models import Customer, CustomerPoint, Order
from app.orders import events

TYPES = {"internal": "Наша доставка", "pickup": "Самовывоз", "external": "Такси / курьер"}
MAX_POINTS = 50
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
WEEKDAYS_FULL = ("понедельник", "вторник", "среду", "четверг", "пятницу", "субботу", "воскресенье")


# ---------------- Настройки доставки магазина (tenant.settings["delivery"]) ----------------
# days: тип → дни недели (0 = пн … 6 = вс), в которые можно выбрать дату получения; по умолчанию все.
# pickup_address: откуда забирать самовывоз. notes: тип → подсказка клиенту при оформлении (многострочная).

def settings_of(tenant) -> dict:
    raw = (tenant.settings or {}).get("delivery") or {}
    days_raw = raw.get("days") or {}
    days = {}
    for t in TYPES:
        v = days_raw.get(t)
        days[t] = sorted({int(x) for x in v if isinstance(x, int) and 0 <= x <= 6}) if isinstance(v, list) else list(range(7))
    notes = {t: str((raw.get("notes") or {}).get(t) or "")[:1000] for t in TYPES}
    return {"days": days, "pickup_address": str(raw.get("pickup_address") or "")[:300], "notes": notes,
            "enabled": {t: bool(days[t]) for t in TYPES}}


def check_date(tenant, dtype: str | None, d) -> None:
    """Дата получения должна попадать в дни этого способа. Если дни ограничены — дата обязательна."""
    if not dtype or dtype not in TYPES:
        return
    allowed = settings_of(tenant)["days"][dtype]
    if not allowed:
        raise HTTPException(422, f"{TYPES[dtype]} сейчас недоступна — выберите другой способ получения")
    if d is None:
        if len(allowed) < 7:
            raise HTTPException(422, "Выберите дату получения")
        return
    if d.weekday() not in allowed:
        names = ", ".join(WEEKDAYS[i] for i in allowed)
        raise HTTPException(422, f"{TYPES[dtype]} — только по дням: {names}. Выберите другую дату")


class PointIn(BaseModel):
    title: str = Field(default="", max_length=200)
    address: str = Field(min_length=3, max_length=1000)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_phone: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=1000)


class DeliveryIn(BaseModel):
    type: str = Field(pattern="^(internal|pickup|external)$")
    point_id: int | None = None
    address: str | None = Field(default=None, max_length=1000)
    title: str | None = Field(default=None, max_length=200)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_phone: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=1000)
    save: bool = False  # сохранить новый адрес как точку клиента


def _clean(v: str | None) -> str | None:
    v = (v or "").strip()
    return v or None


def point_out(p: CustomerPoint) -> dict:
    return {"id": p.id, "title": p.title or "", "address": p.address, "contact_name": p.contact_name,
            "contact_phone": p.contact_phone, "note": p.note, "last_used_at": p.last_used_at}


def label(d: dict | None) -> str:
    return TYPES.get((d or {}).get("type"), "")


def delivery_out(d: dict | None, *, contacts: bool = True) -> dict | None:
    if not d or not d.get("type"):
        return None
    r = {"type": d["type"], "type_label": TYPES.get(d["type"], d["type"]), "point_id": d.get("point_id"),
         "title": d.get("title"), "address": d.get("address"), "note": d.get("note")}
    if contacts:
        r["contact_name"] = d.get("contact_name")
        r["contact_phone"] = d.get("contact_phone")
    return r


def short(d: dict | None) -> str:
    """Одна строка для списков и уведомлений: «Наша доставка · Магазин на Ленина, ул. Ленина 5»."""
    if not d or not d.get("type"):
        return ""
    parts = [TYPES.get(d["type"], d["type"])]
    place = ", ".join(x for x in (d.get("title"), d.get("address")) if x)
    if place and d["type"] != "pickup":
        parts.append(place)
    return " · ".join(parts)


async def _points(db, customer: Customer, ctx=None) -> list[CustomerPoint]:
    """Адреса клиента; у участника ИП — адреса организации, доступные ему (все или назначенные владельцем)."""
    from app.customers import orgs

    ctx = ctx if ctx is not None else await orgs.ctx_of(db, customer.id)
    return (await db.execute(
        select(CustomerPoint).where(orgs.points_cond(customer.id, ctx))
        .order_by(CustomerPoint.last_used_at.desc().nulls_last(), CustomerPoint.id))).scalars().all()


async def _point(db, customer: Customer, pid: int, *, org_id: int | None = None) -> CustomerPoint:
    """Точка, доступная клиенту. org_id — менеджер в заказе ИП: подходит любой адрес этой организации."""
    from app.customers import orgs

    p = await db.get(CustomerPoint, pid)
    if not p or p.archived or p.tenant_id != customer.tenant_id:
        raise HTTPException(404, "Адрес не найден")
    if org_id and p.org_id == org_id:
        return p
    ctx = await orgs.ctx_of(db, customer.id)
    if ctx:
        ok = p.org_id == ctx.org.id and (ctx.full or p.id in ctx.point_ids)
    else:
        ok = p.customer_id == customer.id and p.org_id is None
    if not ok:
        raise HTTPException(404, "Адрес не найден")
    return p


async def _editable_by(db, customer: Customer, *, staff: bool = False):
    """Кто меняет адреса ИП: владелец (и менеджер в карточке клиента). Человек на адресе — только выбирает."""
    from app.customers import orgs

    ctx = await orgs.ctx_of(db, customer.id)
    if ctx and not ctx.is_owner and not staff:
        raise HTTPException(403, "Адреса организации меняет владелец ИП")
    return ctx


async def _add_point(db, customer: Customer, body: PointIn, *, staff: bool = False) -> CustomerPoint:
    ctx = await _editable_by(db, customer, staff=staff)
    if len(await _points(db, customer, ctx)) >= MAX_POINTS:
        raise HTTPException(409, f"Не больше {MAX_POINTS} адресов")
    p = CustomerPoint(tenant_id=customer.tenant_id, customer_id=ctx.org.owner_customer_id if ctx else customer.id,
                      org_id=ctx.org.id if ctx else None, title=(body.title or "").strip(),
                      address=body.address.strip(), contact_name=_clean(body.contact_name),
                      contact_phone=_clean(body.contact_phone), note=_clean(body.note))
    db.add(p)
    await db.flush()
    return p


def _apply(p: CustomerPoint, body: PointIn) -> None:
    p.title = (body.title or "").strip()
    p.address = body.address.strip()
    p.contact_name = _clean(body.contact_name)
    p.contact_phone = _clean(body.contact_phone)
    p.note = _clean(body.note)


async def resolve(db, customer: Customer | None, body: DeliveryIn | None, *, org_id: int | None = None) -> dict | None:
    """Снимок доставки для заказа. Самовывоз — без адреса; доставка — точка клиента или новый адрес.
    Участник ИП оформляет заказ только на адрес организации (и при самовывозе — «для какого магазина»)."""
    from app.customers import orgs

    if body is None:
        return None
    ctx = await orgs.ctx_of(db, customer.id) if customer else None
    if ctx or org_id:
        if body.point_id:
            p = await _point(db, customer, body.point_id, org_id=org_id)
        elif body.save and body.type != "pickup" and (org_id or ctx.is_owner):
            addr = _clean(body.address)
            if not addr or len(addr) < 3:
                raise HTTPException(422, "Укажите адрес доставки")
            p = await _add_point(db, customer, PointIn(title=body.title or "", address=addr, contact_name=body.contact_name,
                                                       contact_phone=body.contact_phone), staff=bool(org_id))
        else:
            raise HTTPException(422, "Выберите адрес организации, для которого заказ")
        p.last_used_at = utcnow()
        if body.type == "pickup":
            return {"type": "pickup", "point_id": p.id, "title": p.title or p.address, "note": _clean(body.note)}
        return {"type": body.type, "point_id": p.id, "title": p.title or None, "address": p.address,
                "contact_name": p.contact_name, "contact_phone": p.contact_phone, "note": _clean(body.note) or p.note}
    if body.type == "pickup":
        return {"type": "pickup", "note": _clean(body.note)}
    if (body.point_id or body.save) and customer is None:
        raise HTTPException(422, "У заказа нет клиента — укажите адрес вручную")
    if body.point_id:
        p = await _point(db, customer, body.point_id)
    else:
        addr = _clean(body.address)
        if not addr or len(addr) < 3:
            raise HTTPException(422, "Укажите адрес доставки")
        pin = PointIn(title=body.title or "", address=addr, contact_name=body.contact_name,
                      contact_phone=body.contact_phone, note=None)
        if body.save:
            p = await _add_point(db, customer, pin)
        else:
            return {"type": body.type, "point_id": None, "title": _clean(body.title), "address": addr,
                    "contact_name": _clean(body.contact_name), "contact_phone": _clean(body.contact_phone),
                    "note": _clean(body.note)}
    p.last_used_at = utcnow()
    return {"type": body.type, "point_id": p.id, "title": p.title or None, "address": p.address,
            "contact_name": p.contact_name, "contact_phone": p.contact_phone, "note": _clean(body.note) or p.note}


# ── Клиент: мои адреса ─────────────────────────────────────────────
me_router = APIRouter(prefix="/api/me/points", tags=["points"])


@me_router.get("")
async def my_points(customer: CurrentCustomer, db: DB):
    return {"items": [point_out(p) for p in await _points(db, customer)], "types": TYPES}


@me_router.post("", status_code=201)
async def add_my_point(body: PointIn, customer: CurrentCustomer, db: DB):
    p = await _add_point(db, customer, body)
    await db.commit()
    return point_out(p)


@me_router.put("/{pid}")
async def edit_my_point(pid: int, body: PointIn, customer: CurrentCustomer, db: DB):
    await _editable_by(db, customer)
    p = await _point(db, customer, pid)
    _apply(p, body)
    await db.commit()
    return point_out(p)


@me_router.delete("/{pid}")
async def del_my_point(pid: int, customer: CurrentCustomer, db: DB):
    await _editable_by(db, customer)
    p = await _point(db, customer, pid)
    p.archived = True  # старые заказы хранят свой снимок, точку просто прячем
    await db.commit()
    return {"ok": True}


# ── Менеджер: точки клиента и доставка заказа ──────────────────────
admin_router = APIRouter(prefix="/api/admin", tags=["admin-points"])


async def _cust(db, tenant, cid: int, staff) -> Customer:
    from app.orders.admin import _customer

    return await _customer(db, tenant, cid, staff)


@admin_router.get("/customers/{cid}/points")
async def customer_points(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    from app.customers import orgs

    c = await _cust(db, tenant, cid, staff)
    ctx = await orgs.ctx_of(db, c.id)  # человек ИП: менеджеру — все адреса организации (для доставки заказа)
    pts = await orgs.org_points(db, ctx.org.id) if ctx else await _points(db, c)
    return {"items": [point_out(p) for p in pts], "types": TYPES}


@admin_router.post("/customers/{cid}/points", status_code=201)
async def add_customer_point(cid: int, body: PointIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    c = await _cust(db, tenant, cid, staff)
    p = await _add_point(db, c, body, staff=True)
    await audit(db, tenant.id, staff.id, "point.add", "customer", c.id, {"point": p.id})
    await db.commit()
    return point_out(p)


@admin_router.put("/customers/{cid}/points/{pid}")
async def edit_customer_point(cid: int, pid: int, body: PointIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    from app.customers import orgs

    c = await _cust(db, tenant, cid, staff)
    p = await _point(db, c, pid, org_id=await orgs.org_id_of(db, c.id))
    _apply(p, body)
    await audit(db, tenant.id, staff.id, "point.edit", "customer", c.id, {"point": p.id})
    await db.commit()
    return point_out(p)


@admin_router.delete("/customers/{cid}/points/{pid}")
async def del_customer_point(cid: int, pid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    from app.customers import orgs

    c = await _cust(db, tenant, cid, staff)
    p = await _point(db, c, pid, org_id=await orgs.org_id_of(db, c.id))
    p.archived = True
    await audit(db, tenant.id, staff.id, "point.delete", "customer", c.id, {"point": p.id})
    await db.commit()
    return {"ok": True}


@admin_router.put("/orders/{oid}/delivery")
async def set_order_delivery(oid: int, body: DeliveryIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    from app.orders.admin import _order, _order_detail

    o: Order = await _order(db, tenant, oid, lock=True, staff=staff)
    if o.status in ("done", "cancelled"):
        raise HTTPException(409, "Заказ уже завершён")
    c = await db.get(Customer, o.customer_id) if o.customer_id else None
    o.delivery = await resolve(db, c, body, org_id=o.org_id)
    if o.org_id:
        o.point_id = (o.delivery or {}).get("point_id") or o.point_id
    await audit(db, tenant.id, staff.id, "order.delivery", "order", o.id, {"type": body.type})
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "updated")
    return await _order_detail(db, tenant, o)


# ---------------- Настройки доставки: клиенту (оформление) и сотруднику ----------------
from app.core.deps import CurrentStaff  # noqa: E402
from app.orders import team  # noqa: E402

public_router = APIRouter(prefix="/api/delivery", tags=["delivery"])


@public_router.get("/options")
async def delivery_options(tenant: CurrentTenant):
    """Для оформления: способы получения, дни, адрес склада, подсказки. Без входа — это не секрет."""
    return {**settings_of(tenant), "types": TYPES}


class DeliverySettingsIn(BaseModel):
    days: dict[str, list[int]] | None = None
    pickup_address: str | None = Field(default=None, max_length=300)
    notes: dict[str, str] | None = None


@admin_router.get("/delivery-settings")
async def get_delivery_settings(tenant: CurrentTenant, staff: CurrentStaff):
    return {**settings_of(tenant), "types": TYPES, "can_edit": team.has(staff, "delivery")}


@admin_router.put("/delivery-settings")
async def set_delivery_settings(body: DeliverySettingsIn, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    if not team.has(staff, "delivery"):
        raise HTTPException(403, "Нет права «Настройки доставки»")
    cur = dict((tenant.settings or {}).get("delivery") or {})
    if body.days is not None:
        days = {**(cur.get("days") or {})}
        for t, v in body.days.items():
            if t in TYPES:
                days[t] = sorted({int(x) for x in v if 0 <= int(x) <= 6})
        if not any(days.get(t, list(range(7))) for t in TYPES):
            raise HTTPException(422, "Оставьте хотя бы один способ получения хотя бы в один день")
        cur["days"] = days
    if body.pickup_address is not None:
        cur["pickup_address"] = body.pickup_address.strip()
    if body.notes is not None:
        cur["notes"] = {**(cur.get("notes") or {}), **{t: (v or "").strip()[:1000] for t, v in body.notes.items() if t in TYPES}}
    tenant.settings = {**(tenant.settings or {}), "delivery": cur}
    await audit(db, tenant.id, staff.id, "delivery.settings", "tenant", tenant.id, cur, None)
    await db.commit()
    return await get_delivery_settings(tenant, staff)
