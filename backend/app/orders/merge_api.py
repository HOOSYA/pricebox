"""«Дописать в открытый заказ» при оформлении корзины.

Если у клиента уже есть заказ того же вида (обычный / предзаказ того же круга) на ту же желаемую дату и тот же
способ получения и адрес (в ИП — тот же адрес организации), заказ ещё «Новый» и правила менеджера разрешают
клиенту сразу добавлять позиции (rules.mode(..., "items_add") == "direct") и предлагать дописывание
(rules["merge_open"]), — на шаге оформления клиент выбирает: дописать корзину в этот заказ или оформить отдельно.

GET  /api/cart/merge   — кандидаты (без побочных эффектов: адреса не сохраняются).
POST /api/cart/merge   — дописать корзину в заказ. Под блокировкой строки заказа правила проверяются заново:
                          менеджер успел принять — 409 merge_unavailable, клиент оформляет отдельным заказом.
Цены — из актуального прайса (для предзаказа — как при оформлении предзаказа); тот же товар по той же цене —
количество складывается (не больше MAX_QTY), по другой цене — отдельной строкой. Ключ повтора — тот же, что
у оформления корзины: повтор после обрыва связи не дописывает второй раз (ключ хранится в журнале действий).
"""
import re
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app.core.audit import audit
from app.core.deps import DB, CurrentCustomer, CurrentTenant, rate_limit
from app.core.security import utcnow
from app.customers import access, orgs
from app.models import AuditLog, Customer, Order, OrderItem, OrderStatusHistory, Tenant
from app.models.orders import ITEM_STATUSES
from app.orders import delivery as delivery_mod, rules, service
from app.orders.items import rub, system_message

router = APIRouter(prefix="/api/cart", tags=["orders"])
ACTION = "order.merge_client"
MAX_CANDIDATES = 5


# ---------------- Совпадение заказа с оформляемой корзиной ----------------

def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().replace("ё", "е").split())


class Target(BaseModel):
    """Что клиент оформляет: вид, дата и получение (как в теле POST /orders)."""
    kind: str = Field(default="order", pattern="^(order|preorder)$")
    desired_date: date | None = None
    delivery: delivery_mod.DeliveryIn | None = None


def same_delivery(o: Order, d: delivery_mod.DeliveryIn | None, ctx: orgs.Ctx | None) -> bool:
    od = o.delivery or {}
    if d is None or not od.get("type"):
        return d is None and not od.get("type")
    if od.get("type") != d.type:
        return False
    if ctx:  # ИП: заказ всегда для адреса организации — сравниваем адрес (точку)
        return bool(d.point_id) and o.point_id == d.point_id
    if d.type == "pickup":
        return True
    if d.point_id and od.get("point_id") == d.point_id:
        return True
    return bool(_norm(d.address)) and _norm(od.get("address")) == _norm(d.address)


def _round(tenant: Tenant, kind: str) -> tuple[bool, str | None]:
    """(приём открыт, круг предзаказа)."""
    if kind != "preorder":
        return True, None
    from app.orders import preorder as pre

    st = pre.state(tenant)
    return bool(st["open"]), st["round"]


def matches(o: Order, t: Target, ctx: orgs.Ctx | None, pre_round: str | None) -> bool:
    return ((o.kind or "order") == t.kind and o.desired_date == t.desired_date
            and (t.kind != "preorder" or o.preorder_round == pre_round) and same_delivery(o, t.delivery, ctx))


def allowed(o: Order, r: dict) -> bool:
    return bool(r.get("merge_open")) and rules.mode(o, r, "items_add") == "direct"


def _mine_cond(customer: Customer, ctx: orgs.Ctx | None, t: Target):
    """Чьи заказы подходят: свои (вне ИП); в ИП — видимые клиенту заказы этого адреса организации."""
    if not ctx:
        return [Order.customer_id == customer.id, Order.org_id.is_(None)]
    pid = t.delivery.point_id if t.delivery else None
    return [Order.org_id == ctx.org.id, Order.point_id == (pid or -1), orgs.order_cond(customer.id, ctx)]


async def candidates(db, tenant: Tenant, customer: Customer, t: Target) -> list[Order]:
    ctx = await orgs.ctx_of(db, customer.id)
    is_open, pre_round = _round(tenant, t.kind)
    if not is_open:
        return []
    if t.kind == "order" and not (await service.ordering_for(db, tenant, customer))["open"]:
        return []
    date_cond = Order.desired_date == t.desired_date if t.desired_date else Order.desired_date.is_(None)
    rows = (await db.execute(select(Order).where(
        Order.tenant_id == tenant.id, Order.status == "new", Order.wh_state.is_(None), Order.kind == t.kind, date_cond,
        *_mine_cond(customer, ctx, t)).order_by(Order.id.desc()).limit(50))).scalars().all()
    out = []
    for o in rows:
        if matches(o, t, ctx, pre_round) and allowed(o, await rules.for_order(db, tenant, o)):
            out.append(o)
        if len(out) >= MAX_CANDIDATES:
            break
    return out


def candidate_out(o: Order) -> dict:
    return {"id": o.id, "number": o.number, "total": float(o.total), "kind": o.kind or "order",
            "positions": len([it for it in o.items if it.status != "removed"]), "desired_date": o.desired_date,
            "created_at": o.created_at, "delivery": delivery_mod.short(o.delivery)}


@router.get("/merge", dependencies=[rate_limit("merge", 120, 60)])
async def merge_candidates(db: DB, tenant: CurrentTenant, customer: CurrentCustomer,
                           kind: str = Query("order", pattern="^(order|preorder)$"), desired_date: date | None = None,
                           type: str | None = Query(None, pattern="^(internal|pickup|external)$"),
                           point_id: int | None = None, address: str | None = Query(None, max_length=1000)):
    """Открытые заказы, в которые можно дописать корзину (пусто — обычное оформление)."""
    await access.require_open(db, tenant, customer)
    d = delivery_mod.DeliveryIn(type=type, point_id=point_id, address=address) if type else None
    rows = await candidates(db, tenant, customer, Target(kind=kind, desired_date=desired_date, delivery=d))
    return {"items": [candidate_out(o) for o in rows]}


# ---------------- Дописать корзину в заказ ----------------

class LineIn(BaseModel):
    product_id: int
    qty: int = Field(ge=1, le=service.MAX_QTY)


class CustomIn(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    qty: int = Field(ge=1, le=service.MAX_QTY)
    unit: str = Field(default="pack", pattern="^(pack|piece)$")


class MergeIn(Target):
    order_id: int
    items: list[LineIn] = Field(default_factory=list, max_length=service.MAX_LINES)
    custom: list[CustomIn] = Field(default_factory=list, max_length=service.MAX_CUSTOM)
    comment: str | None = Field(default=None, max_length=2000)
    expected_total: Decimal | None = Field(default=None, ge=0)
    idempotency_key: str = Field(min_length=8, max_length=64)

    @field_validator("idempotency_key")
    @classmethod
    def _key(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", v):
            raise ValueError("bad key")
        return v


def _unavailable(message: str) -> HTTPException:
    return HTTPException(409, {"code": "merge_unavailable", "message": message})


async def _done_before(db, tenant_id: int, key: str) -> int | None:
    """Эта корзина уже дописана (повтор после обрыва) — id заказа."""
    row = (await db.execute(select(AuditLog.entity_id).where(
        AuditLog.tenant_id == tenant_id, AuditLog.action == ACTION,
        AuditLog.data["key"].astext == key).limit(1))).scalar_one_or_none()
    return int(row) if row else None


def _qty_word(unit: str | None, pack_qty: int | None) -> str:
    return "шт." if unit == "piece" and not pack_qty else "уп."


def add_lines(o: Order, lines: list[service.Line], custom: list[tuple[str, int, str]]) -> tuple[list[str], list[OrderItem]]:
    """Добавляет позиции в заказ; возвращает (описания для истории и чата, новые строки заказа)."""
    live = [it for it in o.items if it.status != "removed"]
    if len(live) + len(lines) + len(custom) > service.MAX_LINES:
        raise HTTPException(422, f"Не больше {service.MAX_LINES} позиций в одном заказе")
    by_pid = {(it.product_id, it.unit_price): it for it in live if it.product_id}
    by_title = {_norm(it.title): it for it in live if it.product_id is None}
    added: list[str] = []
    new: list[OrderItem] = []
    for l in lines:
        it = by_pid.get((l.product.id, l.unit_price))
        if it is not None:
            it.qty = min(service.MAX_QTY, it.qty + l.qty)
        else:
            it = OrderItem(product_id=l.product.id, title=l.product.title, pack_qty=l.pi.pack_qty, price_unit=l.pi.price_unit,
                           unit_price=l.unit_price, qty=l.qty, line_total=l.total, image_key=service._image_key(l.product))
            o.items.append(it)
            new.append(it)
            by_pid[(l.product.id, l.unit_price)] = it
        added.append(f"«{l.product.title}» +{l.qty} уп.")
    for t, n, u in custom:
        it = by_title.get(_norm(t))
        if it is not None and it.price_unit == u:
            it.qty = min(service.MAX_QTY, it.qty + n)
        else:
            it = OrderItem(product_id=None, title=t, pack_qty=None, price_unit=u, unit_price=Decimal(0), qty=n,
                           line_total=Decimal(0))
            o.items.append(it)
            new.append(it)
            by_title[_norm(t)] = it
        added.append(f"«{t}» +{n} {_qty_word(u, None)}")
    return added, new


async def _view(db, tenant: Tenant, o: Order, merged: bool) -> dict:
    await db.refresh(o)
    return {**service.client_view(service.order_out(o), tenant), "merged": merged}


@router.post("/merge", dependencies=[rate_limit("order", 20, 600)])
async def merge_into_order(body: MergeIn, request: Request, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    await access.require_open(db, tenant, customer)
    # Блокировки в том же порядке, что при оформлении (арендатор → заказ): одна версия прайса, без взаимоблокировок
    await service._lock_tenant(db, tenant.id)
    # повтор той же корзины (ответ потерялся): уже дописано — или уже оформлено отдельным заказом
    if (oid := await _done_before(db, tenant.id, body.idempotency_key)) is not None:
        o, _ = await orgs.visible_order(db, customer, oid)
        return await _view(db, tenant, o, True)
    sep = (await db.execute(select(Order).where(
        Order.tenant_id == tenant.id, Order.idempotency_key == body.idempotency_key))).scalar_one_or_none()
    if sep is not None:
        if sep.customer_id != customer.id:
            raise HTTPException(409, "Повторите оформление заказа")
        return await _view(db, tenant, sep, False)

    o, ctx = await orgs.visible_order(db, customer, body.order_id, lock=True)
    is_open, pre_round = _round(tenant, body.kind)
    if body.kind == "preorder" and not is_open:
        from app.orders import preorder as pre

        st = pre.state(tenant)
        raise HTTPException(409, {"code": "preorder_closed", "message": st["message"] or "Предзаказ сейчас закрыт",
                                  "preorder": st})
    if body.kind == "order":
        await service.ensure_ordering_open(db, tenant, customer)
    mine = (o.org_id == ctx.org.id) if ctx else (o.customer_id == customer.id and o.org_id is None)
    if not mine:
        raise _unavailable("В этот заказ дописать нельзя — оформите отдельным заказом")
    if not matches(o, body, ctx, pre_round):
        raise _unavailable(f"Заказ №{o.number} на другую дату или адрес — оформите отдельным заказом")
    if not allowed(o, await rules.for_order(db, tenant, o)):
        what = "Менеджер уже принял заказ" if o.status != "new" else "Дописать в заказ сейчас нельзя"
        raise _unavailable(f"{what} №{o.number} — оформите корзину отдельным заказом")

    custom = [(" ".join(x.title.split())[:200], x.qty, x.unit) for x in body.custom if len(x.title.strip()) >= 2]
    if custom and body.kind != "preorder":
        raise HTTPException(422, "Свои позиции можно добавить только в предзаказ")
    wanted = [(x.product_id, x.qty) for x in body.items]
    if not wanted and not custom:
        raise HTTPException(422, "Корзина пуста")
    await db.refresh(tenant)
    lines, missing = await (service.preorder_lines if body.kind == "preorder" else service.price_lines)(db, tenant, wanted)
    total = sum((l.total for l in lines), Decimal(0))
    if missing or not (lines or custom) or (
            body.expected_total is not None and abs(service.q2(body.expected_total) - service.q2(total)) > Decimal("0.05")):
        q = {"version_id": None if body.kind == "preorder" else tenant.current_price_version_id,
             "lines": [service.line_out(l) for l in lines], "missing": missing, "total": float(total)}
        raise HTTPException(409, {"code": "cart_changed",
                                  "message": "Цены или наличие изменились — проверьте корзину", "quote": q})

    old_total = float(o.total)
    added, new = add_lines(o, lines, custom)
    marks = await service.supply_marks(db, tenant.id, [l.product.id for l in lines])
    marked = []
    for it in new:  # новые позиции с товаром, который закупка уже отметила, — сразу с отметкой (как при оформлении)
        if m := marks.get(it.product_id):
            it.status, it.status_note = m.status, m.note
            marked.append(it)
    service.recalc(o)
    from app.orders.warehouse import resync

    resync(o)
    o.updated_at = utcnow()
    comment = (body.comment or "").strip()
    text = "Клиент дописал: " + ", ".join(added)
    hist = OrderStatusHistory(order_id=o.id, from_status=o.status, to_status=o.status, source="customer",
                              comment=(f"{text} (сумма {rub(old_total)} → {rub(o.total)})")[:1000])
    db.add(hist)
    await db.flush()
    system_message(db, o, text + (f"\nКомментарий: {comment}" if comment else ""))
    if service.marks_shown(tenant):
        for it in marked:
            system_message(db, o, f"«{it.title}»: {ITEM_STATUSES[it.status].lower()}"
                                      + (f" — {it.status_note}" if it.status_note else ""))
    await audit(db, tenant.id, None, ACTION, "order", o.id,
                {"key": body.idempotency_key, "customer_id": customer.id, "added": added,
                 "from": old_total, "to": float(o.total)}, request)
    customer.last_seen_at = utcnow()
    hid = hist.id
    await db.commit()
    from app.orders import events
    from app.orders.router import notify

    await events.publish(o.tenant_id, o.customer_id, o.id, "items")
    await notify(o.id, f"added:{hid}")
    return await _view(db, tenant, o, True)
