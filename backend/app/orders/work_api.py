"""Админка: позиции заказа (наличие, замены), чат с клиентом, список для закупки, события в реальном времени."""
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.core import idem
from app.core.audit import audit
from app.core.deps import DB, CurrentStaff, CurrentTenant, SalesStaff
from app.models import Order, OrderItem, OrderMessage, Product, SupplyMark
from app.models.orders import ITEM_PROBLEMS, ITEM_STATUSES
from app.orders import events, items, service, team
from app.orders.admin import _order, _order_detail, _staff_names
from app.orders.router import notify

router = APIRouter(prefix="/api/admin", tags=["admin-order-work"])


async def _after(db, o: Order, kind: str, notify_kind: str | None = None) -> None:
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, kind)
    if notify_kind:
        await notify(o.id, notify_kind)


async def _detail(db, tenant, o: Order, staff) -> dict:
    d = await _order_detail(db, tenant, o)
    if not team.has(staff, "orders"):  # без доступа к клиентам (закупка) — без контактов клиента
        d["contact"], d["customer"], d["telegram"], d["notifications"], d["max"] = {}, None, None, [], None
    return d


class MarkIn(BaseModel):
    status: str = Field(pattern="^(ok|check|missing|quality|missort)$")
    note: str | None = Field(default=None, max_length=500)


@router.put("/orders/{oid}/items/{iid}/status")
async def mark_item(oid: int, iid: int, body: MarkIn, request: Request, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Отметка наличия: «не приехал», «брак», «пересорт», «уточняется» — закупка и менеджер."""
    if not team.has(staff, "items"):
        raise HTTPException(403, "Недостаточно прав")
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    it = items.find_item(o, iid)
    if (it.status, it.status_note) == (body.status, (body.note or "").strip() or None):
        return await _detail(db, tenant, o, staff)  # повторное нажатие: без второго уведомления клиенту и в чат
    items.mark(db, o, it, body.status, body.note, staff, tenant)
    await audit(db, tenant.id, staff.id, "order.item_status", "order", o.id, {"item": iid, "status": body.status}, request)
    await _after(db, o, "items", f"item:{iid}:{body.status}:{int(service.utcnow().timestamp())}")
    return await _detail(db, tenant, o, staff)


class WhMarkIn(BaseModel):
    action: str = Field(pattern="^(publish|dismiss)$")
    reduce: bool = False  # для «взял меньше»: уменьшить количество до wh_qty (иначе — как раньше: «не приехал» с полным количеством)


@router.post("/orders/{oid}/items/{iid}/wh-mark")
async def confirm_wh_mark(oid: int, iid: int, body: WhMarkIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Отметка кладовщика: «Сообщить клиенту» — становится отметкой позиции (её видит клиент), «Не проблема» — снимается."""
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    it = items.find_item(o, iid)
    if not it.wh_mark:
        raise HTTPException(409, "Отметки склада по этой позиции уже нет")
    if body.action == "publish":
        status = {"short": "missing", "missing": "missing", "quality": "quality", "missort": "missort"}[it.wh_mark]
        note = it.wh_note or ""
        reduced = False
        if it.wh_mark == "short":
            note = f"в наличии {it.wh_qty or 0} из {it.qty} уп." + (f" — {note}" if note else "")
            if body.reduce and (it.wh_qty or 0) > 0:
                # «Уменьшить до N»: позицию везём в количестве N — она остаётся в заказе (не «не приехал»),
                # сумма пересчитывается, клиенту — системное сообщение об изменении количества
                items._editable(o)
                was, it.qty = it.qty, it.wh_qty
                if it.picked is not None and it.picked > it.qty:
                    it.picked = it.qty
                service.recalc(o)
                o.updated_at = service.utcnow()
                items.system_message(db, o, f"«{it.title}»: в наличии {it.qty} из {was} уп. — количество уменьшено до {it.qty} уп."
                                     + (f" ({it.wh_note})" if it.wh_note else ""), staff)
                reduced, status = True, "reduced"
            elif body.reduce:
                it.qty = 0  # в наличии нет ничего — «не приехал», позиция выпадает из суммы
        if not reduced:
            items.mark(db, o, it, status, note or None, staff, tenant)
        await audit(db, tenant.id, staff.id, "order.wh_mark_publish", "order", o.id,
                    {"item": iid, "mark": it.wh_mark, "reduce": body.reduce}, request)
        it.wh_mark, it.wh_note, it.wh_qty = None, None, None
        await _after(db, o, "items", f"item:{iid}:{status}:{int(service.utcnow().timestamp())}")
    else:
        if it.wh_mark == "missing" and not it.picked:
            it.picked = None
        await audit(db, tenant.id, staff.id, "order.wh_mark_dismiss", "order", o.id, {"item": iid, "mark": it.wh_mark}, request)
        it.wh_mark, it.wh_note, it.wh_qty = None, None, None
        await _after(db, o, "items")
    return await _detail(db, tenant, o, staff)


class ReplaceIn(BaseModel):
    product_id: int
    qty: int = Field(ge=1, le=service.MAX_QTY)
    note: str | None = Field(default=None, max_length=500)


@router.post("/orders/{oid}/items/{iid}/replacement")
async def propose_replacement(oid: int, iid: int, body: ReplaceIn, request: Request, db: DB, tenant: CurrentTenant,
                              staff: SalesStaff):
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    it = items.find_item(o, iid)
    await items.propose(db, tenant, o, it, body.product_id, body.qty, body.note, staff)
    await audit(db, tenant.id, staff.id, "order.item_replace", "order", o.id, {"item": iid, "product": body.product_id}, request)
    await _after(db, o, "items", f"item:{iid}:replace:{int(service.utcnow().timestamp())}")
    return await _detail(db, tenant, o, staff)


class NoteIn(BaseModel):
    note: str | None = Field(default=None, max_length=500)


@router.post("/orders/{oid}/items/{iid}/remove")
async def remove_item(oid: int, iid: int, body: NoteIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    it = items.find_item(o, iid)
    if sum(1 for x in o.items if x.status != "removed") <= 1 and it.status != "removed":
        raise HTTPException(409, "Это последняя позиция — лучше отменить заказ целиком")
    items.remove(db, o, it, body.note, staff)
    await audit(db, tenant.id, staff.id, "order.item_remove", "order", o.id, {"item": iid}, request)
    await _after(db, o, "items", f"item:{iid}:removed:{int(service.utcnow().timestamp())}")
    return await _detail(db, tenant, o, staff)


@router.post("/orders/{oid}/items/{iid}/restore")
async def restore_item(oid: int, iid: int, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    items.restore(db, o, items.find_item(o, iid), staff)
    await audit(db, tenant.id, staff.id, "order.item_restore", "order", o.id, {"item": iid}, request)
    await _after(db, o, "items")
    return await _detail(db, tenant, o, staff)


# ---------------- Чат ----------------

@router.get("/orders/{oid}/messages")
async def order_messages(oid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff, after: int = Query(0, ge=0)):
    o = await _order(db, tenant, oid, staff=staff)
    if await items.mark_read(db, o.id, "staff"):
        await db.commit()
        await events.publish(o.tenant_id, o.customer_id, o.id, "read")
    names = await _staff_names(db, tenant)
    rows = await items.messages(db, o.id, after)
    from app.chats.service import people_names

    people = await people_names(db, rows)
    return {"items": [items.message_out(m, names, people) for m in rows]}


class MessageIn(BaseModel):
    text: str = Field(default="", max_length=items.MAX_MESSAGE)
    attachments: list[dict] = Field(default_factory=list, max_length=6)


@router.post("/orders/{oid}/messages", status_code=201)
async def send_message(oid: int, body: MessageIn, db: DB, tenant: CurrentTenant, staff: SalesStaff,
                       idem_key: idem.IdemKey = None):
    o = await _order(db, tenant, oid, staff=staff)
    from app.orders.feedback import clean_attachments

    scope = f"msg:s{staff.id}"
    # повтор после обрыва — отдаём уже сохранённое сообщение
    if (prev := await idem.begin(scope, idem_key)) and (old := await db.get(OrderMessage, prev)) and old.order_id == o.id:
        return items.message_out(old, await _staff_names(db, tenant))
    try:
        m = items.add_message(db, o, "staff", body.text, staff, attachments=clean_attachments(body.attachments, o))
        await items.mark_read(db, o.id, "staff")
        await db.flush()
        mid = m.id
        await db.commit()
    except BaseException:
        await idem.fail(scope, idem_key)
        raise
    await idem.done(scope, idem_key, mid)
    await _after(db, o, "message", f"chat:{mid}")
    return items.message_out(m, await _staff_names(db, tenant))


# ---------------- Закупка: что собрать по активным заказам ----------------

@router.get("/supply")
async def supply(db: DB, tenant: CurrentTenant, staff: CurrentStaff, only_problems: bool = False):
    """Позиции активных заказов, сгруппированные по товару, — без контактов клиентов."""
    if not team.has(staff, "supply"):
        raise HTTPException(403, "Недостаточно прав")
    q = (select(OrderItem, Order).join(Order, Order.id == OrderItem.order_id)
         .where(Order.tenant_id == tenant.id, Order.status.in_(list(service.ACTIVE)), *team.order_scope(staff))
         .order_by(OrderItem.title, Order.number))
    groups: dict[str, dict] = {}
    for it, o in (await db.execute(q)).all():
        if only_problems and it.status in ("ok", "replaced"):
            continue
        g = groups.setdefault(f"{it.product_id or it.title}", {
            "product_id": it.product_id, "title": it.title, "pack_qty": it.pack_qty, "image": service.media_url(it.image_key),
            "qty": 0, "lines": []})
        if it.status != "removed":
            g["qty"] += it.qty
        g["lines"].append({"order_id": o.id, "number": o.number, "item_id": it.id, "qty": it.qty, "status": it.status,
                           "status_label": ITEM_STATUSES.get(it.status, it.status), "status_note": it.status_note,
                           "desired_date": o.desired_date, "order_status": o.status})
    rows = sorted(groups.values(), key=lambda g: (-sum(1 for l in g["lines"] if l["status"] not in ("ok", "replaced")), g["title"]))
    return {"items": rows, "marks": await _marks(db, tenant), "statuses": {k: v for k, v in ITEM_STATUSES.items()}}


async def _marks(db, tenant) -> list[dict]:
    names = await _staff_names(db, tenant)
    q = (select(SupplyMark, Product).join(Product, Product.id == SupplyMark.product_id)
         .where(SupplyMark.tenant_id == tenant.id).order_by(SupplyMark.created_at.desc()))
    return [{"product_id": p.id, "title": p.title, "pack_qty": p.pack_qty, "image": service.media_url(service._image_key(p)),
             "in_price": p.is_active and not p.hidden, "status": m.status, "status_label": ITEM_STATUSES[m.status],
             "note": m.note, "by": names.get(m.staff_user_id), "at": m.created_at}
            for m, p in (await db.execute(q)).all()]


def _supply_staff(staff) -> None:
    if not (team.has(staff, "items") and team.has(staff, "supply")):
        raise HTTPException(403, "Недостаточно прав")


async def _active_lines(db, tenant, staff, product_id: int) -> list[tuple[OrderItem, Order]]:
    q = (select(OrderItem, Order).join(Order, Order.id == OrderItem.order_id)
         .where(Order.tenant_id == tenant.id, Order.status.in_(list(service.ACTIVE)), OrderItem.product_id == product_id,
                *team.order_scope(staff))
         .order_by(Order.id).with_for_update(of=Order))
    return list((await db.execute(q)).all())


class ProductMarkIn(BaseModel):
    status: str = Field(pattern="^(check|missing|quality|missort)$")
    note: str | None = Field(default=None, max_length=500)
    orders: bool = True  # отметить и позиции в активных заказах


@router.put("/supply/marks/{pid}")
async def mark_product(pid: int, body: ProductMarkIn, request: Request, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Отметка на товар целиком — без заказа. Новые заказы с ним получают отметку сразу."""
    _supply_staff(staff)
    p = await db.get(Product, pid)
    if not p or p.tenant_id != tenant.id:
        raise HTTPException(404, "Товар не найден")
    note = (body.note or "").strip() or None
    m = (await db.execute(select(SupplyMark).where(SupplyMark.tenant_id == tenant.id, SupplyMark.product_id == pid))).scalar_one_or_none()
    if not m:
        m = SupplyMark(tenant_id=tenant.id, product_id=pid)
        db.add(m)
    m.status, m.note, m.staff_user_id, m.created_at = body.status, note, staff.id, service.utcnow()
    touched: list[tuple[Order, int]] = []
    if body.orders:
        for it, o in await _active_lines(db, tenant, staff, pid):
            if it.status in ("ok", *ITEM_PROBLEMS) and (it.status, it.status_note) != (body.status, note):
                items.mark(db, o, it, body.status, note, staff, tenant)
                touched.append((o, it.id))
    await audit(db, tenant.id, staff.id, "supply.mark", "product", pid, {"status": body.status, "orders": len(touched)}, request)
    await db.commit()
    await _announce(touched, body.status)
    return {"marks": await _marks(db, tenant), "orders": len(touched)}


@router.delete("/supply/marks/{pid}")
async def unmark_product(pid: int, request: Request, db: DB, tenant: CurrentTenant, staff: CurrentStaff, orders: bool = True):
    """«Нашлось»: снимает отметку с товара и (по умолчанию) возвращает позиции активных заказов «в заказе»."""
    _supply_staff(staff)
    await db.execute(delete(SupplyMark).where(SupplyMark.tenant_id == tenant.id, SupplyMark.product_id == pid))
    touched: list[tuple[Order, int]] = []
    if orders:
        for it, o in await _active_lines(db, tenant, staff, pid):
            if it.status in ITEM_PROBLEMS:
                items.mark(db, o, it, "ok", None, staff, tenant)
                touched.append((o, it.id))
    await audit(db, tenant.id, staff.id, "supply.unmark", "product", pid, {"orders": len(touched)}, request)
    await db.commit()
    await _announce(touched, "ok")
    return {"marks": await _marks(db, tenant), "orders": len(touched)}


async def _announce(touched: list[tuple[Order, int]], status: str) -> None:
    ts = int(service.utcnow().timestamp())
    for o, iid in touched:
        await events.publish(o.tenant_id, o.customer_id, o.id, "items")
        if status != "ok":
            await notify(o.id, f"item:{iid}:{status}:{ts}")


# ---------------- События ----------------

@router.get("/events")
async def admin_events(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Поток событий магазина: страница заказа и список обновляются без перезагрузки."""
    tid = tenant.id
    await db.close()  # соединение с БД не держим, пока открыт поток
    return events.stream(f"ev:t:{tid}")
