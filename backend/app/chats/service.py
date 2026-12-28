"""Общий чат клиента и магазина.

Диалог один на клиента: и с сайта, и из Telegram. Сообщение может быть «по заказу №…» (order_id) —
из таких сообщений складывается отрывок переписки, который хранится вместе с заказом и виден в его карточке.
Метку ставит тот, кто пишет (выбор заказа над полем ввода); если не выбрал — сервер подставляет единственный
активный заказ клиента. Менеджер может перепривязать сообщение к другому заказу или снять метку.

ИП (app.customers.orgs): у организации одна запись в списке чатов менеджера, внутри — общий чат ИП (org_id, без
order_id) и ветки заказов (order_id). Сообщение клиента хранит автора (customer_id — кто из людей ИП написал).
"""
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.models import Customer, Order, OrderMessage, StaffUser
from app.orders.service import ACTIVE

MAX_MESSAGE = 2000
PAGE = 60


async def staff_names(db: AsyncSession, tenant_id: int) -> dict[int, str]:
    return {s.id: s.name or "Менеджер" for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant_id))).scalars()}


async def order_numbers(db: AsyncSession, ids: set[int]) -> dict[int, int]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return dict((await db.execute(select(Order.id, Order.number).where(Order.id.in_(ids)))).all())


async def people_names(db: AsyncSession, rows: list[OrderMessage]) -> dict[int, str]:
    """Имена людей ИП — авторов сообщений (в ИП пишут несколько человек)."""
    ids = {m.customer_id for m in rows if m.org_id and m.author == "customer"}
    if not ids:
        return {}
    return {i: n or "Без имени" for i, n in (await db.execute(select(Customer.id, Customer.name).where(Customer.id.in_(ids)))).all()}


def out(m: OrderMessage, names: dict[int, str], numbers: dict[int, int], people: dict[int, str] | None = None) -> dict:
    d = {"id": m.id, "author": m.author, "text": m.text, "at": m.created_at, "read": m.read_at is not None,
         "by": names.get(m.staff_user_id) if m.author == "staff" else None,
         "attachments": m.attachments or [], "kind": m.kind or "text", "source": m.source or "web",
         "order_id": m.order_id, "order_number": numbers.get(m.order_id) if m.order_id else None}
    if m.org_id and m.author == "customer":
        d["who"] = (people or {}).get(m.customer_id)
        d["customer_id"] = m.customer_id
    return d


async def page(db: AsyncSession, customer_id: int, before: int = 0, after: int = 0, limit: int = PAGE,
               cond=None) -> tuple[list[OrderMessage], bool]:
    """Сообщения диалога по возрастанию id. before — подгрузка истории вверх, after — новые.
    cond — своя выборка (чаты ИП: общий чат или ветка заказа) вместо диалога клиента."""
    q = select(OrderMessage).where(cond if cond is not None else OrderMessage.customer_id == customer_id)
    if after:
        rows = list((await db.execute(q.where(OrderMessage.id > after).order_by(OrderMessage.id).limit(500))).scalars())
        return rows, False
    if before:
        q = q.where(OrderMessage.id < before)
    rows = list((await db.execute(q.order_by(OrderMessage.id.desc()).limit(limit + 1))).scalars())
    more = len(rows) > limit
    return list(reversed(rows[:limit])), more


async def render(db: AsyncSession, tenant_id: int, rows: list[OrderMessage]) -> list[dict]:
    names = await staff_names(db, tenant_id)
    nums = await order_numbers(db, {m.order_id for m in rows})
    people = await people_names(db, rows)
    return [out(m, names, nums, people) for m in rows]


async def mark_read(db: AsyncSession, customer_id: int, reader: str) -> int:
    """Прочитать весь диалог. reader: staff — сообщения клиента; customer — ответы магазина."""
    other = ["customer"] if reader == "staff" else ["staff", "system"]
    res = await db.execute(update(OrderMessage).where(
        OrderMessage.customer_id == customer_id, OrderMessage.author.in_(other), OrderMessage.read_at.is_(None))
        .values(read_at=utcnow()))
    return res.rowcount or 0


async def unread_for_customer(db: AsyncSession, customer_id: int) -> int:
    return await db.scalar(select(func.count()).where(
        OrderMessage.customer_id == customer_id, OrderMessage.author.in_(["staff", "system"]),
        OrderMessage.read_at.is_(None))) or 0


async def active_orders(db: AsyncSession, customer_ids: list[int]) -> dict[int, list[Order]]:
    res: dict[int, list[Order]] = {}
    if customer_ids:
        for o in (await db.execute(select(Order).where(Order.customer_id.in_(customer_ids), Order.status.in_(ACTIVE))
                                   .order_by(Order.id.desc()))).scalars():
            res.setdefault(o.customer_id, []).append(o)
    return res


async def default_order(db: AsyncSession, customer_id: int) -> int | None:
    """К какому заказу отнести сообщение без явной метки: единственный активный заказ клиента.
    В ИП — никакому: без выбора ветки сообщение уходит в общий чат организации."""
    from app.customers import orgs

    if await orgs.org_id_of(db, customer_id):
        return None
    ids = list((await db.execute(select(Order.id).where(Order.customer_id == customer_id, Order.status.in_(ACTIVE))
                                 .limit(2))).scalars())
    return ids[0] if len(ids) == 1 else None


async def check_order(db: AsyncSession, customer_id: int, order_id: int | None, org_id: int | None = None) -> Order | None:
    if not order_id:
        return None
    o = await db.get(Order, order_id)
    if not o or (o.customer_id != customer_id and not (org_id and o.org_id == org_id)):
        raise HTTPException(422, "Заказ не относится к этому клиенту")
    return o


def add(db: AsyncSession, tenant_id: int, customer_id: int, author: str, text: str, *, staff: StaffUser | None = None,
        attachments: list | None = None, order_id: int | None = None, source: str = "web", kind: str = "text",
        org_id: int | None = None) -> OrderMessage:
    text = (text or "").strip()
    if not text and not attachments:
        raise HTTPException(422, "Пустое сообщение")
    m = OrderMessage(tenant_id=tenant_id, customer_id=customer_id, order_id=order_id, author=author, org_id=org_id,
                     staff_user_id=staff.id if staff else None, text=text[:MAX_MESSAGE], attachments=attachments or [],
                     source=source, kind=kind)
    db.add(m)
    return m
