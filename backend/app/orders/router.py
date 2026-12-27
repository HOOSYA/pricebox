import logging
import re
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select

from app.core import idem
from app.core.deps import DB, CurrentCustomer, CurrentTenant, OptCustomer, rate_limit
from app.core.queue import enqueue
from app.customers import access
from app.customers.phone import normalize_phone
from app.models import Order
from app.orders import delivery as delivery_mod, service

log = logging.getLogger("orders")
router = APIRouter(prefix="/api", tags=["orders"])


class LineIn(BaseModel):
    product_id: int
    qty: int = Field(ge=1, le=service.MAX_QTY)


class CustomIn(BaseModel):
    """Своя позиция предзаказа: чего нет в каталоге — клиент описывает словами, цену назовёт менеджер."""
    title: str = Field(min_length=2, max_length=200)
    qty: int = Field(ge=1, le=service.MAX_QTY)
    unit: str = Field(default="pack", pattern="^(pack|piece)$")


class QuoteIn(BaseModel):
    items: list[LineIn] = Field(max_length=service.MAX_LINES)
    preorder: bool = False


class OrderIn(BaseModel):
    items: list[LineIn] = Field(default_factory=list, max_length=service.MAX_LINES)
    custom: list[CustomIn] = Field(default_factory=list, max_length=service.MAX_CUSTOM)
    name: str = Field(min_length=1, max_length=200)
    phone: str = Field(min_length=5, max_length=32)
    company: str | None = Field(default=None, max_length=200)
    comment: str | None = Field(default=None, max_length=2000)
    desired_date: date | None = None
    expected_total: Decimal | None = Field(default=None, ge=0)
    idempotency_key: str = Field(min_length=8, max_length=64)
    kind: str = Field(default="order", pattern="^(order|preorder)$")
    delivery: delivery_mod.DeliveryIn | None = None

    @field_validator("idempotency_key")
    @classmethod
    def _key(cls, v: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", v):
            raise ValueError("bad key")
        return v


async def notify(order_id: int, kind: str) -> None:
    """Уведомление уходит фоном; сбой очереди не ломает оформление — заказ уже сохранён."""
    try:
        await enqueue("notify_order", order_id, kind)
    except Exception:  # noqa: BLE001
        log.exception("не удалось поставить уведомление по заказу %s в очередь", order_id)


@router.post("/cart/quote", dependencies=[rate_limit("quote", 120, 60)])
async def cart_quote(body: QuoteIn, db: DB, tenant: CurrentTenant, customer: OptCustomer):
    """Актуальные цены и наличие для корзины (клиент сверяет со своим снимком)."""
    await access.require_open(db, tenant, customer)
    return await service.quote(db, tenant, [(x.product_id, x.qty) for x in body.items], preorder=body.preorder)


@router.get("/ordering")
async def ordering(db: DB, tenant: CurrentTenant, customer: OptCustomer):
    """Открыт ли сейчас приём заказов для этого клиента (общее окно магазина и окно его менеджера)."""
    return await service.ordering_for(db, tenant, customer)


@router.post("/orders", status_code=201, dependencies=[rate_limit("order", 20, 600)])
async def create_order(body: OrderIn, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    await access.require_open(db, tenant, customer)
    phone = normalize_phone(body.phone)
    if not phone:
        raise HTTPException(422, "Проверьте номер телефона")
    contact = {"name": body.name.strip(), "phone": phone, "company": (body.company or "").strip() or None,
               "email": customer.email}
    existing = (await db.execute(select(Order.id).where(
        Order.tenant_id == tenant.id, Order.idempotency_key == body.idempotency_key))).scalar_one_or_none()
    dlv = None if existing else await delivery_mod.resolve(db, customer, body.delivery)
    order, created = await service.create_order(
        db, tenant, customer, items=[(x.product_id, x.qty) for x in body.items], contact=contact,
        comment=(body.comment or "").strip() or None, desired_date=body.desired_date,
        idempotency_key=body.idempotency_key, expected_total=body.expected_total, kind=body.kind,
        custom=[(x.title, x.qty, x.unit) for x in body.custom], delivery=dlv,
    )
    await db.commit()
    await db.refresh(order)
    if created:
        await notify(order.id, "new")
    return service.client_view(service.order_out(order), tenant)


@router.get("/orders")
async def my_orders(db: DB, tenant: CurrentTenant, customer: CurrentCustomer, limit: int = Query(20, ge=1, le=50), offset: int = Query(0, ge=0)):
    base = select(Order).where(Order.customer_id == customer.id)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar()
    rows = (await db.execute(base.order_by(Order.id.desc()).limit(limit).offset(offset))).scalars().all()
    from app.orders.items import unread

    un = await unread(db, [o.id for o in rows], "customer")
    return {"items": [{**service.client_view(service.order_out(o), tenant), "unread": un.get(o.id, 0)} for o in rows], "total": total}


async def _mine(db, customer, oid: int) -> Order:
    o = await db.get(Order, oid)
    if not o or o.customer_id != customer.id:
        raise HTTPException(404, "Заказ не найден")
    return o


@router.get("/orders/{oid}")
async def my_order(oid: int, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    o = await _mine(db, customer, oid)
    hist, _ = await service.history_out(db, o.id)
    d = service.client_view(service.order_out(o), tenant)
    d["history"] = [{"to": h["to"], "at": h["at"]} for h in hist if h["from"] != h["to"]]
    from app.orders.items import unread

    d["unread"] = (await unread(db, [o.id], "customer")).get(o.id, 0)
    from app.orders import feedback
    from app.core.security import utcnow
    from datetime import timedelta

    from app.models import Tenant
    from app.modules import enabled

    fb = enabled(await db.get(Tenant, o.tenant_id), "feedback")
    d["can_claim"] = fb and await feedback.claim_window(db, o)
    d["can_rate"] = fb and o.status == "done" and (
        not o.rated_at or utcnow() - o.rated_at <= timedelta(days=feedback.RATING_EDIT_DAYS))
    d["claim_reasons"] = feedback.CLAIM_REASONS
    return d


@router.post("/orders/{oid}/cancel")
async def cancel_my_order(oid: int, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    # Блокируем строку: менеджер может принять заказ в ту же секунду — иначе отмена «перезапишет» принятый заказ
    o = (await db.execute(select(Order).where(Order.id == oid).with_for_update())).scalar_one_or_none()
    if not o or o.customer_id != customer.id:
        raise HTTPException(404, "Заказ не найден")
    if o.status == "cancelled":  # повторное нажатие — заказ уже отменён
        return service.client_view(service.order_out(o), tenant)
    if o.status != "new":
        raise HTTPException(409, "Заказ уже в работе у менеджера — для отмены свяжитесь с ним")
    await service.set_status(db, o, "cancelled", staff=None, source="customer", comment="Отменён клиентом")
    await db.commit()
    await db.refresh(o)
    await notify(o.id, "status")
    return service.client_view(service.order_out(o), tenant)


@router.post("/orders/{oid}/repeat")
async def repeat_order(oid: int, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    """Повторить заказ: позиции прошлого заказа по ценам текущего прайса (чего нет — в missing)."""
    await access.require_open(db, tenant, customer)
    o = await _mine(db, customer, oid)
    wanted = [(it.product_id, it.qty) for it in o.items if it.product_id]
    q = await service.quote(db, tenant, wanted)
    gone = {it.product_id for it in o.items if it.product_id is None} | set(q["missing"])
    q["missing_titles"] = [it.title for it in o.items if it.product_id is None or it.product_id in gone]
    return q


# ---------------- Позиции, чат и события для клиента ----------------

class DecisionIn(BaseModel):
    accept: bool


@router.post("/orders/{oid}/items/{iid}/decision")
async def decide_replacement(oid: int, iid: int, body: DecisionIn, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    """Клиент соглашается на замену позиции или отказывается (тогда позиция убирается из заказа)."""
    from app.orders import events, items

    o = (await db.execute(select(Order).where(Order.id == oid).with_for_update())).scalar_one_or_none()
    if not o or o.customer_id != customer.id:
        raise HTTPException(404, "Заказ не найден")
    it = items.find_item(o, iid)
    items.decide(db, o, it, body.accept)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "items")
    await notify(o.id, f"decision:{iid}:{'yes' if body.accept else 'no'}")
    return await my_order(oid, db, tenant, customer)


@router.get("/orders/{oid}/messages")
async def my_messages(oid: int, db: DB, customer: CurrentCustomer, after: int = Query(0, ge=0)):
    from app.orders import events, items

    o = await _mine(db, customer, oid)
    if await items.mark_read(db, o.id, "customer"):
        await db.commit()
        await events.publish(o.tenant_id, None, o.id, "read")
    return {"items": [items.message_out(m, await _names(db, o.tenant_id)) for m in await items.messages(db, o.id, after)]}


async def _names(db, tenant_id: int) -> dict[int, str]:
    from app.models import StaffUser

    return {s.id: (s.name or "Менеджер") for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant_id))).scalars()}


class MessageIn(BaseModel):
    text: str = Field(default="", max_length=2000)
    attachments: list[dict] = Field(default_factory=list, max_length=6)


@router.post("/orders/{oid}/messages", status_code=201, dependencies=[rate_limit("chat", 30, 60)])
async def send_my_message(oid: int, body: MessageIn, db: DB, customer: CurrentCustomer, idem_key: idem.IdemKey = None):
    from app.models import OrderMessage
    from app.orders import events, items

    from app.orders.feedback import clean_attachments

    o = await _mine(db, customer, oid)
    scope = f"msg:c{customer.id}"
    # повтор после обрыва — отдаём уже сохранённое сообщение
    if (mid := await idem.begin(scope, idem_key)) and (old := await db.get(OrderMessage, mid)) and old.order_id == o.id:
        return items.message_out(old)
    try:
        m = items.add_message(db, o, "customer", body.text, attachments=clean_attachments(body.attachments, o))
        await items.mark_read(db, o.id, "customer")
        await db.flush()
        out = items.message_out(m)
        await db.commit()
    except BaseException:
        await idem.fail(scope, idem_key)
        raise
    await idem.done(scope, idem_key, out["id"])
    await events.publish(o.tenant_id, o.customer_id, o.id, "message")
    await notify(o.id, f"chat:{out['id']}")
    return out


@router.get("/me/events")
async def my_events(db: DB, customer: CurrentCustomer):
    """Поток событий клиента: статусы, позиции и сообщения его заказов обновляются без перезагрузки."""
    from app.orders import events

    cid = customer.id
    await db.close()
    return events.stream(f"ev:c:{cid}")
