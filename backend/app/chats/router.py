"""Общий чат: раздел «Чаты» в админке и «Чат с менеджером» у клиента."""
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.chats import avatars
from app.chats import service as chat
from app.core import idem
from app.core.deps import DB, CurrentCustomer, CurrentTenant, SalesStaff, rate_limit
from app.core.queue import try_enqueue
from app.models import AuthIdentity, Customer, Order, OrderItem, OrderMessage, StaffUser
from app.models.orders import ORDER_STATUSES
from app.orders import events, team
from app.orders.feedback import _photo, clean_attachments
from app.orders.router import notify

router = APIRouter(prefix="/api/admin/chats", tags=["admin-chats"])
me = APIRouter(prefix="/api/me/chat", tags=["chat"])


class SendIn(BaseModel):
    text: str = Field(default="", max_length=chat.MAX_MESSAGE)
    attachments: list[dict] = Field(default_factory=list, max_length=6)
    order_id: int | None = None
    auto: bool = True  # без явного заказа — подставить единственный активный


class TagIn(BaseModel):
    order_id: int | None = None


async def _notify(m_id: int, order_id: int | None) -> None:
    if order_id:
        await notify(order_id, f"chat:{m_id}")
    else:
        await try_enqueue("notify_chat", m_id)  # сбой очереди — в лог, сообщение уже сохранено


def _order_brief(o: Order) -> dict:
    return {"id": o.id, "number": o.number, "status": o.status, "status_label": ORDER_STATUSES[o.status],
            "total": float(o.total), "created_at": o.created_at, "desired_date": o.desired_date}


# ---------------- Админка ----------------

async def _customer(db, tenant, staff, cid: int) -> Customer:
    c = await db.get(Customer, cid)
    if not c or c.tenant_id != tenant.id or not team.can_see_customer(staff, c):
        raise HTTPException(404, "Клиент не найден")
    return c


@router.get("")
async def conversations(db: DB, tenant: CurrentTenant, staff: SalesStaff, q: str | None = Query(None, max_length=100),
                        filter: str = Query("all", pattern="^(all|unread|mine)$"),  # noqa: A002
                        limit: int = Query(40, ge=1, le=100), offset: int = Query(0, ge=0)):
    """Диалоги: последние сверху. С поиском — любой клиент (чтобы начать переписку первым)."""
    last = (select(OrderMessage.customer_id.label("cid"), func.max(OrderMessage.id).label("last_id"))
            .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author != "system")
            .group_by(OrderMessage.customer_id).subquery())
    unread = (select(OrderMessage.customer_id.label("cid"), func.count().label("n"))
              .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author == "customer", OrderMessage.read_at.is_(None))
              .group_by(OrderMessage.customer_id).subquery())
    staff_accounts = select(StaffUser.customer_id).where(StaffUser.tenant_id == tenant.id, StaffUser.customer_id.is_not(None))
    conds = [Customer.tenant_id == tenant.id, Customer.id.not_in(staff_accounts), *team.customer_scope(staff)]
    if filter == "mine":
        conds.append(Customer.manager_id == staff.id)
    if filter == "unread":
        conds.append(unread.c.n > 0)
    base = select(Customer, last.c.last_id, unread.c.n)
    if q and q.strip():
        s = q.strip()
        digits = "".join(ch for ch in s if ch.isdigit())
        ors = [Customer.name.ilike(f"%{s}%"), Customer.company.ilike(f"%{s}%"), Customer.email.ilike(f"%{s}%")]
        if len(digits) >= 4:
            ors.append(Customer.phone.like(f"%{digits[-10:]}%"))
        conds.append(or_(*ors))
    # Диалоги сверху, ниже — все остальные клиенты (написать можно любому)
    base = base.outerjoin(last, last.c.cid == Customer.id).outerjoin(unread, unread.c.cid == Customer.id).where(*conds)
    rows = (await db.execute(base.order_by(last.c.last_id.desc().nulls_last(), Customer.last_seen_at.desc().nulls_last(), Customer.id.desc())
                             .limit(limit + 1).offset(offset))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    msgs = {m.id: m for m in (await db.execute(select(OrderMessage).where(
        OrderMessage.id.in_([r[1] for r in rows if r[1]])))).scalars()}
    names = await chat.staff_names(db, tenant.id)
    nums = await chat.order_numbers(db, {m.order_id for m in msgs.values()})
    act = await chat.active_orders(db, [c.id for c, *_ in rows])
    avs = await avatars.urls(db, [c.id for c, *_ in rows])
    total_unread = await db.scalar(select(func.count()).select_from(
        select(unread.c.cid).join(Customer, Customer.id == unread.c.cid)
        .where(Customer.tenant_id == tenant.id, *team.customer_scope(staff), unread.c.n > 0).subquery()))
    return {
        "items": [{
            "customer": {"id": c.id, "name": c.name, "company": c.company, "phone": c.phone, "avatar": avs.get(c.id),
                         "manager_id": c.manager_id, "manager": names.get(c.manager_id) if c.manager_id else None},
            "last": chat.out(msgs[lid], names, nums) if lid in msgs else None,
            "unread": n or 0,
            "active": [{"id": o.id, "number": o.number, "status": o.status} for o in act.get(c.id, [])],
        } for c, lid, n in rows],
        "unread_total": total_unread or 0,
        "has_more": has_more,
    }


@router.get("/unread")
async def unread_total(db: DB, tenant: CurrentTenant, staff: SalesStaff):
    n = await db.scalar(select(func.count(func.distinct(OrderMessage.customer_id))).join(Customer, Customer.id == OrderMessage.customer_id)
                        .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author == "customer",
                               OrderMessage.read_at.is_(None), *team.customer_scope(staff)))
    return {"unread": n or 0}


@router.get("/{cid}")
async def conversation(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Шапка диалога и правая панель: клиент и его заказы."""
    c = await _customer(db, tenant, staff, cid)
    orders = list((await db.execute(select(Order).where(Order.customer_id == c.id).order_by(Order.id.desc()).limit(30))).scalars())
    counts = dict((await db.execute(select(OrderItem.order_id, func.count()).where(
        OrderItem.order_id.in_([o.id for o in orders])).group_by(OrderItem.order_id))).all()) if orders else {}
    frag = dict((await db.execute(select(OrderMessage.order_id, func.count()).where(
        OrderMessage.customer_id == c.id, OrderMessage.order_id.is_not(None), OrderMessage.author != "system")
        .group_by(OrderMessage.order_id))).all())
    live = [o for o in orders if o.status != "cancelled"]
    idents = sorted({i.provider for i in (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == c.id))).scalars()})
    names = await chat.staff_names(db, tenant.id)
    return {
        "customer": {"id": c.id, "name": c.name, "company": c.company, "phone": c.phone, "email": c.email,
                     "manager_id": c.manager_id, "manager": names.get(c.manager_id) if c.manager_id else None,
                     "channels": idents, "last_seen_at": c.last_seen_at,
                     "avatar": (await avatars.urls(db, [c.id])).get(c.id)},
        "stats": {"orders": len(live), "spent": float(sum(o.total for o in live))},
        "orders": [{**_order_brief(o), "items": counts.get(o.id, 0), "messages": frag.get(o.id, 0)} for o in orders],
        "default_order": await chat.default_order(db, c.id),
    }


@router.get("/{cid}/messages")
async def messages(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff,
                   before: int = Query(0, ge=0), after: int = Query(0, ge=0)):
    c = await _customer(db, tenant, staff, cid)
    if await chat.mark_read(db, c.id, "staff"):
        await db.commit()
        await events.publish(tenant.id, c.id, 0, "read", cid=c.id)
    rows, more = await chat.page(db, c.id, before, after)
    return {"items": await chat.render(db, tenant.id, rows), "more": more}


@router.post("/{cid}/messages", status_code=201)
async def send(cid: int, body: SendIn, db: DB, tenant: CurrentTenant, staff: SalesStaff, idem_key: idem.IdemKey = None):
    c = await _customer(db, tenant, staff, cid)
    scope = f"msg:s{staff.id}"
    # повтор после обрыва — отдаём уже сохранённое сообщение
    if (prev := await idem.begin(scope, idem_key)) and (old := await db.get(OrderMessage, prev)) and old.customer_id == c.id:
        return (await chat.render(db, tenant.id, [old]))[0]
    try:
        o = await chat.check_order(db, c.id, body.order_id)
        oid = o.id if o else (await chat.default_order(db, c.id) if body.auto else None)
        m = chat.add(db, tenant.id, c.id, "staff", body.text, staff=staff, order_id=oid,
                     attachments=clean_attachments(body.attachments, tenant_id=tenant.id, folder=f"c{c.id}"))
        await chat.mark_read(db, c.id, "staff")
        await db.flush()
        res = (await chat.render(db, tenant.id, [m]))[0]
        await db.commit()
    except BaseException:
        await idem.fail(scope, idem_key)
        raise
    await idem.done(scope, idem_key, m.id)
    await events.publish(tenant.id, c.id, oid or 0, "message", cid=c.id)
    await _notify(m.id, oid)
    return res


@router.patch("/messages/{mid}")
async def retag(mid: int, body: TagIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Перепривязать сообщение к другому заказу клиента или снять метку."""
    m = await db.get(OrderMessage, mid)
    if not m or m.tenant_id != tenant.id or m.author == "system":
        raise HTTPException(404, "Сообщение не найдено")
    c = await _customer(db, tenant, staff, m.customer_id)
    o = await chat.check_order(db, c.id, body.order_id)
    old = m.order_id
    m.order_id = o.id if o else None
    res = (await chat.render(db, tenant.id, [m]))[0]
    await db.commit()
    await events.publish(tenant.id, c.id, m.order_id or old or 0, "message", cid=c.id)
    return res


@router.post("/{cid}/photos", dependencies=[rate_limit("photo", 60, 600)])
async def photo(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff, file: UploadFile = File(...)):
    c = await _customer(db, tenant, staff, cid)
    return await _photo(file, tenant.id, f"c{c.id}")


# ---------------- Клиент ----------------

@me.get("")
async def my_chat(db: DB, customer: CurrentCustomer, before: int = Query(0, ge=0), after: int = Query(0, ge=0)):
    if await chat.mark_read(db, customer.id, "customer"):
        await db.commit()
        await events.publish(customer.tenant_id, None, 0, "read", cid=customer.id)
    rows, more = await chat.page(db, customer.id, before, after)
    act = (await chat.active_orders(db, [customer.id])).get(customer.id, [])
    mgr = await db.get(StaffUser, customer.manager_id) if customer.manager_id else None
    return {"items": await chat.render(db, customer.tenant_id, rows), "more": more,
            "active": [_order_brief(o) for o in act],
            "manager": (mgr.name or "Менеджер") if mgr and mgr.is_active else None}


@me.get("/unread")
async def my_unread(db: DB, customer: CurrentCustomer):
    return {"unread": await chat.unread_for_customer(db, customer.id)}


@me.post("", status_code=201, dependencies=[rate_limit("chat", 30, 60)])
async def my_send(body: SendIn, db: DB, customer: CurrentCustomer, idem_key: idem.IdemKey = None):
    scope = f"msg:c{customer.id}"
    # повтор после обрыва — отдаём уже сохранённое сообщение
    if (prev := await idem.begin(scope, idem_key)) and (old := await db.get(OrderMessage, prev)) and old.customer_id == customer.id:
        return (await chat.render(db, customer.tenant_id, [old]))[0]
    try:
        o = await chat.check_order(db, customer.id, body.order_id)
        oid = o.id if o else (await chat.default_order(db, customer.id) if body.auto else None)
        m = chat.add(db, customer.tenant_id, customer.id, "customer", body.text, order_id=oid,
                     attachments=clean_attachments(body.attachments, tenant_id=customer.tenant_id, folder=f"c{customer.id}"))
        await chat.mark_read(db, customer.id, "customer")
        await db.flush()
        res = (await chat.render(db, customer.tenant_id, [m]))[0]
        await db.commit()
    except BaseException:
        await idem.fail(scope, idem_key)
        raise
    await idem.done(scope, idem_key, m.id)
    await events.publish(customer.tenant_id, customer.id, oid or 0, "message", cid=customer.id)
    await _notify(m.id, oid)
    return res


@me.post("/photos", dependencies=[rate_limit("photo", 30, 600)])
async def my_photo(customer: CurrentCustomer, file: UploadFile = File(...)):
    return await _photo(file, customer.tenant_id, f"c{customer.id}")
