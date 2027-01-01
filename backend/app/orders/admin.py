"""Админка: заказы, клиенты (CRM), сводка."""
import io
import logging
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel, Field
from sqlalchemy import Date, and_, cast, delete, func, or_, select

from app.chats import avatars
from app.core.audit import audit
from app.core.deps import DB, ApproveStaff, CurrentStaff, CurrentTenant, DeleteStaff, SalesStaff, StaffAdmin
from app.customers.phone import normalize_phone
from app.models import (
    AuthIdentity, Customer, CustomerNote, NotificationLog, Order, OrderItem, OrderMessage, OrderNote, OrderStatusHistory,
    PriceVersion, Session, StaffUser,
)
from app.models.orders import ORDER_STATUSES
from app.orders import events, items as order_items, service, team
from app.orders.router import notify

router = APIRouter(prefix="/api/admin", tags=["admin-orders"])
TZ = ZoneInfo("Europe/Moscow")


def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=TZ)


# ---------------- Заказы ----------------

def _order_filters(tenant_id: int, status: list[str], q: str | None, date_from: date | None, date_to: date | None,
                   customer_id: int | None, staff: StaffUser | None = None, mine: bool = False,
                   manager_id: int | None = None, unassigned: bool = False):
    conds = [Order.tenant_id == tenant_id]
    if staff:
        conds += team.order_scope(staff) + team.manager_filter_for(staff, mine, manager_id, unassigned)[0]
    if status:
        conds.append(Order.status.in_(status))
    if customer_id:
        conds.append(Order.customer_id == customer_id)
    if date_from:
        conds.append(Order.created_at >= _day_start(date_from))
    if date_to:
        conds.append(Order.created_at < _day_start(date_to + timedelta(days=1)))
    if q:
        q = q.strip()
        digits = "".join(ch for ch in q if ch.isdigit())
        if len(digits) == 11 and digits[0] == "8":
            digits = "7" + digits[1:]
        ors = [
            Order.contact["name"].astext.ilike(f"%{q}%"),
            Order.contact["company"].astext.ilike(f"%{q}%"),
            Order.comment.ilike(f"%{q}%"),
            Order.id.in_(select(OrderItem.order_id).where(OrderItem.title.ilike(f"%{q}%"))),
        ]
        if digits:
            if len(digits) <= 7:
                ors.append(Order.number == int(digits))
            if len(digits) >= 4:
                ors.append(Order.contact["phone"].astext.like(f"%{digits}%"))
        conds.append(or_(*ors))
    return conds


@router.get("/orders")
async def list_orders(
    db: DB, tenant: CurrentTenant, staff: SalesStaff,
    status: list[str] = Query(default=[]), q: str | None = Query(None, max_length=100),
    date_from: date | None = None, date_to: date | None = None, customer_id: int | None = None,
    mine: bool = False, manager_id: int | None = None, unassigned: bool = False, claim: bool = False,
    kind: str | None = Query(None, pattern="^(order|preorder)$"),
    limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
):
    conds = _order_filters(tenant.id, status, q, date_from, date_to, customer_id, staff, mine, manager_id, unassigned)
    if claim:
        conds.append(Order.claim_status == "open")
    if kind:
        conds.append(Order.kind == kind)
    total, amount = (await db.execute(select(func.count(), func.coalesce(func.sum(Order.total), 0)).where(*conds))).one()
    rows = (await db.execute(select(Order).where(*conds).order_by(Order.id.desc()).limit(limit).offset(offset))).scalars().all()
    tg = await service.telegram_of(db, list({o.customer_id for o in rows}))
    mgr = await _staff_names(db, tenant)
    unread = await order_items.unread(db, [o.id for o in rows], "staff")
    from app.orders import changes

    asks = await changes.pending_ids(db, [o.id for o in rows])
    counts = dict((await db.execute(select(Order.status, func.count()).where(Order.tenant_id == tenant.id, *team.order_scope(staff))
                                    .group_by(Order.status))).all())
    return {
        "items": [{**service.order_out(o, telegram=tg.get(o.customer_id)), "manager": mgr.get(o.manager_id),
                   "unread": unread.get(o.id, 0), "change_request": o.id in asks} for o in rows],
        "total": total, "amount": float(amount),
        "counts": {k: counts.get(k, 0) for k in ORDER_STATUSES},
        "claims": await db.scalar(select(func.count()).where(Order.tenant_id == tenant.id, Order.claim_status == "open",
                                                             *team.order_scope(staff))),
        "statuses": ORDER_STATUSES, "transitions": {k: sorted(v) for k, v in service.TRANSITIONS.items()},
    }


async def _staff_names(db, tenant) -> dict[int, str]:
    return {s.id: s.name or s.email for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars()}


async def _order(db, tenant, oid: int, lock: bool = False, staff: StaffUser | None = None) -> Order:
    q = select(Order).where(Order.id == oid, Order.tenant_id == tenant.id)
    if lock:
        q = q.with_for_update()
    o = (await db.execute(q)).scalar_one_or_none()
    if not o or (staff and not team.can_see_order(staff, o)):
        raise HTTPException(404, "Заказ не найден")
    return o


async def _order_detail(db, tenant, o: Order) -> dict:
    await db.refresh(o)
    c = await db.get(Customer, o.customer_id)
    tg = (await service.telegram_of(db, [o.customer_id])).get(o.customer_id)
    hist, notes = await service.history_out(db, o.id)
    d = service.order_out(o, telegram=tg)
    stats = (await db.execute(select(func.count(), func.coalesce(func.sum(Order.total), 0)).where(
        Order.customer_id == o.customer_id, Order.status != "cancelled"))).one()
    d["customer"] = {"id": c.id, "name": c.name, "phone": c.phone, "email": c.email, "company": c.company,
                     "orders": stats[0], "spent": float(stats[1]),
                     "avatar": (await avatars.urls(db, [c.id])).get(c.id)} if c else None
    d["history"], d["notes"] = hist, notes
    # Склад — только для сотрудников: кто собирает, что взято, отметки кладовщика на подтверждение
    from app.models.orders import WH_MARKS
    wh_by = await db.get(StaffUser, o.wh_by) if o.wh_by else None
    d["warehouse"] = {"state": o.wh_state, "by": (wh_by.name or wh_by.email) if wh_by else None,
                      "started_at": o.wh_started_at, "done_at": o.wh_done_at}
    by_id = {it.id: it for it in o.items}
    for x in d.get("items") or []:
        it = by_id.get(x["id"])
        if it:
            x.update(picked=it.picked, wh_mark=it.wh_mark, wh_mark_label=WH_MARKS.get(it.wh_mark or ""),
                     wh_note=it.wh_note, wh_qty=it.wh_qty)
    mx = (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == o.customer_id,
                                                      AuthIdentity.provider == "max"))).scalars().first()
    d["max"] = {"id": mx.provider_uid, "username": (mx.data or {}).get("username")} if mx else None
    d["notifications"] = [
        {"kind": n.kind, "status": n.status, "recipient": n.recipient, "at": n.sent_at or n.created_at, "error": n.error}
        for n in (await db.execute(select(NotificationLog).where(
            NotificationLog.tenant_id == tenant.id, NotificationLog.ref_id == o.id,
            NotificationLog.kind.like("order%")).order_by(NotificationLog.id))).scalars()
    ]
    d["unread"] = (await order_items.unread(db, [o.id], "staff")).get(o.id, 0)
    d["manager_id"] = o.manager_id
    d["manager"] = (await _staff_names(db, tenant)).get(o.manager_id)
    d["allowed"] = sorted(service.TRANSITIONS.get(o.status, set()))
    d["editable"] = o.status not in service.CLOSED
    d["org"] = await _order_org(db, o, c)
    from app.orders import changes

    d["change_request"] = await changes.staff_view(db, o)  # «Клиент просит: …» — применить / отклонить
    return d


async def _order_org(db, o: Order, c: Customer | None) -> dict | None:
    """Заказ ИП: организация, адрес, человек на адресе; ветка чата «в общем чате» или отдельно."""
    if not o.org_id:
        return None
    from app.customers import orgs
    from app.models import CustomerOrg, CustomerPoint

    org = await db.get(CustomerOrg, o.org_id)
    if not org:
        return None
    p = await db.get(CustomerPoint, o.point_id) if o.point_id else None
    return {"id": org.id, "name": org.name, "owner_id": org.owner_customer_id, "point": orgs.point_brief(p),
            "person": {"id": c.id, "name": c.name, "phone": c.phone} if c else None,
            "chat_in_common": o.chat_in_common}


@router.get("/orders/{oid}")
async def get_order(oid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    return await _order_detail(db, tenant, await _order(db, tenant, oid, staff=staff))


class StatusIn(BaseModel):
    status: str
    comment: str | None = Field(default=None, max_length=1000)
    force: bool = False  # перевести в обход сборки/ожидания клиента


def _busy_reason(o: Order) -> str | None:
    """Что мешает закрыть заказ (собрать/завершить): кладовщик ещё собирает или клиент не ответил по замене."""
    reasons = []
    if o.wh_state == "picking":
        reasons.append("кладовщик ещё собирает заказ")
    if order_items.pending_decisions(o):
        reasons.append("клиент ещё не ответил на предложение замены")
    if not reasons:
        return None
    return "Заказ ещё в работе: " + " и ".join(reasons)


@router.post("/orders/{oid}/status")
async def change_status(oid: int, body: StatusIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    prev = o.status
    busy = None
    if body.status in ("assembled", "done"):
        busy = _busy_reason(o)
        if busy and not body.force:
            raise HTTPException(409, {"code": "order_busy", "message": busy})
    comment = body.comment
    if busy and body.force:
        comment = f"{comment}. " if comment else ""
        comment += f"Статус поставлен в обход: {busy}"
    changed = await service.set_status(db, o, body.status, staff=staff, source="admin", comment=comment)
    if changed:
        if busy and body.force:
            order_items.system_message(db, o, f"Статус «{ORDER_STATUSES[body.status]}» поставлен в обход: {busy}", staff)
        await audit(db, tenant.id, staff.id, "order.status", "order", o.id, {"from": prev, "to": body.status}, request)
    await db.commit()
    if changed:
        await notify(o.id, "status")
    return await _order_detail(db, tenant, o)


class OrderPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    company: str | None = Field(default=None, max_length=200)
    comment: str | None = Field(default=None, max_length=2000)
    desired_date: date | None = None
    clear_desired_date: bool = False


@router.patch("/orders/{oid}")
async def patch_order(oid: int, body: OrderPatch, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    if o.status in service.CLOSED:
        raise HTTPException(409, "Закрытый заказ не редактируется — сначала верните его в работу")
    contact = dict(o.contact or {})
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(422, "Имя не может быть пустым")
        contact["name"] = body.name.strip()
    if body.phone is not None:
        phone = normalize_phone(body.phone)
        if not phone:  # иначе телефон в заказе молча пропал бы
            raise HTTPException(422, "Проверьте номер телефона")
        contact["phone"] = phone
    if body.company is not None:
        contact["company"] = body.company.strip() or None
    o.contact = contact
    if body.comment is not None:
        o.comment = body.comment.strip() or None
    if body.clear_desired_date:
        o.desired_date = None
    elif body.desired_date is not None:
        o.desired_date = body.desired_date
    await audit(db, tenant.id, staff.id, "order.edit", "order", o.id, body.model_dump(exclude_none=True, mode="json"), request)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "order")
    return await _order_detail(db, tenant, o)


class ItemEdit(BaseModel):
    id: int | None = None  # строка заказа; None — новая позиция из текущего прайса
    product_id: int | None = None
    qty: int = Field(ge=1, le=service.MAX_QTY)
    unit_price: Decimal | None = Field(default=None, ge=0, le=Decimal("10000000"))


class ItemsIn(BaseModel):
    items: list[ItemEdit] = Field(min_length=1, max_length=service.MAX_LINES)
    comment: str | None = Field(default=None, max_length=500)


@router.put("/orders/{oid}/items")
async def edit_items(oid: int, body: ItemsIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Редактирование состава: количество, цена строки (скидка), удаление, добавление из текущего прайса."""
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    if o.status in service.CLOSED:
        raise HTTPException(409, "Закрытый заказ не редактируется — сначала верните его в работу")
    by_id = {it.id: it for it in o.items}
    before = {it.id: (it.title, it.qty, float(it.unit_price)) for it in o.items}
    keep: list[OrderItem] = []
    new_wanted: list[tuple[int, int, Decimal | None]] = []
    seen: set[int] = set()
    for e in body.items:
        if e.id is not None:
            it = by_id.get(e.id)
            if not it:
                raise HTTPException(422, "Позиция заказа не найдена")
            if e.id in seen:  # одна строка дважды — иначе сумма заказа посчитала бы её два раза
                raise HTTPException(422, "Позиция указана дважды")
            seen.add(e.id)
            it.qty = e.qty
            if e.unit_price is not None:
                it.unit_price = service.q2(e.unit_price)
            keep.append(it)
        elif e.product_id is not None:
            new_wanted.append((e.product_id, e.qty, e.unit_price))
        else:
            raise HTTPException(422, "Укажите позицию")
    if new_wanted:
        fn = service.preorder_lines if o.kind == "preorder" else service.price_lines
        lines, missing = await fn(db, tenant, [(p, q) for p, q, _ in new_wanted])
        if missing:
            raise HTTPException(409, "Часть добавляемых товаров отсутствует в каталоге" if o.kind == "preorder"
                                else "Часть добавляемых товаров отсутствует в актуальном прайсе")
        price_override = {p: up for p, _, up in new_wanted}
        # убранную позицию не «доливаем» (её нет в сумме) — тот же товар добавится отдельной строкой
        existing_pids = {it.product_id: it for it in keep if it.product_id and it.status != "removed"}
        for l in lines:
            up = price_override.get(l.product.id)
            if l.product.id in existing_pids:  # тот же товар уже в заказе — просто увеличиваем количество
                existing_pids[l.product.id].qty = min(service.MAX_QTY, existing_pids[l.product.id].qty + l.qty)
                continue
            keep.append(OrderItem(product_id=l.product.id, title=l.product.title, pack_qty=l.pi.pack_qty,
                                  price_unit=l.pi.price_unit, unit_price=service.q2(up) if up is not None else l.unit_price,
                                  qty=l.qty, line_total=l.total, image_key=service._image_key(l.product)))
    o.items = keep
    old_total = float(o.total)
    service.recalc(o)
    from app.orders.warehouse import resync

    resync(o)
    o.updated_at = service.utcnow()
    db.add(OrderStatusHistory(order_id=o.id, from_status=o.status, to_status=o.status, staff_user_id=staff.id,
                              source="admin", comment=body.comment or f"Изменён состав: {old_total:.2f} → {float(o.total):.2f} ₽"))
    await audit(db, tenant.id, staff.id, "order.items", "order", o.id,
                {"before": before, "after": [(it.title, it.qty, float(it.unit_price)) for it in keep]}, request)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "items")
    return await _order_detail(db, tenant, o)


class DiscountIn(BaseModel):
    discount_pct: Decimal = Field(ge=0, le=90)
    for_customer: bool = False  # заодно сделать скидкой клиента (на будущие заказы)


@router.put("/orders/{oid}/discount")
async def set_order_discount(oid: int, body: DiscountIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Скидка на заказ (%), не выше потолка магазина. Сумма пересчитывается, клиент видит её в заказе."""
    o = await _order(db, tenant, oid, lock=True, staff=staff)
    if o.status in service.CLOSED:
        raise HTTPException(409, "Закрытый заказ не редактируется — сначала верните его в работу")
    d = service.clamp_discount(tenant, body.discount_pct)
    if d != body.discount_pct:
        raise HTTPException(422, f"Скидка — не больше {service.max_discount(tenant):g}%")
    old = float(o.discount_pct or 0)
    o.discount_pct = d
    service.recalc(o)
    o.updated_at = service.utcnow()
    if body.for_customer:
        c = await db.get(Customer, o.customer_id)
        c.discount_pct = d
    db.add(OrderStatusHistory(order_id=o.id, from_status=o.status, to_status=o.status, staff_user_id=staff.id,
                              source="admin", comment=f"Скидка {old:g}% → {float(d):g}%"))
    await audit(db, tenant.id, staff.id, "order.discount", "order", o.id, {"from": old, "to": float(d)}, request)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "items")
    return await _order_detail(db, tenant, o)


class NoteIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)


@router.post("/orders/{oid}/notes")
async def add_order_note(oid: int, body: NoteIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    o = await _order(db, tenant, oid, staff=staff)
    db.add(OrderNote(order_id=o.id, staff_user_id=staff.id, text=body.text.strip()))
    await db.commit()
    return await _order_detail(db, tenant, o)


@router.post("/orders/{oid}/notify")
async def resend_notification(oid: int, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Повторная отправка уведомления о заказе в Telegram (новый ключ защиты от дублей)."""
    o = await _order(db, tenant, oid, staff=staff)
    await audit(db, tenant.id, staff.id, "order.notify", "order", o.id, None, request)
    await db.commit()
    await notify(o.id, f"resend:{int(service.utcnow().timestamp())}")
    return {"ok": True}


@router.get("/orders-export.xlsx")
async def export_orders(
    db: DB, tenant: CurrentTenant, staff: SalesStaff,
    status: list[str] = Query(default=[]), q: str | None = Query(None, max_length=100),
    date_from: date | None = None, date_to: date | None = None, customer_id: int | None = None,
    mine: bool = False, manager_id: int | None = None, unassigned: bool = False,
):
    conds = _order_filters(tenant.id, status, q, date_from, date_to, customer_id, staff, mine, manager_id, unassigned)
    orders = (await db.execute(select(Order).where(*conds).order_by(Order.id.desc()).limit(5000))).scalars().all()
    tg = await service.telegram_of(db, list({o.customer_id for o in orders}))

    wb = Workbook()
    ws = wb.active
    ws.title = "Заказы"
    head = ["№", "Дата", "Статус", "Клиент", "Телефон", "Компания", "Telegram", "Позиций", "Сумма, ₽",
            "Желаемая дата", "Комментарий"]
    ws2 = wb.create_sheet("Позиции")
    head2 = ["№ заказа", "Дата", "Клиент", "Товар", "В упаковке", "Кол-во", "Цена, ₽", "Сумма, ₽"]
    for sheet, h in ((ws, head), (ws2, head2)):
        sheet.append(h)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="6B1D33")
            cell.alignment = Alignment(vertical="center")
        sheet.freeze_panes = "A2"

    def tgs(cid):
        t = tg.get(cid)
        return ("@" + t["username"]) if t and t.get("username") else (t["id"] if t else "")

    for o in orders:
        c = o.contact or {}
        created = o.created_at.astimezone(TZ).replace(tzinfo=None)
        ws.append([o.number, created, ORDER_STATUSES.get(o.status, o.status), c.get("name"), c.get("phone"),
                   c.get("company"), tgs(o.customer_id), len(o.items), float(o.total), o.desired_date, o.comment])
        for it in o.items:
            ws2.append([o.number, created, c.get("name"), it.title, it.pack_qty, it.qty, float(it.unit_price),
                        float(it.line_total)])
    for sheet, widths in ((ws, [8, 17, 20, 22, 16, 22, 16, 9, 12, 14, 40]), (ws2, [10, 17, 22, 44, 11, 8, 11, 12])):
        for i, w in enumerate(widths):
            sheet.column_dimensions[chr(65 + i)].width = w
        for row in sheet.iter_rows(min_row=2):
            row[1].number_format = "DD.MM.YYYY HH:MM"
    for row in ws.iter_rows(min_row=2):
        row[8].number_format = '#,##0.00'
        row[9].number_format = "DD.MM.YYYY"
    for row in ws2.iter_rows(min_row=2):
        row[6].number_format = row[7].number_format = '#,##0.00'

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"orders-{datetime.now(TZ):%Y-%m-%d}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------- Клиенты (CRM) ----------------

def _identities_out(ids: list[AuthIdentity]) -> dict:
    out: dict = {}
    for i in ids:
        if not i.verified_at and not i.secret_hash:
            continue
        d = i.data or {}
        out[i.provider] = {"id": i.provider_uid, "username": d.get("username"), "name": d.get("name"),
                           "since": i.created_at, "verified": bool(i.verified_at)}
    return out


@router.get("/customers")
async def list_customers(
    db: DB, tenant: CurrentTenant, staff: SalesStaff,
    q: str | None = Query(None, max_length=100),
    sort: str = Query("recent", pattern="^(recent|orders|spent|name|created)$"),
    mine: bool = False, manager_id: int | None = None, unassigned: bool = False,
    access: str | None = Query(None, pattern="^(approved|pending|rejected)$"),
    limit: int = Query(30, ge=1, le=100), offset: int = Query(0, ge=0),
):
    agg = (select(Order.customer_id.label("cid"), func.count().label("n"), func.sum(Order.total).label("spent"),
                  func.max(Order.created_at).label("last"))
           .where(Order.tenant_id == tenant.id, Order.status != "cancelled").group_by(Order.customer_id).subquery())
    # Аккаунты сотрудников (менеджеры, закупка и т. п.) — не клиенты: они в «Настройки → Пользователи»
    staff_accounts = select(StaffUser.customer_id).where(
        StaffUser.tenant_id == tenant.id, StaffUser.is_active, StaffUser.customer_id.is_not(None))
    conds = [Customer.tenant_id == tenant.id, Customer.id.not_in(staff_accounts), *team.customer_scope(staff),
             *team.manager_filter_for(staff, mine, manager_id, unassigned)[1]]
    pending = (await db.execute(select(func.count()).select_from(Customer).where(
        *conds, Customer.access == "pending"))).scalar()
    if access:
        conds.append(Customer.access == access)
    if q:
        q = q.strip()
        digits = "".join(ch for ch in q if ch.isdigit())
        if len(digits) == 11 and digits[0] == "8":
            digits = "7" + digits[1:]
        ors = [Customer.name.ilike(f"%{q}%"), Customer.company.ilike(f"%{q}%"), Customer.email.ilike(f"%{q}%"),
               Customer.id.in_(select(AuthIdentity.customer_id).where(
                   AuthIdentity.tenant_id == tenant.id,
                   or_(AuthIdentity.provider_uid == q.lstrip("@"),
                       AuthIdentity.data["username"].astext.ilike(f'%{q.lstrip("@")}%'))))]
        if len(digits) >= 4:
            ors.append(Customer.phone.like(f"%{digits}%"))
        conds.append(or_(*ors))
    order = {
        "recent": [func.coalesce(agg.c.last, Customer.last_seen_at, Customer.created_at).desc()],
        "orders": [func.coalesce(agg.c.n, 0).desc(), Customer.id.desc()],
        "spent": [func.coalesce(agg.c.spent, 0).desc(), Customer.id.desc()],
        "name": [Customer.name, Customer.id],
        "created": [Customer.id.desc()],
    }[sort]
    base = select(Customer, agg.c.n, agg.c.spent, agg.c.last).outerjoin(agg, agg.c.cid == Customer.id).where(*conds)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar()
    rows = (await db.execute(base.order_by(*order).limit(limit).offset(offset))).all()
    ids = [c.id for c, *_ in rows]
    mgr = await _staff_names(db, tenant)
    avs = await avatars.urls(db, ids)
    idents: dict[int, list] = {}
    if ids:
        for i in (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id.in_(ids)))).scalars():
            idents.setdefault(i.customer_id, []).append(i)
    return {
        "items": [{
            "id": c.id, "name": c.name, "phone": c.phone, "email": c.email, "company": c.company,
            "created_at": c.created_at, "last_seen_at": c.last_seen_at, "orders": n or 0, "spent": float(spent or 0),
            "last_order_at": last, "identities": _identities_out(idents.get(c.id, [])),
            "manager_id": c.manager_id, "manager": mgr.get(c.manager_id), "access": c.access, "avatar": avs.get(c.id),
        } for c, n, spent, last in rows],
        "total": total,
        "pending": pending,  # ждут одобрения регистрации
    }


# ---------------- Пропавшие клиенты ----------------
LOST_MIN_DAYS = 10     # меньше этого не тревожимся, даже если клиент заказывает каждые 2 дня
LOST_MAX_DAYS = 365    # совсем давние — уже не «пропали», а ушли


async def lost_customers(db, tenant, staff: StaffUser, limit: int = 200) -> list[dict]:
    """Клиенты, которые заказывали регулярно, но давно молчат: прошло больше двух их обычных интервалов
    между заказами (и не меньше LOST_MIN_DAYS). Нужно хотя бы два заказа, чтобы знать «обычный» интервал."""
    now = service.utcnow()
    agg = (select(Order.customer_id.label("cid"), func.count().label("n"), func.min(Order.created_at).label("first"),
                  func.max(Order.created_at).label("last"), func.sum(Order.total).label("spent"))
           .where(Order.tenant_id == tenant.id, Order.status != "cancelled").group_by(Order.customer_id)
           .having(func.count() >= 2).subquery())
    staff_accounts = select(StaffUser.customer_id).where(StaffUser.tenant_id == tenant.id, StaffUser.customer_id.is_not(None))
    rows = (await db.execute(
        select(Customer, agg.c.n, agg.c.first, agg.c.last, agg.c.spent).join(agg, agg.c.cid == Customer.id)
        .where(Customer.tenant_id == tenant.id, Customer.id.not_in(staff_accounts), *team.customer_scope(staff),
               agg.c.last < now - timedelta(days=LOST_MIN_DAYS), agg.c.last > now - timedelta(days=LOST_MAX_DAYS)))).all()
    mgr = await _staff_names(db, tenant)
    out = []
    for c, n, first, last, spent in rows:
        usual = max(1.0, (last - first).total_seconds() / 86400 / (n - 1))
        since = (now - last).total_seconds() / 86400
        if since < max(LOST_MIN_DAYS, usual * 2):
            continue
        out.append({"id": c.id, "name": c.name, "company": c.company, "phone": c.phone, "orders": n,
                    "spent": float(spent or 0), "last_order_at": last, "usual_days": round(usual),
                    "days_since": int(since), "manager_id": c.manager_id, "manager": mgr.get(c.manager_id)})
    out.sort(key=lambda x: -x["spent"])  # сначала те, кого терять дороже всего
    return out[:limit]


@router.get("/customers-lost")
async def customers_lost(db: DB, tenant: CurrentTenant, staff: SalesStaff):
    items = await lost_customers(db, tenant, staff)
    return {"items": items, "total": len(items)}


async def _customer(db, tenant, cid: int, staff: StaffUser | None = None) -> Customer:
    c = await db.get(Customer, cid)
    if not c or c.tenant_id != tenant.id or (staff and not team.can_see_customer(staff, c)):
        raise HTTPException(404, "Клиент не найден")
    return c


async def _guard_staff_account(db, staff: StaffUser, c: Customer) -> None:
    """Аккаунт сайта сотрудника: менять вход (почту, пароль), объединять и удалять — только старшему по роли.
    Иначе через вход этим аккаунтом и кнопку «Управление» можно получить чужую, более высокую роль."""
    from app.auth.staff_link import staff_for_customer

    u = await staff_for_customer(db, c, link=False)
    if u and u.id != staff.id and staff.role != "developer" and team.RANK.get(staff.role, 9) >= team.RANK.get(u.role, 9):
        raise HTTPException(403, "Это аккаунт сотрудника — менять его может только старший по роли")


async def _customer_detail(db, tenant, c: Customer) -> dict:
    await db.refresh(c)
    ids = (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == c.id))).scalars().all()
    orders = (await db.execute(select(Order).where(Order.customer_id == c.id).order_by(Order.id.desc()).limit(100))).scalars().all()
    staff = {s.id: s.name or s.email for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars()}
    notes = (await db.execute(select(CustomerNote).where(CustomerNote.customer_id == c.id).order_by(CustomerNote.id.desc()))).scalars().all()
    live = [o for o in orders if o.status != "cancelled"]
    # Что клиент берёт чаще всего — подсказка менеджеру
    fav = (await db.execute(
        select(OrderItem.title, func.sum(OrderItem.qty).label("q"), func.count(func.distinct(OrderItem.order_id)))
        .join(Order, Order.id == OrderItem.order_id)
        .where(Order.customer_id == c.id, Order.status != "cancelled")
        .group_by(OrderItem.title).order_by(func.count(func.distinct(OrderItem.order_id)).desc(), func.sum(OrderItem.qty).desc())
        .limit(8))).all()
    activity = [{"at": c.created_at, "kind": "registered", "text": "Регистрация"}]
    for i in ids:
        activity.append({"at": i.created_at, "kind": "identity", "text": f"Привязан вход: {i.provider}"})
    for o in orders:
        activity.append({"at": o.created_at, "kind": "order", "text": f"Заказ №{o.number} на {float(o.total):.2f} ₽", "order_id": o.id})
    if c.last_seen_at:
        activity.append({"at": c.last_seen_at, "kind": "seen", "text": "Последняя активность"})
    activity.sort(key=lambda a: a["at"], reverse=True)
    return {
        "id": c.id, "name": c.name, "phone": c.phone, "email": c.email, "company": c.company, "notes": c.notes,
        "avatar": (await avatars.urls(db, [c.id])).get(c.id), "created_at": c.created_at, "last_seen_at": c.last_seen_at,
        "discount_pct": float(c.discount_pct or 0), "max_discount": float(service.max_discount(tenant)),
        "manager_id": c.manager_id, "manager": staff.get(c.manager_id),
        "access": c.access, "access_at": c.access_at, "access_by": staff.get(c.access_by),
        "identities": _identities_out(ids),
        "contacts": [x for x in (c.contacts or []) if isinstance(x, dict)],
        "stats": {"orders": len(live), "spent": float(sum((o.total for o in live), Decimal(0))),
                  "avg": float(sum((o.total for o in live), Decimal(0)) / len(live)) if live else 0,
                  "last_order_at": live[0].created_at if live else None, "cancelled": len(orders) - len(live)},
        "orders": [service.order_out(o, full=False) for o in orders],
        "favorites": [{"title": t, "qty": int(qn), "orders": n} for t, qn, n in fav],
        "manager_notes": [{"id": n.id, "text": n.text, "at": n.created_at, "by": staff.get(n.staff_user_id)} for n in notes],
        "activity": activity[:50],
        "staff": await _staff_of(db, c),
        "org": await _customer_org(db, c),
    }


async def _customer_org(db, c: Customer) -> dict | None:
    """Карточка CRM: состав ИП и адреса — только просмотр (людей приглашает владелец ИП)."""
    from app.customers import orgs

    ctx = await orgs.ctx_of(db, c.id)
    if not ctx:
        return None
    return {**await orgs.org_view(db, ctx.org, staff=True), "role": ctx.member.role, "all_points": ctx.full,
            "point_ids": sorted(ctx.point_ids)}


ROLE_LABEL = team.ROLES


class AccessIn(BaseModel):
    status: str = Field(pattern="^(approved|pending|rejected)$")


@router.post("/customers/{cid}/access")
async def set_access(cid: int, body: AccessIn, request: Request, db: DB, tenant: CurrentTenant, staff: ApproveStaff):
    """Одобрить / отклонить регистрацию: одобренному открываются цены и заказ; клиенту приходит уведомление."""
    from app.core.queue import enqueue

    c = await _customer(db, tenant, cid, staff)
    if c.access == body.status:
        return await _customer_detail(db, tenant, c)
    old, c.access, c.access_at, c.access_by = c.access, body.status, service.utcnow(), staff.id
    await audit(db, tenant.id, staff.id, f"customer.access_{body.status}", "customer", c.id, {"from": old}, request)
    await db.commit()
    await events.publish(tenant.id, c.id, 0, "access", access=body.status)  # страница клиента откроет цены сразу
    if body.status in ("approved", "rejected"):
        try:
            await enqueue("notify_access", c.id, body.status)
        except Exception:  # noqa: BLE001
            logging.getLogger("orders.admin").warning("не удалось поставить уведомление о доступе клиента %s", c.id)
    return await _customer_detail(db, tenant, c)


async def _staff_of(db, c: Customer) -> dict | None:
    from app.auth.staff_link import staff_for_customer

    u = await staff_for_customer(db, c, link=False)
    return {"id": u.id, "role": u.role, "role_label": ROLE_LABEL.get(u.role, u.role), "email": u.email,
            "notify": bool(u.telegram_id)} if u else None


@router.get("/customers/{cid}")
async def get_customer(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    return await _customer_detail(db, tenant, await _customer(db, tenant, cid, staff))


class CustomerPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=254)
    company: str | None = Field(default=None, max_length=200)
    notes: str | None = Field(default=None, max_length=4000)
    discount_pct: Decimal | None = Field(default=None, ge=0, le=90)


@router.patch("/customers/{cid}")
async def patch_customer(cid: int, body: CustomerPatch, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    c = await _customer(db, tenant, cid, staff)
    if body.email is not None and body.email.strip().lower() != (c.email or ""):
        await _guard_staff_account(db, staff, c)  # по почте аккаунта входят ссылкой из письма
    if body.name is not None:
        c.name = body.name.strip()
    if body.phone is not None:
        c.phone = normalize_phone(body.phone) if body.phone.strip() else None
    if body.email is not None:
        e = body.email.strip().lower()
        if e and ("@" not in e or "." not in e.split("@")[-1]):
            raise HTTPException(422, "Проверьте email")
        c.email = e or None
    if body.company is not None:
        c.company = body.company.strip() or None
    if body.notes is not None:
        c.notes = body.notes.strip() or None
    if body.discount_pct is not None:
        d = service.clamp_discount(tenant, body.discount_pct)
        if d != body.discount_pct:
            raise HTTPException(422, f"Скидка — не больше {service.max_discount(tenant):g}%")
        c.discount_pct = d
    await audit(db, tenant.id, staff.id, "customer.edit", "customer", c.id, body.model_dump(exclude_none=True, mode="json"), request)
    await db.commit()
    return await _customer_detail(db, tenant, c)


@router.post("/customers/{cid}/notes")
async def add_customer_note(cid: int, body: NoteIn, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    c = await _customer(db, tenant, cid, staff)
    db.add(CustomerNote(customer_id=c.id, staff_user_id=staff.id, text=body.text.strip()))
    await db.commit()
    return await _customer_detail(db, tenant, c)


# ---------------- Сводка ----------------

@router.get("/dashboard")
async def dashboard(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    from app.pricing.service import count_active

    today = _day_start(datetime.now(TZ).date())
    t = and_(Order.tenant_id == tenant.id, *team.order_scope(staff))
    cs = team.customer_scope(staff)
    today_n, today_sum = (await db.execute(select(func.count(), func.coalesce(func.sum(Order.total), 0))
                                           .where(t, Order.created_at >= today, Order.status != "cancelled"))).one()
    by_status = dict((await db.execute(select(Order.status, func.count()).where(t).group_by(Order.status))).all())
    customers = (await db.execute(select(func.count()).select_from(Customer).where(Customer.tenant_id == tenant.id, *cs))).scalar()
    new_customers = (await db.execute(select(func.count()).select_from(Customer).where(
        Customer.tenant_id == tenant.id, *cs, Customer.created_at >= today - timedelta(days=6)))).scalar()
    cur = await db.get(PriceVersion, tenant.current_price_version_id) if tenant.current_price_version_id else None
    last_import = (await db.execute(select(PriceVersion).where(PriceVersion.tenant_id == tenant.id)
                                    .order_by(PriceVersion.id.desc()).limit(1))).scalar_one_or_none()
    # Выручка по дням за 14 дней (заявки без отменённых)
    since = today - timedelta(days=13)
    day = cast(func.timezone("Europe/Moscow", Order.created_at), Date)
    daily = dict(((d, (int(n), float(s))) for d, n, s in (await db.execute(
        select(day, func.count(), func.coalesce(func.sum(Order.total), 0))
        .where(t, Order.created_at >= since, Order.status != "cancelled").group_by(day))).all()))
    days = [(since + timedelta(days=i)).date() for i in range(14)]
    recent = (await db.execute(select(Order).where(t, Order.status.in_(list(service.ACTIVE)))
                               .order_by(Order.id.desc()).limit(8))).scalars().all() if team.has(staff, "orders") else []
    return {
        "today": {"orders": today_n, "amount": float(today_sum)},
        "orders": {
            "new": by_status.get("new", 0),
            "in_progress": sum(by_status.get(s, 0) for s in ("accepted", "processing", "awaiting", "assembled")),
            "done": by_status.get("done", 0),
            "cancelled": by_status.get("cancelled", 0),
            "by_status": by_status,
        },
        "customers": {"total": customers, "new_7d": new_customers},
        "products_active": await count_active(db, tenant) if cur else 0,
        "price": {"id": cur.id, "published_at": cur.published_at, "file_name": cur.file_name, "stats": cur.stats or {}} if cur else None,
        "last_import": {"id": last_import.id, "status": last_import.status, "uploaded_at": last_import.uploaded_at,
                        "file_name": last_import.file_name, "stats": last_import.stats or {}, "error": last_import.error}
        if last_import else None,
        "daily": [{"date": d, "orders": daily.get(d, (0, 0))[0], "amount": daily.get(d, (0, 0))[1]} for d in days],
        "recent": [service.order_out(o, full=False) for o in recent],
        "senior": await _senior_stats(db, tenant, today) if team.is_senior(staff) else None,
        "lost": (await lost_customers(db, tenant, staff, limit=5) if team.has(staff, "orders") else []),
        "preorder": await _preorder_brief(db, tenant, staff),
        "todo": await _todo(db, tenant, staff) if team.has(staff, "orders") else None,
    }


async def _todo(db, tenant, staff: StaffUser) -> dict:
    """«Нужно сделать»: что ждёт менеджера прямо сейчас — с тем, сколько уже ждёт, и первыми строками."""
    t = and_(Order.tenant_id == tenant.id, *team.order_scope(staff))
    cs = team.customer_scope(staff)

    def brief(o: Order) -> dict:
        return {"id": o.id, "number": o.number, "name": (o.contact or {}).get("name") or "Без имени",
                "total": float(o.total), "at": o.created_at}

    new_q = select(Order).where(t, Order.status == "new")
    new_n = await db.scalar(select(func.count()).select_from(new_q.subquery()))
    new_rows = (await db.execute(new_q.order_by(Order.id.asc()).limit(3))).scalars().all()

    claims_q = select(Order).where(t, Order.claim_status == "open")
    claims_n = await db.scalar(select(func.count()).select_from(claims_q.subquery()))
    claim_rows = (await db.execute(claims_q.order_by(Order.claim_at.asc().nulls_last()).limit(3))).scalars().all()

    # Неотвеченные диалоги: у клиента есть непрочитанные сообщения; самый давний — сверху
    staff_accounts = select(StaffUser.customer_id).where(StaffUser.tenant_id == tenant.id, StaffUser.customer_id.is_not(None))
    um = (select(OrderMessage.customer_id.label("cid"), func.min(OrderMessage.created_at).label("since"),
                 func.max(OrderMessage.id).label("last_id"), func.count().label("n"))
          .where(OrderMessage.tenant_id == tenant.id, OrderMessage.author == "customer", OrderMessage.read_at.is_(None))
          .group_by(OrderMessage.customer_id).subquery())
    chat_base = (select(Customer, um.c.since, um.c.last_id, um.c.n).join(um, um.c.cid == Customer.id)
                 .where(Customer.tenant_id == tenant.id, Customer.id.not_in(staff_accounts), *cs))
    chats_n = await db.scalar(select(func.count()).select_from(chat_base.subquery()))
    chat_rows = (await db.execute(chat_base.order_by(um.c.since.asc()).limit(3))).all()
    texts = {m.id: m for m in (await db.execute(select(OrderMessage).where(
        OrderMessage.id.in_([r[2] for r in chat_rows])))).scalars()} if chat_rows else {}

    pending = 0
    if team.has(staff, "approve"):
        pending = await db.scalar(select(func.count()).select_from(Customer).where(
            Customer.tenant_id == tenant.id, Customer.access == "pending", *cs)) or 0
    unassigned = 0
    if team.is_senior(staff):
        unassigned = await db.scalar(select(func.count()).select_from(Order).where(
            Order.tenant_id == tenant.id, Order.manager_id.is_(None), Order.status.in_(list(service.ACTIVE)))) or 0

    def preview(m: OrderMessage | None) -> str:
        if not m:
            return ""
        txt = (m.text or "").strip().replace("\n", " ")
        return (txt[:80] + "…") if len(txt) > 80 else (txt or "Фото")

    from app.orders.warehouse import wh_counts

    return {
        **await wh_counts(db, tenant.id, list(team.order_scope(staff))),
        "new": {"n": new_n or 0, "items": [brief(o) for o in new_rows]},
        "claims": {"n": claims_n or 0, "items": [{**brief(o), "at": o.claim_at or o.created_at} for o in claim_rows]},
        "chats": {"n": chats_n or 0, "items": [
            {"id": c.id, "name": c.name or c.company or "Без имени", "since": since, "n": int(n), "text": preview(texts.get(lid))}
            for c, since, lid, n in chat_rows]},
        "pending": pending,
        "unassigned": unassigned,
    }


async def _preorder_brief(db, tenant, staff: StaffUser) -> dict | None:
    """Плашка на главной: идёт ли предзаказ и сколько заказов в текущем круге."""
    from app.modules import enabled
    from app.orders import preorder as pre

    if not enabled(tenant, "preorder"):
        return None
    st = pre.state(tenant)
    n = 0
    if st["round"]:
        n = (await db.execute(select(func.count()).select_from(Order).where(
            Order.tenant_id == tenant.id, Order.kind == "preorder", Order.preorder_round == st["round"],
            Order.status != "cancelled", *team.order_scope(staff)))).scalar()
    return {**st, "orders": n}


async def _senior_stats(db, tenant, today: datetime) -> dict:
    """Старшему менеджеру: 30 дней против предыдущих 30, команда и самые заказываемые товары."""
    since, prev = today - timedelta(days=29), today - timedelta(days=59)
    live = and_(Order.tenant_id == tenant.id, Order.status != "cancelled")

    async def period(a, b):
        n, s = (await db.execute(select(func.count(), func.coalesce(func.sum(Order.total), 0))
                                 .where(live, Order.created_at >= a, Order.created_at < b))).one()
        cancelled = (await db.execute(select(func.count()).select_from(Order).where(
            Order.tenant_id == tenant.id, Order.status == "cancelled", Order.created_at >= a, Order.created_at < b))).scalar()
        new_c = (await db.execute(select(func.count()).select_from(Customer).where(
            Customer.tenant_id == tenant.id, Customer.created_at >= a, Customer.created_at < b))).scalar()
        buyers = (await db.execute(select(func.count(func.distinct(Order.customer_id))).where(
            live, Order.created_at >= a, Order.created_at < b))).scalar()
        return {"orders": n, "amount": float(s), "avg": round(float(s) / n) if n else 0, "cancelled": cancelled,
                "new_customers": new_c, "buyers": buyers}

    end = today + timedelta(days=1)
    cur, before = await period(since, end), await period(prev, since)
    staff = {s.id: s for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars()}
    team_rows = (await db.execute(select(Order.manager_id, func.count(), func.coalesce(func.sum(Order.total), 0),
                                         func.avg(Order.rating))
                                  .where(live, Order.created_at >= since).group_by(Order.manager_id))).all()
    clients = dict((await db.execute(select(Customer.manager_id, func.count()).where(
        Customer.tenant_id == tenant.id).group_by(Customer.manager_id))).all())
    team_out = sorted(({"id": mid, "name": (staff[mid].name or staff[mid].email) if mid in staff else "Без менеджера",
                        "orders": n, "amount": float(s), "avg": round(float(s) / n) if n else 0,
                        "rating": round(float(r), 1) if r is not None else None, "clients": clients.get(mid, 0)}
                       for mid, n, s, r in team_rows), key=lambda x: -x["amount"])
    top = (await db.execute(select(OrderItem.title, func.sum(OrderItem.qty), func.sum(OrderItem.qty * OrderItem.unit_price))
                            .join(Order, Order.id == OrderItem.order_id)
                            .where(live, Order.created_at >= since, OrderItem.status.not_in(["missing", "removed"]))
                            .group_by(OrderItem.title).order_by(func.sum(OrderItem.qty * OrderItem.unit_price).desc())
                            .limit(5))).all()
    return {"cur": cur, "prev": before, "team": team_out,
            "top": [{"title": t, "qty": int(q or 0), "amount": float(a or 0)} for t, q, a in top]}


@router.post("/customers/{cid}/password")
async def reset_customer_password(cid: int, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    """Временный пароль для входа по email — если клиент забыл пароль, а письмо не дошло. Менеджер передаёт его клиенту."""
    import secrets

    from app.core.security import hash_password

    c = await _customer(db, tenant, cid, staff)
    await _guard_staff_account(db, staff, c)
    ident = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id == c.id, AuthIdentity.provider == "email"))).scalars().first()
    if not ident:
        raise HTTPException(409, "У клиента нет входа по email")
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"
    pw = "".join(secrets.choice(alphabet) for _ in range(12))
    ident.secret_hash = hash_password(pw)
    await audit(db, tenant.id, staff.id, "customer.password_reset", "customer", c.id, None, request)
    await db.commit()
    return {"email": ident.provider_uid, "password": pw}


# ---------------- Удаление (владелец и администратор) ----------------

async def _drop_orders(db, tenant_id: int, ids: list[int]) -> None:
    if not ids:
        return
    # журнал уведомлений по этим заказам больше не нужен; позиции, история и заметки удаляются каскадом
    await db.execute(delete(NotificationLog).where(NotificationLog.tenant_id == tenant_id,
                                                   NotificationLog.kind.like("order%"), NotificationLog.ref_id.in_(ids)))
    # переписка с клиентом остаётся в общем чате (теряет метку заказа); служебные строки заказа — удаляются
    await db.execute(delete(OrderMessage).where(OrderMessage.order_id.in_(ids), OrderMessage.author == "system"))
    await db.execute(delete(Order).where(Order.tenant_id == tenant_id, Order.id.in_(ids)))


@router.delete("/orders/{oid}")
async def delete_order(oid: int, request: Request, db: DB, tenant: CurrentTenant, staff: DeleteStaff):
    o = await _order(db, tenant, oid, staff=staff)
    info = {"number": o.number, "total": float(o.total), "status": o.status, "customer_id": o.customer_id}
    await _drop_orders(db, tenant.id, [o.id])
    await audit(db, tenant.id, staff.id, "order.delete", "order", oid, info, request)
    await db.commit()
    return {"ok": True}


class BulkDelete(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)


@router.post("/orders/delete")
async def delete_orders(body: BulkDelete, request: Request, db: DB, tenant: CurrentTenant, staff: DeleteStaff):
    ids = list((await db.execute(select(Order.id).where(Order.tenant_id == tenant.id, Order.id.in_(body.ids)))).scalars())
    await _drop_orders(db, tenant.id, ids)
    await audit(db, tenant.id, staff.id, "order.delete_bulk", "order", None, {"ids": ids}, request)
    await db.commit()
    return {"deleted": len(ids)}


@router.delete("/customers/{cid}")
async def delete_customer(cid: int, request: Request, db: DB, tenant: CurrentTenant, staff: DeleteStaff,
                          with_orders: bool = False):
    """Удаляет клиента со способами входа, сессиями и заметками. Если есть заказы — только с with_orders=true."""
    c = await _customer(db, tenant, cid, staff)
    await _guard_staff_account(db, staff, c)
    ids = list((await db.execute(select(Order.id).where(Order.tenant_id == tenant.id, Order.customer_id == c.id))).scalars())
    if ids and not with_orders:
        raise HTTPException(409, {"code": "has_orders", "orders": len(ids),
                                  "message": f"У клиента {len(ids)} заказ(ов) — удалить вместе с ними?"})
    await _drop_orders(db, tenant.id, ids)
    await db.execute(delete(Session).where(Session.tenant_id == tenant.id, Session.subject_type == "customer",
                                           Session.subject_id == c.id))
    info = {"name": c.name, "phone": c.phone, "email": c.email, "orders": len(ids)}
    await db.delete(c)
    await audit(db, tenant.id, staff.id, "customer.delete", "customer", cid, info, request)
    await db.commit()
    return {"ok": True, "orders_deleted": len(ids)}


# ---------------- Дубли и объединение аккаунтов ----------------

async def duplicates_of(db, tenant, c: Customer, staff: StaffUser | None = None) -> list[dict]:
    """Похожие аккаунты: совпадает почта или телефон (основные или дополнительные) либо имя."""
    emails = {x for x in [c.email] + [i.get("value") for i in c.contacts or [] if i.get("kind") == "email"] if x}
    phones = {x for x in [c.phone] + [i.get("value") for i in c.contacts or [] if i.get("kind") == "phone"] if x}
    conds = []
    for e in emails:
        conds += [func.lower(Customer.email) == e.lower(), Customer.contacts.contains([{"kind": "email", "value": e.lower()}])]
    for p in phones:
        conds += [Customer.phone == p, Customer.contacts.contains([{"kind": "phone", "value": p}])]
    if c.name and len(c.name.strip()) >= 3:
        conds.append(func.lower(Customer.name) == c.name.strip().lower())
    if not conds:
        return []
    rows = (await db.execute(select(Customer).where(Customer.tenant_id == tenant.id, Customer.id != c.id, or_(*conds))
                             .order_by(Customer.id).limit(20))).scalars().all()
    if staff:
        rows = [r for r in rows if team.can_see_customer(staff, r)]
    if not rows:
        return []
    n = dict((await db.execute(select(Order.customer_id, func.count()).where(Order.customer_id.in_([r.id for r in rows]))
                               .group_by(Order.customer_id))).all())
    idents: dict[int, list] = {}
    for i in (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id.in_([r.id for r in rows])))).scalars():
        idents.setdefault(i.customer_id, []).append(i)

    def why(r: Customer) -> str:
        r_emails = {x.lower() for x in [r.email] + [i.get("value") for i in r.contacts or [] if i.get("kind") == "email"] if x}
        r_phones = {x for x in [r.phone] + [i.get("value") for i in r.contacts or [] if i.get("kind") == "phone"] if x}
        if r_emails & {e.lower() for e in emails}:
            return "та же почта"
        if r_phones & phones:
            return "тот же телефон"
        return "то же имя"
    return [{"id": r.id, "name": r.name, "email": r.email, "phone": r.phone, "orders": n.get(r.id, 0),
             "created_at": r.created_at, "reason": why(r), "identities": _identities_out(idents.get(r.id, []))}
            for r in rows]


@router.get("/customers/{cid}/duplicates")
async def customer_duplicates(cid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    c = await _customer(db, tenant, cid, staff)
    return {"items": await duplicates_of(db, tenant, c, staff)}


class MergeIn(BaseModel):
    other_id: int


@router.post("/customers/{cid}/merge")
async def merge_customer(cid: int, body: MergeIn, request: Request, db: DB, tenant: CurrentTenant, staff: DeleteStaff):
    """Объединить другой аккаунт в этот: заказы, способы входа, корзина и заметки переходят сюда.
    Основные почта и телефон этого аккаунта остаются, контакты другого — дополнительными."""
    from app.auth.service import merge_customers

    if body.other_id == cid:
        raise HTTPException(422, "Это тот же клиент")
    keep = await _customer(db, tenant, cid, staff)
    drop = await _customer(db, tenant, body.other_id, staff)
    await _guard_staff_account(db, staff, keep)  # способы входа другого аккаунта открыли бы этот
    await _guard_staff_account(db, staff, drop)
    info = {"merged_id": drop.id, "name": drop.name, "email": drop.email, "phone": drop.phone}
    await merge_customers(db, keep, drop)
    await audit(db, tenant.id, staff.id, "customer.merge", "customer", keep.id, info, request)
    await db.commit()
    return await _customer_detail(db, tenant, keep)


# ---------------- Доступ к управлению из карточки клиента ----------------

class StaffGrant(BaseModel):
    role: str = Field(pattern="^(developer|owner|admin|manager|purchasing|storekeeper)$")
    notify: bool = True  # получать заказы в Telegram (если клиент входил через Telegram)


@router.post("/customers/{cid}/staff")
async def grant_staff(cid: int, body: StaffGrant, request: Request, db: DB, tenant: CurrentTenant, staff: StaffAdmin):
    """«Сделать сотрудником»: доступ к управлению для аккаунта сайта — без отдельной регистрации и пароля."""
    from app.auth.staff_link import grant_access

    c = await _customer(db, tenant, cid, staff)
    if not team.can_touch(staff.role, body.role):
        raise HTTPException(403, "Недостаточно прав, чтобы назначить эту роль")
    cur = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id, StaffUser.customer_id == c.id))).scalar_one_or_none()
    if cur and cur.id == staff.id and body.role != cur.role:
        raise HTTPException(422, "Свою роль изменить нельзя")
    if cur and not team.can_touch(staff.role, cur.role):
        raise HTTPException(403, "Недостаточно прав, чтобы менять этого сотрудника")
    u = await grant_access(db, c, body.role, notify=body.notify)
    await audit(db, tenant.id, staff.id, "staff.grant", "customer", c.id, {"staff_id": u.id, "role": body.role}, request)
    await db.commit()
    return await _customer_detail(db, tenant, c)


@router.delete("/customers/{cid}/staff")
async def revoke_staff(cid: int, request: Request, db: DB, tenant: CurrentTenant, staff: StaffAdmin):
    c = await _customer(db, tenant, cid, staff)
    u = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id, StaffUser.customer_id == c.id))).scalar_one_or_none()
    if not u or not u.is_active:
        raise HTTPException(404, "У клиента нет доступа к управлению")
    if u.id == staff.id:
        raise HTTPException(422, "Нельзя забрать доступ у самого себя")
    if not team.can_touch(staff.role, u.role):
        raise HTTPException(403, "Недостаточно прав, чтобы забрать доступ у этого сотрудника")
    if u.role == "owner":
        owners = (await db.execute(select(func.count()).select_from(StaffUser).where(
            StaffUser.tenant_id == tenant.id, StaffUser.role == "owner", StaffUser.is_active))).scalar()
        if owners <= 1:
            raise HTTPException(422, "Должен остаться хотя бы один владелец")
    u.is_active = False
    u.telegram_id = None  # больше не получает заказы
    await db.execute(delete(Session).where(Session.tenant_id == tenant.id, Session.subject_type == "staff", Session.subject_id == u.id))
    await audit(db, tenant.id, staff.id, "staff.revoke", "customer", c.id, {"staff_id": u.id}, request)
    await db.commit()
    return await _customer_detail(db, tenant, c)
