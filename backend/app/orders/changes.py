"""Клиент сам меняет свой заказ: состав, отмена, дата и доставка — по правилам компании и менеджера (rules.py).

mode == "direct"  — изменение применяется сразу (заказ «Новый»): пересчёт суммы, история, строка в чат, push менеджеру.
mode == "request" — создаётся запрос (order_change_requests), менеджер применяет или отклоняет его в CRM.
  Открытый запрос у заказа один: новый запрос того же вида заменяет прежний, другого вида — дополняет;
  запрос отмены заменяет всё остальное. Применить можно, только пока заказ «в работе» (rules.in_work):
  если кладовщик начал сборку или заказ уже собран/закрыт — 409, менеджер видит причину.
Цены новых позиций — из актуального прайса (предзаказ — из каталога) на момент применения; цену клиент не задаёт.
Скидка заказа (discount_pct) сохраняется.
"""
import logging
from datetime import date, timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core import idem
from app.core.audit import audit
from app.core.deps import DB, CurrentCustomer, CurrentTenant, SalesStaff, rate_limit
from app.core.security import utcnow
from app.customers import access
from app.models import Customer, Order, OrderChangeRequest, OrderItem, OrderStatusHistory, StaffUser, Tenant
from app.orders import delivery as delivery_mod, events, rules, service
from app.orders.items import system_message

log = logging.getLogger("orders")
router = APIRouter(prefix="/api", tags=["orders-client-edit"])
admin_router = APIRouter(prefix="/api/admin", tags=["admin-orders"])

MAX_ADD = 50
KINDS = {"items": "состав", "cancel": "отмена", "delivery": "дата и доставка"}
STATUSES = {"pending": "ждёт менеджера", "applied": "применён", "rejected": "отклонён"}
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
          "ноября", "декабря"]
# Позиции, которые клиент не меняет сам: убранная, предложенная замена (сначала решение), уже заменённая
FIXED = {"removed": "позиция уже убрана из заказа", "replace": "сначала ответьте на предложение замены",
         "replaced": "позиция заменена — её меняет менеджер"}


def fmt_day(d: date | str | None) -> str:
    if not d:
        return "без даты"
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return f"{d.day} {MONTHS[d.month - 1]}"


def fmt_delivery(d: dict | None) -> str:
    return delivery_mod.short(d) or "не указана"


# ---------------- Разбор и применение изменений ----------------

class ChangeIn(BaseModel):
    id: int
    qty: int = Field(ge=0, le=service.MAX_QTY)  # 0 — убрать позицию


class AddIn(BaseModel):
    product_id: int
    qty: int = Field(ge=1, le=service.MAX_QTY)


class ItemsChangeIn(BaseModel):
    changes: list[ChangeIn] = Field(default_factory=list, max_length=service.MAX_LINES)
    add: list[AddIn] = Field(default_factory=list, max_length=MAX_ADD)


class DeliveryChangeIn(BaseModel):
    desired_date: date | None = None
    clear_date: bool = False  # убрать желаемую дату
    delivery: delivery_mod.DeliveryIn | None = None


def _lines_fn(o: Order):
    return service.preorder_lines if o.kind == "preorder" else service.price_lines


async def plan_items(db, tenant: Tenant, o: Order, body: ItemsChangeIn) -> tuple[dict, set[str]]:
    """Что клиент хочет поменять в составе → (payload, нужные действия items_add / items_remove).
    Проверяет, что позиции — из этого заказа, товары есть в прайсе, а заказ не остаётся пустым."""
    by_id = {it.id: it for it in o.items}
    changes, needs, seen = [], set(), set()
    for c in body.changes:
        it = by_id.get(c.id)
        if not it:
            raise HTTPException(422, "Позиция заказа не найдена")
        if c.id in seen:
            raise HTTPException(422, "Позиция указана дважды")
        seen.add(c.id)
        if c.qty == it.qty:
            continue
        if it.status in FIXED:
            raise HTTPException(409, f"«{it.title}»: {FIXED[it.status]}")
        needs.add("items_add" if c.qty > it.qty else "items_remove")
        changes.append({"id": it.id, "title": it.title, "from": it.qty, "to": c.qty})
    add = []
    if body.add:
        wanted: dict[int, int] = {}
        for a in body.add:
            wanted[a.product_id] = min(service.MAX_QTY, wanted.get(a.product_id, 0) + a.qty)
        lines, missing = await _lines_fn(o)(db, tenant, list(wanted.items()))
        if missing:
            raise HTTPException(409, "Часть товаров уже нет в каталоге — обновите поиск" if o.kind == "preorder"
                                else "Часть товаров уже нет в актуальном прайсе — обновите поиск")
        add = [{"product_id": l.product.id, "title": l.product.title, "qty": l.qty, "unit_price": float(l.unit_price)}
               for l in lines]
        needs.add("items_add")
    if not changes and not add:
        raise HTTPException(422, "Нет изменений")
    gone = {c["id"] for c in changes if c["to"] == 0}
    if not add and not any(it.status != "removed" and it.id not in gone for it in o.items):
        raise HTTPException(422, "В заказе не останется позиций — если он не нужен, отмените заказ")
    return {"changes": changes, "add": add}, needs


def items_lines(p: dict) -> list[str]:
    """Человеческое описание изменения состава: для чата, push и плашки менеджера."""
    out = []
    for a in p.get("add") or []:
        out.append(f"добавить: {a['title']} × {a['qty']}")
    for c in p.get("changes") or []:
        out.append(f"убрать: {c['title']}" if c["to"] == 0 else f"{c['title']}: {c['from']} → {c['to']}")
    return out


async def apply_items(db, tenant: Tenant, o: Order, p: dict) -> list[str]:
    """Применяет изменение состава к заказу (строка заказа заблокирована). Новые позиции — по текущему прайсу.
    Возвращает строки «что сделано» для чата."""
    done: list[str] = []
    by_id = {it.id: it for it in o.items}
    for c in p.get("changes") or []:
        it = by_id.get(c["id"])
        if not it or it.status in FIXED:  # позицию за это время убрал или заменил менеджер — не трогаем
            continue
        to = max(0, min(service.MAX_QTY, int(c["to"])))
        if to == it.qty:
            continue
        if to == 0:
            o.items.remove(it)
            done.append(f"убрал: {it.title}")
        else:
            done.append(f"изменил: {it.title} {it.qty} → {to}")
            it.qty = to
    adds = p.get("add") or []
    if adds:
        lines, missing = await _lines_fn(o)(db, tenant, [(a["product_id"], a["qty"]) for a in adds])
        if missing:
            titles = ", ".join(a["title"] for a in adds if a["product_id"] in set(missing))
            raise HTTPException(409, f"Уже нет в актуальном прайсе: {titles}")
        live = {it.product_id: it for it in o.items if it.product_id and it.status == "ok"}
        marks = await service.supply_marks(db, tenant.id, [l.product.id for l in lines])
        for l in lines:
            if (it := live.get(l.product.id)) is not None:  # тот же товар уже в заказе — увеличиваем количество
                it.qty = min(service.MAX_QTY, it.qty + l.qty)
            else:
                it = OrderItem(product_id=l.product.id, title=l.product.title, pack_qty=l.pi.pack_qty,
                               price_unit=l.pi.price_unit, unit_price=l.unit_price, qty=l.qty, line_total=l.total,
                               image_key=service._image_key(l.product))
                if m := marks.get(l.product.id):
                    it.status, it.status_note = m.status, m.note
                o.items.append(it)
            done.append(f"добавил: {l.product.title} × {l.qty}")
    if not any(it.status != "removed" for it in o.items):
        raise HTTPException(422, "В заказе не останется позиций — если он не нужен, отмените заказ")
    service.recalc(o)
    from app.orders.warehouse import resync

    resync(o)
    o.updated_at = utcnow()
    return done


async def plan_delivery(db, customer: Customer, o: Order, body: DeliveryChangeIn) -> dict:
    """Новая дата и/или доставка — с той же проверкой, что при оформлении. Снимок доставки строится сразу."""
    p: dict = {}
    if body.clear_date or body.desired_date is not None:
        new = None if body.clear_date else body.desired_date
        service.validate_desired_date(new)
        if new != o.desired_date:
            p["date"] = {"from": o.desired_date.isoformat() if o.desired_date else None,
                         "to": new.isoformat() if new else None}
    if body.delivery is not None:
        if o.org_id and body.delivery.type == "pickup" and not body.delivery.point_id:
            raise HTTPException(422, "Выберите адрес организации, для которого заказ")
        snap = await delivery_mod.resolve(db, customer, body.delivery)
        if delivery_mod.delivery_out(snap) != delivery_mod.delivery_out(o.delivery):
            p["delivery"] = {"from": o.delivery, "to": snap}
    if p and o.kind != "preorder":  # дни недели способа получения — как при оформлении
        from app.models import Tenant

        tenant = await db.get(Tenant, o.tenant_id)
        dtype = ((p.get("delivery") or {}).get("to") or o.delivery or {}).get("type")
        d = date.fromisoformat(p["date"]["to"]) if "date" in p and p["date"]["to"] else (None if "date" in p else o.desired_date)
        delivery_mod.check_date(tenant, dtype, d)
    if not p:
        raise HTTPException(422, "Нет изменений")
    return p


def delivery_lines(p: dict) -> list[str]:
    out = []
    if "date" in p:
        out.append(f"дата: {fmt_day(p['date']['from'])} → {fmt_day(p['date']['to'])}")
    if "delivery" in p:
        out.append(f"доставка: {fmt_delivery(p['delivery']['to'])}")
    return out


def apply_delivery(o: Order, p: dict) -> list[str]:
    done = []
    if "date" in p:
        new = date.fromisoformat(p["date"]["to"]) if p["date"]["to"] else None
        service.validate_desired_date(new)
        o.desired_date = new
        done.append(f"изменил дату на {fmt_day(new)}" if new else "убрал желаемую дату")
    if "delivery" in p:
        o.delivery = p["delivery"]["to"]
        if o.org_id:
            o.point_id = (o.delivery or {}).get("point_id") or o.point_id
        done.append(f"изменил доставку: {fmt_delivery(o.delivery)}")
    o.updated_at = utcnow()
    return done


def request_lines(p: dict) -> list[str]:
    if p.get("cancel"):
        return ["отменить заказ"]
    return items_lines(p.get("items") or {}) + delivery_lines(p.get("delivery") or {})


def request_kind(p: dict) -> str:
    return "cancel" if p.get("cancel") else "items" if p.get("items") else "delivery"


# ---------------- Запросы ----------------

async def pending(db, order_id: int, *, lock: bool = False) -> OrderChangeRequest | None:
    q = select(OrderChangeRequest).where(OrderChangeRequest.order_id == order_id, OrderChangeRequest.status == "pending")
    if lock:
        q = q.with_for_update()
    return (await db.execute(q)).scalar_one_or_none()


async def latest(db, order_id: int) -> OrderChangeRequest | None:
    """Открытый запрос или последний решённый за неделю — его клиент видит на странице заказа."""
    r = await pending(db, order_id)
    if r:
        return r
    r = (await db.execute(select(OrderChangeRequest).where(OrderChangeRequest.order_id == order_id)
                          .order_by(OrderChangeRequest.id.desc()).limit(1))).scalar_one_or_none()
    if r and r.decided_at and utcnow() - r.decided_at <= timedelta(days=7):
        return r
    return None


def block_reason(o: Order) -> str | None:
    """Почему запрос уже нельзя применить (видит менеджер)."""
    if o.status in ("assembled", "done", "cancelled"):
        return f"Заказ уже в статусе «{service.ORDER_STATUSES[o.status]}» — применить нельзя, ответьте клиенту в чате"
    if o.wh_state:
        return "Кладовщик уже начал сборку — применить нельзя, ответьте клиенту в чате"
    return None


def request_out(r: OrderChangeRequest | None, o: Order, *, staff: bool = False, who: str | None = None) -> dict | None:
    if not r:
        return None
    d = {"id": r.id, "kind": r.kind, "status": r.status, "status_label": STATUSES.get(r.status, r.status),
         "created_at": r.created_at, "decided_at": r.decided_at, "comment": r.comment,
         "lines": request_lines(r.payload or {})}
    if staff:
        p = r.payload or {}
        d.update(by=who, items=p.get("items"), cancel=bool(p.get("cancel")),
                 delivery={k: ({"from": delivery_mod.delivery_out(v["from"]), "to": delivery_mod.delivery_out(v["to"])}
                               if k == "delivery" else v) for k, v in (p.get("delivery") or {}).items()} or None,
                 block_reason=block_reason(o) if r.status == "pending" else None)
        d["can_apply"] = r.status == "pending" and not d["block_reason"]
    return d


async def _save_request(db, o: Order, customer: Customer, section: str, value) -> OrderChangeRequest:
    """Один открытый запрос на заказ: тот же вид — заменяет, другой — дополняет, отмена — вместо всего."""
    r = await pending(db, o.id, lock=True)
    if r is None:
        r = OrderChangeRequest(order_id=o.id, tenant_id=o.tenant_id, customer_id=customer.id, payload={}, status="pending")
        db.add(r)
    p = {} if section == "cancel" else {k: v for k, v in (r.payload or {}).items() if k != "cancel"}
    p[section] = value
    p["v"] = int((r.payload or {}).get("v") or 0) + 1
    r.payload, r.kind, r.customer_id, r.created_at = p, request_kind(p), customer.id, utcnow()
    await db.flush()
    return r


def _who(customer: Customer, o: Order) -> str:
    return (customer.name or (o.contact or {}).get("name") or "Клиент").strip() or "Клиент"


async def _notify(order_id: int, kind: str) -> None:
    from app.orders.router import notify

    await notify(order_id, kind)


async def _client_view(db, tenant, customer, oid: int) -> dict:
    from app.orders.router import my_order

    return await my_order(oid, db, tenant, customer)


async def _actionable(db, customer: Customer, oid: int) -> tuple[Order, dict, Tenant]:
    """Заказ под блокировкой строки (гонка с менеджером и кладовщиком) + правила. Менять может автор или владелец ИП."""
    from app.customers import orgs

    o, ctx = await orgs.visible_order(db, customer, oid, lock=True)
    if not orgs.can_act_on_order(customer.id, ctx, o):
        raise HTTPException(403, "Это заказ другого адреса — изменить его может автор или владелец ИП")
    tenant = await db.get(Tenant, o.tenant_id)
    return o, await rules.for_order(db, tenant, o), tenant


def _mode_for(o: Order, r: dict, needs: set[str]) -> str:
    modes = {a: rules.mode(o, r, a) for a in needs}
    if any(m is None for m in modes.values()):
        if not rules.in_work(o):
            raise HTTPException(409, "Заказ уже собирают — изменить его можно только через менеджера в чате")
        if modes.get("items_remove", "x") is None and modes.get("items_add", "x") is not None:
            raise HTTPException(403, "Убрать или уменьшить позиции может только менеджер — напишите ему в чат")
        raise HTTPException(403, "Сейчас это можно изменить только через менеджера — напишите ему в чат")
    return "request" if "request" in modes.values() else "direct"


async def _history(db, o: Order, comment: str) -> OrderStatusHistory:
    h = OrderStatusHistory(order_id=o.id, from_status=o.status, to_status=o.status, source="customer", comment=comment[:1000])
    db.add(h)
    await db.flush()
    return h


async def _run(scope: str, key: str | None, oid: int, fn) -> bool:
    """Ключ повтора: повтор после обрыва не применит изменение дважды — отдаём текущее состояние заказа."""
    if await idem.begin(scope, key):
        return True
    try:
        await fn()
    except BaseException:
        await idem.fail(scope, key)
        raise
    await idem.done(scope, key, oid)
    return False


# ---------------- Клиент ----------------

@router.post("/orders/{oid}/edit/items", dependencies=[rate_limit("order_edit", 30, 60)])
async def edit_my_items(oid: int, body: ItemsChangeIn, request: Request, db: DB, tenant: CurrentTenant,
                        customer: CurrentCustomer, idem_key: idem.IdemKey = None):
    """Клиент меняет состав: количество, удаление, добавление из прайса. Сразу или запросом — по правилам."""
    scope = f"oedit:c{customer.id}:o{oid}"
    after: list[str] = []

    async def go():
        o, r, t = await _actionable(db, customer, oid)
        p, needs = await plan_items(db, t, o, body)
        mode = _mode_for(o, r, needs)
        if "items_add" in needs and mode == "direct":  # дописывать в заказ — только пока открыт приём заказов
            await access.require_open(db, t, customer)
            if o.kind == "preorder":
                from app.orders import preorder as pre

                if not pre.state(t)["open"]:
                    raise HTTPException(409, "Предзаказ сейчас закрыт — добавить позиции можно через менеджера")
            else:
                await service.ensure_ordering_open(db, t, customer)
        if mode == "direct":
            old = float(o.total)
            done = await apply_items(db, t, o, p)
            h = await _history(db, o, f"Клиент изменил состав: {old:.2f} → {float(o.total):.2f} ₽. " + "; ".join(done))
            for line in done:
                system_message(db, o, f"Клиент {line}")
            await audit(db, o.tenant_id, None, "order.items.customer", "order", o.id,
                        {"customer": customer.id, "done": done}, request)
            await db.commit()
            after.append(f"cedit:{h.id}")
        else:
            rq = await _save_request(db, o, customer, "items", p)
            system_message(db, o, "Клиент просит изменить состав: " + "; ".join(items_lines(p)))
            await db.commit()
            after.append(f"creq:{rq.id}:{rq.payload['v']}")
        await events.publish(o.tenant_id, o.customer_id, o.id, "items")

    await _run(scope, idem_key, oid, go)
    for k in after:
        await _notify(oid, k)
    return await _client_view(db, tenant, customer, oid)


@router.post("/orders/{oid}/edit/delivery", dependencies=[rate_limit("order_edit", 30, 60)])
async def edit_my_delivery(oid: int, body: DeliveryChangeIn, request: Request, db: DB, tenant: CurrentTenant,
                           customer: CurrentCustomer, idem_key: idem.IdemKey = None):
    """Клиент меняет желаемую дату и/или способ и адрес доставки."""
    scope = f"odlv:c{customer.id}:o{oid}"
    after: list[str] = []

    async def go():
        o, r, t = await _actionable(db, customer, oid)
        mode = _mode_for(o, r, {"delivery"})
        p = await plan_delivery(db, customer, o, body)
        if mode == "direct":
            done = apply_delivery(o, p)
            h = await _history(db, o, "Клиент " + "; ".join(done))
            for line in done:
                system_message(db, o, f"Клиент {line}")
            await audit(db, o.tenant_id, None, "order.delivery.customer", "order", o.id,
                        {"customer": customer.id, "done": done}, request)
            await db.commit()
            after.append(f"cedit:{h.id}")
        else:
            rq = await _save_request(db, o, customer, "delivery", p)
            system_message(db, o, "Клиент просит изменить: " + "; ".join(delivery_lines(p)))
            await db.commit()
            after.append(f"creq:{rq.id}:{rq.payload['v']}")
        await events.publish(o.tenant_id, o.customer_id, o.id, "order")

    await _run(scope, idem_key, oid, go)
    for k in after:
        await _notify(oid, k)
    return await _client_view(db, tenant, customer, oid)


async def cancel_by_customer(db, customer: Customer, oid: int) -> str | None:
    """Отмена заказа клиентом по правилам. Возвращает событие для уведомления (или None — уже отменён)."""
    o, r, _ = await _actionable(db, customer, oid)
    if o.status == "cancelled":  # повторное нажатие — заказ уже отменён
        return None
    mode = rules.mode(o, r, "cancel")
    if mode is None:
        if not rules.in_work(o):
            raise HTTPException(409, "Заказ уже собирают — для отмены свяжитесь с менеджером в чате")
        raise HTTPException(409, "Заказ уже в работе у менеджера — для отмены свяжитесь с ним в чате")
    if mode == "direct":
        await service.set_status(db, o, "cancelled", staff=None, source="customer", comment="Отменён клиентом")
        if rq := await pending(db, o.id, lock=True):
            rq.status, rq.decided_at, rq.comment = "rejected", utcnow(), "Заказ отменён клиентом"
        system_message(db, o, "Клиент отменил заказ")
        await db.commit()
        return "status"
    existing = await pending(db, o.id)
    if existing and (existing.payload or {}).get("cancel"):
        return None  # уже просит отменить
    rq = await _save_request(db, o, customer, "cancel", True)
    system_message(db, o, "Клиент просит отменить заказ")
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "order")
    return f"creq:{rq.id}:{rq.payload['v']}"


@router.delete("/orders/{oid}/change-request")
async def withdraw_request(oid: int, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    """Клиент передумал — отзывает свой открытый запрос."""
    o, _, _ = await _actionable(db, customer, oid)
    rq = await pending(db, o.id, lock=True)
    if rq:
        rq.status, rq.decided_at, rq.comment = "rejected", utcnow(), "Отозван клиентом"
        system_message(db, o, "Клиент отозвал запрос на изменение")
        await db.commit()
        await events.publish(o.tenant_id, o.customer_id, o.id, "order")
    return await _client_view(db, tenant, customer, oid)


# ---------------- Менеджер ----------------

class DecideIn(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


async def _staff_request(db, tenant, staff, oid: int, rid: int) -> tuple[Order, OrderChangeRequest]:
    from app.orders.admin import _order

    o = await _order(db, tenant, oid, lock=True, staff=staff)
    rq = (await db.execute(select(OrderChangeRequest).where(
        OrderChangeRequest.id == rid, OrderChangeRequest.order_id == o.id).with_for_update())).scalar_one_or_none()
    if not rq:
        raise HTTPException(404, "Запрос не найден")
    if rq.status != "pending":
        raise HTTPException(409, f"Запрос уже {STATUSES.get(rq.status, rq.status)}")
    return o, rq


@admin_router.post("/orders/{oid}/change-requests/{rid}/apply")
async def apply_request(oid: int, rid: int, body: DecideIn, request: Request, db: DB, tenant: CurrentTenant,
                        staff: SalesStaff):
    """Применить запрос клиента: заказ ещё в работе (не собирается), цены новых позиций — по текущему прайсу."""
    from app.orders.admin import _order_detail

    o, rq = await _staff_request(db, tenant, staff, oid, rid)
    if why := block_reason(o):
        raise HTTPException(409, why)
    p = rq.payload or {}
    done: list[str] = []
    status_changed = False
    if p.get("cancel"):
        status_changed = await service.set_status(db, o, "cancelled", staff=staff, source="admin",
                                                  comment="Отменён по просьбе клиента")
        done.append("заказ отменён")
    else:
        old = float(o.total)
        if p.get("items"):
            done += await apply_items(db, tenant, o, p["items"])
        if p.get("delivery"):
            done += apply_delivery(o, p["delivery"])
        db.add(OrderStatusHistory(order_id=o.id, from_status=o.status, to_status=o.status, staff_user_id=staff.id,
                                  source="admin", comment=(f"Применён запрос клиента: {old:.2f} → {float(o.total):.2f} ₽. "
                                                           + "; ".join(done))[:1000]))
    rq.status, rq.decided_at, rq.decided_by = "applied", utcnow(), staff.id
    rq.comment = (body.comment or "").strip() or None
    system_message(db, o, "Менеджер применил запрос клиента: " + ("; ".join(done) or "без изменений")
                   + (f". {rq.comment}" if rq.comment else ""), staff)
    await audit(db, tenant.id, staff.id, "order.change_request.apply", "order", o.id, {"request": rq.id, "done": done}, request)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "items")
    # отмена — клиент узнает обычным уведомлением о статусе «Отменён», без второго сообщения
    await _notify(o.id, "status" if status_changed else f"cres:{rq.id}")
    return await _order_detail(db, tenant, o)


@admin_router.post("/orders/{oid}/change-requests/{rid}/reject")
async def reject_request(oid: int, rid: int, body: DecideIn, request: Request, db: DB, tenant: CurrentTenant,
                         staff: SalesStaff):
    from app.orders.admin import _order_detail

    o, rq = await _staff_request(db, tenant, staff, oid, rid)
    rq.status, rq.decided_at, rq.decided_by = "rejected", utcnow(), staff.id
    rq.comment = (body.comment or "").strip() or None
    system_message(db, o, "Менеджер отклонил запрос клиента" + (f": {rq.comment}" if rq.comment else ""), staff)
    await audit(db, tenant.id, staff.id, "order.change_request.reject", "order", o.id, {"request": rq.id}, request)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "order")
    await _notify(o.id, f"cres:{rq.id}")
    return await _order_detail(db, tenant, o)


async def pending_ids(db, order_ids: list[int]) -> set[int]:
    """Заказы с открытым запросом клиента — метка в списке CRM."""
    if not order_ids:
        return set()
    return set((await db.execute(select(OrderChangeRequest.order_id).where(
        OrderChangeRequest.order_id.in_(order_ids), OrderChangeRequest.status == "pending"))).scalars())


async def staff_view(db, o: Order) -> dict | None:
    r = await latest(db, o.id)
    if not r:
        return None
    c = await db.get(Customer, r.customer_id) if r.customer_id else None
    return request_out(r, o, staff=True, who=(c.name if c else None) or (o.contact or {}).get("name"))


async def client_can(db, o: Order, customer: Customer, ctx) -> dict:
    """Что клиент может сделать сам: {items_add, items_remove, cancel, delivery} → direct | request | None."""
    from app.customers import orgs

    if not orgs.can_act_on_order(customer.id, ctx, o):
        return {a: None for a in ("items_add", "items_remove", "cancel", "delivery")}
    t = await db.get(Tenant, o.tenant_id)
    return rules.describe(o, await rules.for_order(db, t, o))
