"""Общий чат клиента и магазина.

Диалог один на клиента: и с сайта, и из Telegram. Сообщение может быть «по заказу №…» (order_id) —
из таких сообщений складывается отрывок переписки, который хранится вместе с заказом и виден в его карточке.
Метку ставит тот, кто пишет (выбор заказа над полем ввода); если не выбрал — сервер подставляет единственный
активный заказ клиента. Менеджер может перепривязать сообщение к другому заказу или снять метку.
"""
from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.models import Order, OrderMessage, StaffUser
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


def out(m: OrderMessage, names: dict[int, str], numbers: dict[int, int]) -> dict:
    return {"id": m.id, "author": m.author, "text": m.text, "at": m.created_at, "read": m.read_at is not None,
            "by": names.get(m.staff_user_id) if m.author == "staff" else None,
            "attachments": m.attachments or [], "kind": m.kind or "text", "source": m.source or "web",
            "order_id": m.order_id, "order_number": numbers.get(m.order_id) if m.order_id else None}


async def page(db: AsyncSession, customer_id: int, before: int = 0, after: int = 0, limit: int = PAGE) -> tuple[list[OrderMessage], bool]:
    """Сообщения диалога по возрастанию id. before — подгрузка истории вверх, after — новые."""
    q = select(OrderMessage).where(OrderMessage.customer_id == customer_id)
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
    return [out(m, names, nums) for m in rows]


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
    """К какому заказу отнести сообщение без явной метки: единственный активный заказ клиента."""
    ids = list((await db.execute(select(Order.id).where(Order.customer_id == customer_id, Order.status.in_(ACTIVE))
                                 .limit(2))).scalars())
    return ids[0] if len(ids) == 1 else None


async def check_order(db: AsyncSession, customer_id: int, order_id: int | None) -> Order | None:
    if not order_id:
        return None
    o = await db.get(Order, order_id)
    if not o or o.customer_id != customer_id:
        raise HTTPException(422, "Заказ не относится к этому клиенту")
    return o


def add(db: AsyncSession, tenant_id: int, customer_id: int, author: str, text: str, *, staff: StaffUser | None = None,
        attachments: list | None = None, order_id: int | None = None, source: str = "web", kind: str = "text") -> OrderMessage:
    text = (text or "").strip()
    if not text and not attachments:
        raise HTTPException(422, "Пустое сообщение")
    m = OrderMessage(tenant_id=tenant_id, customer_id=customer_id, order_id=order_id, author=author,
                     staff_user_id=staff.id if staff else None, text=text[:MAX_MESSAGE], attachments=attachments or [],
                     source=source, kind=kind)
    db.add(m)
    return m
