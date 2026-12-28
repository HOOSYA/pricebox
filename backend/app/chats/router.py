"""Общий чат: раздел «Чаты» в админке и «Чат с менеджером» у клиента."""
from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import aliased

from app.chats import avatars
from app.chats import service as chat
from app.core import idem
from app.core.deps import DB, CurrentCustomer, CurrentTenant, SalesStaff, rate_limit
from app.core.queue import try_enqueue
from app.core.security import utcnow
from app.customers import orgs
from app.models import AuthIdentity, Customer, CustomerOrg, CustomerOrgMember, CustomerPoint, Order, OrderItem, OrderMessage, StaffUser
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


CLOSED = ("done", "cancelled")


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
    # Обычный клиент — свой диалог; ИП — одна запись (на владельце) со всеми чатами организации внутри
    last = (select(OrderMessage.customer_id.label("cid"), func.max(OrderMessage.id).label("last_id"))
            .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author != "system", OrderMessage.org_id.is_(None))
            .group_by(OrderMessage.customer_id).subquery())
    unread = (select(OrderMessage.customer_id.label("cid"), func.count().label("n"))
              .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author == "customer", OrderMessage.read_at.is_(None),
                     OrderMessage.org_id.is_(None))
              .group_by(OrderMessage.customer_id).subquery())
    olast = (select(OrderMessage.org_id.label("oid"), func.max(OrderMessage.id).label("last_id"))
             .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author != "system", OrderMessage.org_id.is_not(None))
             .group_by(OrderMessage.org_id).subquery())
    ounread = (select(OrderMessage.org_id.label("oid"), func.count().label("n"))
               .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author == "customer", OrderMessage.read_at.is_(None),
                      OrderMessage.org_id.is_not(None))
               .group_by(OrderMessage.org_id).subquery())
    mem = aliased(CustomerOrgMember)
    org_key = func.coalesce(mem.org_id, -1)
    lid = func.greatest(last.c.last_id, olast.c.last_id)
    n_unread = func.coalesce(unread.c.n, 0) + func.coalesce(ounread.c.n, 0)
    staff_accounts = select(StaffUser.customer_id).where(StaffUser.tenant_id == tenant.id, StaffUser.customer_id.is_not(None))
    # люди ИП (кроме владельца) отдельными строками не показываются — их переписка внутри записи ИП
    conds = [Customer.tenant_id == tenant.id, Customer.id.not_in(staff_accounts), *team.customer_scope(staff),
             or_(mem.id.is_(None), mem.role == "owner")]
    if filter == "mine":
        conds.append(Customer.manager_id == staff.id)
    if filter == "unread":
        conds.append(n_unread > 0)
    base = select(Customer, lid, n_unread, mem.org_id)
    if q and q.strip():
        s = q.strip()
        digits = "".join(ch for ch in s if ch.isdigit())
        ors = [Customer.name.ilike(f"%{s}%"), Customer.company.ilike(f"%{s}%"), Customer.email.ilike(f"%{s}%")]
        if len(digits) >= 4:
            ors.append(Customer.phone.like(f"%{digits[-10:]}%"))
        # по названию ИП и по имени человека на адресе находится запись ИП
        person = aliased(Customer)
        pm = aliased(CustomerOrgMember)
        ors.append(org_key.in_(select(CustomerOrg.id).where(CustomerOrg.tenant_id == tenant.id, CustomerOrg.name.ilike(f"%{s}%"))))
        ors.append(org_key.in_(select(pm.org_id).join(person, person.id == pm.customer_id).where(
            pm.tenant_id == tenant.id, person.name.ilike(f"%{s}%"))))
        conds.append(or_(*ors))
    # Диалоги сверху, ниже — все остальные клиенты (написать можно любому)
    base = (base.outerjoin(mem, mem.customer_id == Customer.id)
            .outerjoin(last, last.c.cid == Customer.id).outerjoin(unread, unread.c.cid == Customer.id)
            .outerjoin(olast, olast.c.oid == mem.org_id).outerjoin(ounread, ounread.c.oid == mem.org_id).where(*conds))
    rows = (await db.execute(base.order_by(lid.desc().nulls_last(), Customer.last_seen_at.desc().nulls_last(), Customer.id.desc())
                             .limit(limit + 1).offset(offset))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    msgs = {m.id: m for m in (await db.execute(select(OrderMessage).where(
        OrderMessage.id.in_([r[1] for r in rows if r[1]])))).scalars()}
    names = await chat.staff_names(db, tenant.id)
    nums = await chat.order_numbers(db, {m.order_id for m in msgs.values()})
    people = await chat.people_names(db, list(msgs.values()))
    act = await chat.active_orders(db, [c.id for c, _, _, oid in rows if not oid])
    org_ids = [oid for *_, oid in rows if oid]
    org_rows = {o.id: o for o in (await db.execute(select(CustomerOrg).where(CustomerOrg.id.in_(org_ids)))).scalars()} if org_ids else {}
    org_act: dict[int, list[Order]] = {}
    org_cnt: dict[int, tuple[int, int]] = {}
    if org_ids:
        for o in (await db.execute(select(Order).where(Order.org_id.in_(org_ids), Order.status.in_(chat.ACTIVE))
                                   .order_by(Order.id.desc()))).scalars():
            org_act.setdefault(o.org_id, []).append(o)
        pc = dict((await db.execute(select(CustomerPoint.org_id, func.count()).where(
            CustomerPoint.org_id.in_(org_ids), CustomerPoint.archived.is_(False)).group_by(CustomerPoint.org_id))).all())
        mc = dict((await db.execute(select(CustomerOrgMember.org_id, func.count()).where(
            CustomerOrgMember.org_id.in_(org_ids)).group_by(CustomerOrgMember.org_id))).all())
        org_cnt = {i: (pc.get(i, 0), mc.get(i, 0)) for i in org_ids}
    avs = await avatars.urls(db, [c.id for c, *_ in rows])
    # всего диалогов с непрочитанным: обычные клиенты + ИП (каждая — один диалог)
    u1 = await db.scalar(select(func.count()).select_from(
        select(unread.c.cid).join(Customer, Customer.id == unread.c.cid)
        .where(Customer.tenant_id == tenant.id, *team.customer_scope(staff), unread.c.n > 0).subquery())) or 0
    u2 = await db.scalar(select(func.count(func.distinct(OrderMessage.org_id))).join(Customer, Customer.id == OrderMessage.customer_id)
                         .where(OrderMessage.tenant_id == tenant.id, OrderMessage.org_id.is_not(None),
                                OrderMessage.author == "customer", OrderMessage.read_at.is_(None),
                                *team.customer_scope(staff))) or 0

    def org_brief(oid):
        o = org_rows.get(oid)
        if not o:
            return None
        pc, mc = org_cnt.get(oid, (0, 0))
        return {"id": o.id, "name": o.name, "points": pc, "members": mc}

    return {
        "items": [{
            "customer": {"id": c.id, "name": c.name, "company": c.company, "phone": c.phone, "avatar": avs.get(c.id),
                         "manager_id": c.manager_id, "manager": names.get(c.manager_id) if c.manager_id else None},
            "org": org_brief(oid) if oid else None,
            "last": chat.out(msgs[lid_], names, nums, people) if lid_ in msgs else None,
            "unread": n or 0,
            "active": [{"id": o.id, "number": o.number, "status": o.status}
                       for o in (org_act.get(oid, []) if oid else act.get(c.id, []))],
        } for c, lid_, n, oid in rows],
        "unread_total": u1 + u2,
        "has_more": has_more,
    }


@router.get("/unread")
async def unread_total(db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Сколько диалогов с непрочитанным: ИП считается одним диалогом."""
    key = func.coalesce(-OrderMessage.org_id, OrderMessage.customer_id)
    n = await db.scalar(select(func.count(func.distinct(key))).join(Customer, Customer.id == OrderMessage.customer_id)
                        .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author == "customer",
                               OrderMessage.read_at.is_(None), *team.customer_scope(staff)))
    return {"unread": n or 0}


async def _staff_threads(db, org: CustomerOrg) -> dict:
    """Навигация менеджера внутри ИП: общий чат + ветки заказов (адрес, человек, статус, непрочитанные)."""
    members = await orgs.member_ids(db, org.id)
    common = orgs.common_cond(org.id, legacy_customer_ids=members)
    cu = await db.scalar(select(func.count()).where(common, OrderMessage.author == "customer", OrderMessage.read_at.is_(None))) or 0
    clast = await db.scalar(select(func.max(OrderMessage.created_at)).where(common, OrderMessage.author != "system"))
    orders = list((await db.execute(select(Order).where(Order.org_id == org.id).order_by(Order.id.desc()).limit(100))).scalars())
    ids = [o.id for o in orders]
    un = dict((await db.execute(select(OrderMessage.order_id, func.count()).where(
        OrderMessage.order_id.in_(ids), OrderMessage.author == "customer", OrderMessage.read_at.is_(None))
        .group_by(OrderMessage.order_id))).all()) if ids else {}
    lastat = dict((await db.execute(select(OrderMessage.order_id, func.max(OrderMessage.created_at)).where(
        OrderMessage.order_id.in_(ids), OrderMessage.author != "system").group_by(OrderMessage.order_id))).all()) if ids else {}
    pts = {p.id: p for p in (await db.execute(select(CustomerPoint).where(CustomerPoint.org_id == org.id))).scalars()}
    who = dict((await db.execute(select(Customer.id, Customer.name).where(
        Customer.id.in_({o.customer_id for o in orders} or {0})))).all())
    return {
        "common": {"unread": cu, "last_at": clast},
        "threads": [{**_order_brief(o), "point": orgs.point_brief(pts.get(o.point_id)), "customer_id": o.customer_id,
                     "person": who.get(o.customer_id) or (o.contact or {}).get("name"), "in_common": o.chat_in_common,
                     "archived": o.status in CLOSED, "unread": un.get(o.id, 0), "last_at": lastat.get(o.id)}
                    for o in orders],
    }


async def _staff_cond(db, ctx: orgs.Ctx, thread: int | None):
    """Выборка сообщений для менеджера: ветка заказа ИП или общий чат (с личной перепиской людей ИП до вступления)."""
    if thread:
        o = await db.get(Order, thread)
        if not o or o.org_id != ctx.org.id:
            raise HTTPException(404, "Ветка не найдена")
        return OrderMessage.order_id == thread
    return orgs.common_cond(ctx.org.id, legacy_customer_ids=await orgs.member_ids(db, ctx.org.id))


@router.get("/{cid}")
async def conversation(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Шапка диалога и правая панель: клиент и его заказы. У ИП — организация, адреса, люди и ветки заказов."""
    c = await _customer(db, tenant, staff, cid)
    ctx = await orgs.ctx_of(db, c.id)
    oq = select(Order).where(Order.org_id == ctx.org.id) if ctx else select(Order).where(Order.customer_id == c.id)
    orders = list((await db.execute(oq.order_by(Order.id.desc()).limit(30))).scalars())
    counts = dict((await db.execute(select(OrderItem.order_id, func.count()).where(
        OrderItem.order_id.in_([o.id for o in orders])).group_by(OrderItem.order_id))).all()) if orders else {}
    frag = dict((await db.execute(select(OrderMessage.order_id, func.count()).where(
        OrderMessage.order_id.in_([o.id for o in orders] or [0]), OrderMessage.author != "system")
        .group_by(OrderMessage.order_id))).all())
    live = [o for o in orders if o.status != "cancelled"]
    idents = sorted({i.provider for i in (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == c.id))).scalars()})
    names = await chat.staff_names(db, tenant.id)
    d = {
        "customer": {"id": c.id, "name": c.name, "company": c.company, "phone": c.phone, "email": c.email,
                     "manager_id": c.manager_id, "manager": names.get(c.manager_id) if c.manager_id else None,
                     "channels": idents, "last_seen_at": c.last_seen_at,
                     "avatar": (await avatars.urls(db, [c.id])).get(c.id)},
        "stats": {"orders": len(live), "spent": float(sum(o.total for o in live))},
        "orders": [{**_order_brief(o), "items": counts.get(o.id, 0), "messages": frag.get(o.id, 0)} for o in orders],
        "default_order": None if ctx else await chat.default_order(db, c.id),
        "org": None,
    }
    if ctx:
        d["org"] = {**await orgs.org_view(db, ctx.org, staff=True), **await _staff_threads(db, ctx.org)}
    return d


@router.get("/{cid}/messages")
async def messages(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff,
                   before: int = Query(0, ge=0), after: int = Query(0, ge=0), thread: int = Query(0, ge=0)):
    """thread — для ИП: 0 — общий чат организации, иначе id заказа (ветка)."""
    c = await _customer(db, tenant, staff, cid)
    ctx = await orgs.ctx_of(db, c.id)
    if not ctx:
        if await chat.mark_read(db, c.id, "staff"):
            await db.commit()
            await events.publish(tenant.id, c.id, 0, "read", cid=c.id)
        rows, more = await chat.page(db, c.id, before, after)
        return {"items": await chat.render(db, tenant.id, rows), "more": more}
    cond = await _staff_cond(db, ctx, thread)
    res = await db.execute(update(OrderMessage).where(cond, OrderMessage.author == "customer", OrderMessage.read_at.is_(None))
                           .values(read_at=utcnow()).execution_options(synchronize_session=False))
    if res.rowcount:
        await db.commit()
        await events.publish(tenant.id, None, thread, "read", cid=c.id, org=ctx.org.id)
    rows, more = await chat.page(db, c.id, before, after, cond=cond)
    return {"items": await chat.render(db, tenant.id, rows), "more": more, "thread": thread}


@router.post("/{cid}/messages", status_code=201)
async def send(cid: int, body: SendIn, db: DB, tenant: CurrentTenant, staff: SalesStaff, idem_key: idem.IdemKey = None):
    c = await _customer(db, tenant, staff, cid)
    ctx = await orgs.ctx_of(db, c.id)
    scope = f"msg:s{staff.id}"
    # повтор после обрыва — отдаём уже сохранённое сообщение
    if (prev := await idem.begin(scope, idem_key)) and (old := await db.get(OrderMessage, prev)) and \
            (old.customer_id == c.id or (ctx and old.org_id == ctx.org.id)):
        return (await chat.render(db, tenant.id, [old]))[0]
    try:
        if ctx:  # ИП: в ветку выбранного заказа или в общий чат организации
            o = await chat.check_order(db, -1, body.order_id, org_id=ctx.org.id)
            oid = o.id if o else None
            target = o.customer_id if o else ctx.org.owner_customer_id
            m = chat.add(db, tenant.id, target, "staff", body.text, staff=staff, order_id=oid, org_id=ctx.org.id,
                         attachments=clean_attachments(body.attachments, tenant_id=tenant.id, folder=f"c{c.id}"))
            await db.flush()
            await db.execute(update(OrderMessage).where(await _staff_cond(db, ctx, oid), OrderMessage.author == "customer",
                                                        OrderMessage.read_at.is_(None))
                             .values(read_at=utcnow()).execution_options(synchronize_session=False))
        else:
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
    await events.publish(tenant.id, m.customer_id, oid or 0, "message", cid=c.id, org=ctx.org.id if ctx else None)
    await _notify(m.id, oid)
    return res


@router.patch("/messages/{mid}")
async def retag(mid: int, body: TagIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Перепривязать сообщение к другому заказу клиента или снять метку (в ИП — перенести в другую ветку / общий чат)."""
    m = await db.get(OrderMessage, mid)
    if not m or m.tenant_id != tenant.id or m.author == "system":
        raise HTTPException(404, "Сообщение не найдено")
    c = await _customer(db, tenant, staff, m.customer_id)
    o = await chat.check_order(db, c.id, body.order_id, org_id=m.org_id)
    old = m.order_id
    m.order_id = o.id if o else None
    res = (await chat.render(db, tenant.id, [m]))[0]
    await db.commit()
    await events.publish(tenant.id, c.id, m.order_id or old or 0, "message", cid=c.id, org=m.org_id)
    return res


class ChatModeIn(BaseModel):
    in_common: bool


@router.patch("/orders/{oid}/mode")
async def order_chat_mode(oid: int, body: ChatModeIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Ветка заказа ИП «показывать в общем чате ИП» (по умолчанию выкл)."""
    from app.orders.admin import _order

    o = await _order(db, tenant, oid, lock=True, staff=staff)
    if not o.org_id:
        raise HTTPException(422, "Это заказ клиента без ИП — у него нет отдельной ветки")
    o.chat_in_common = body.in_common
    await db.commit()
    await events.publish(tenant.id, o.customer_id, o.id, "message")
    return {"id": o.id, "chat_in_common": o.chat_in_common}


@router.post("/{cid}/photos", dependencies=[rate_limit("photo", 60, 600)])
async def photo(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff, file: UploadFile = File(...)):
    c = await _customer(db, tenant, staff, cid)
    return await _photo(file, tenant.id, f"c{c.id}")


# ---------------- Клиент ----------------

async def _client_threads(db, customer: Customer, ctx: orgs.Ctx) -> dict:
    """Что видит человек ИП в чате: общий чат и ветки видимых ему заказов (свои адреса или все)."""
    un = await orgs.unread_by_thread(db, customer.id, ctx)
    orders = list((await db.execute(select(Order).where(orgs.order_cond(customer.id, ctx))
                                    .order_by(Order.id.desc()).limit(100))).scalars())
    pts = {p.id: p for p in (await db.execute(select(CustomerPoint).where(CustomerPoint.org_id == ctx.org.id))).scalars()}
    who = dict((await db.execute(select(Customer.id, Customer.name).where(
        Customer.id.in_({o.customer_id for o in orders} or {0})))).all())
    return {"id": ctx.org.id, "name": ctx.org.name, "role": ctx.member.role, "full": ctx.full,
            "common": {"unread": un.get(0, 0)},
            "threads": [{**_order_brief(o), "point": orgs.point_brief(pts.get(o.point_id)), "mine": o.customer_id == customer.id,
                         "person": who.get(o.customer_id), "in_common": o.chat_in_common,
                         "can_toggle": orgs.can_toggle_common(ctx, o), "archived": o.status in CLOSED,
                         "unread": un.get(o.id, 0)} for o in orders]}


async def _client_cond(db, customer: Customer, ctx: orgs.Ctx, thread: int):
    if thread:
        await orgs.visible_order(db, customer, thread)  # чужой адрес — 404
    return orgs.thread_cond(customer.id, ctx, thread)


@me.get("")
async def my_chat(db: DB, customer: CurrentCustomer, before: int = Query(0, ge=0), after: int = Query(0, ge=0),
                  thread: int = Query(0, ge=0)):
    ctx = await orgs.ctx_of(db, customer.id)
    mgr = await db.get(StaffUser, customer.manager_id) if customer.manager_id else None
    manager = (mgr.name or "Менеджер") if mgr and mgr.is_active else None
    if ctx:
        cond = await _client_cond(db, customer, ctx, thread)
        rows, more = await chat.page(db, customer.id, before, after, cond=cond)
        if await orgs.mark_seen(db, ctx, rows):
            await db.commit()
            await events.publish(customer.tenant_id, None, thread, "read", cid=customer.id)
        act = list((await db.execute(select(Order).where(orgs.order_cond(customer.id, ctx), Order.status.in_(chat.ACTIVE))
                                     .order_by(Order.id.desc()))).scalars())
        return {"items": await chat.render(db, customer.tenant_id, rows), "more": more, "thread": thread,
                "active": [_order_brief(o) for o in act], "manager": manager,
                "org": await _client_threads(db, customer, ctx)}
    if await chat.mark_read(db, customer.id, "customer"):
        await db.commit()
        await events.publish(customer.tenant_id, None, 0, "read", cid=customer.id)
    rows, more = await chat.page(db, customer.id, before, after)
    act = (await chat.active_orders(db, [customer.id])).get(customer.id, [])
    return {"items": await chat.render(db, customer.tenant_id, rows), "more": more,
            "active": [_order_brief(o) for o in act], "manager": manager}


@me.get("/unread")
async def my_unread(db: DB, customer: CurrentCustomer):
    ctx = await orgs.ctx_of(db, customer.id)
    if ctx:
        return {"unread": await orgs.unread_total(db, customer.id, ctx)}
    return {"unread": await chat.unread_for_customer(db, customer.id)}


@me.post("", status_code=201, dependencies=[rate_limit("chat", 30, 60)])
async def my_send(body: SendIn, db: DB, customer: CurrentCustomer, idem_key: idem.IdemKey = None):
    scope = f"msg:c{customer.id}"
    # повтор после обрыва — отдаём уже сохранённое сообщение
    if (prev := await idem.begin(scope, idem_key)) and (old := await db.get(OrderMessage, prev)) and old.customer_id == customer.id:
        return (await chat.render(db, customer.tenant_id, [old]))[0]
    ctx = await orgs.ctx_of(db, customer.id)
    try:
        if ctx:  # ИП: в ветку видимого заказа или в общий чат организации
            o = (await orgs.visible_order(db, customer, body.order_id))[0] if body.order_id else None
            oid = o.id if o else None
            m = chat.add(db, customer.tenant_id, customer.id, "customer", body.text, order_id=oid, org_id=ctx.org.id,
                         attachments=clean_attachments(body.attachments, tenant_id=customer.tenant_id, folder=f"c{customer.id}"))
            await db.flush()
            await orgs.mark_seen(db, ctx, [m])
        else:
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
    await events.publish(customer.tenant_id, customer.id, oid or 0, "message", cid=customer.id, org=ctx.org.id if ctx else None)
    await _notify(m.id, oid)
    return res


@me.post("/photos", dependencies=[rate_limit("photo", 30, 600)])
async def my_photo(customer: CurrentCustomer, file: UploadFile = File(...)):
    return await _photo(file, customer.tenant_id, f"c{customer.id}")
