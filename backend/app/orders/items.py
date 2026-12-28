"""Позиции заказа «не доехали»: отметка проблемы, замена или снятие, решение клиента; чат по заказу.

Жизненный цикл позиции:
  ok ──(закупка/менеджер)──▶ check | missing | quality | missort
     ──(менеджер)──▶ replace (предложена замена) ──(клиент)──▶ replaced  |  removed (отказался)
     ──(менеджер)──▶ removed (убрана из заказа)
  Любую позицию менеджер может вернуть в ok (если замена уже принята — вернётся исходный товар).
Сумма заказа считается без убранных позиций.
"""
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.models import Order, OrderItem, OrderMessage, StaffUser, Tenant
from app.models.orders import ITEM_PROBLEMS, ITEM_STATUSES
from app.orders import service

MAX_MESSAGE = 2000


def rub(x) -> str:
    s = f"{float(x):,.2f}".replace(",", " ").replace(".00", "")
    return s.replace(".", ",") + " ₽"


def find_item(o: Order, iid: int) -> OrderItem:
    it = next((x for x in o.items if x.id == iid), None)
    if not it:
        raise HTTPException(404, "Позиция заказа не найдена")
    return it


def _editable(o: Order) -> None:
    if o.status in service.CLOSED:
        raise HTTPException(409, "Заказ закрыт — сначала верните его в работу")


def system_message(db: AsyncSession, o: Order, text: str, staff: StaffUser | None = None) -> None:
    db.add(OrderMessage(tenant_id=o.tenant_id, customer_id=o.customer_id, order_id=o.id, author="system", org_id=o.org_id,
                        staff_user_id=staff.id if staff else None, text=text[:MAX_MESSAGE]))


def mark(db: AsyncSession, o: Order, it: OrderItem, status: str, note: str | None, staff: StaffUser,
         tenant: Tenant | None = None) -> None:
    """Отметка закупки/менеджера: проблема с позицией или «всё в порядке»."""
    _editable(o)
    if status not in ITEM_PROBLEMS + ("ok",):
        raise HTTPException(422, "Неизвестный статус позиции")
    if it.status in ("replaced",) and status != "ok":
        raise HTTPException(409, "Позиция уже заменена по согласию клиента")
    if it.status == "removed" and status != "ok":  # иначе убранная позиция молча вернулась бы в сумму заказа
        raise HTTPException(409, "Позиция убрана из заказа — сначала верните её")
    if status == "ok":
        return restore(db, o, it, staff, silent=it.status in ITEM_PROBLEMS and not service.marks_shown(tenant))
    it.status, it.status_note = status, (note or "").strip() or None
    if it.replacement and it.replacement.get("state") == "proposed":
        it.replacement = None  # новая отметка отменяет прежнее предложение
    service.recalc(o)
    o.updated_at = utcnow()
    if service.marks_shown(tenant):  # иначе отметка видна только сотрудникам
        system_message(db, o, f"«{it.title}»: {ITEM_STATUSES[status].lower()}" + (f" — {it.status_note}" if it.status_note else ""), staff)


async def propose(db: AsyncSession, tenant: Tenant, o: Order, it: OrderItem, product_id: int, qty: int,
                  note: str | None, staff: StaffUser) -> None:
    """Менеджер предлагает замену из актуального прайса; клиент подтверждает или отказывается."""
    _editable(o)
    if it.status == "replaced":
        raise HTTPException(409, "Позиция уже заменена")
    lines, missing = await service.price_lines(db, tenant, [(product_id, qty)])
    if missing or not lines:
        raise HTTPException(409, "Этого товара нет в актуальном прайсе")
    l = lines[0]
    it.replacement = {
        "state": "proposed", "product_id": l.product.id, "title": l.product.title, "pack_qty": l.pi.pack_qty,
        "price_unit": l.pi.price_unit, "unit_price": float(l.unit_price), "qty": l.qty, "line_total": float(l.total),
        "image_key": service._image_key(l.product), "note": (note or "").strip() or None,
        "reason": it.status if it.status in ITEM_PROBLEMS else None, "by": staff.id,
    }
    it.status = "replace"
    o.updated_at = utcnow()
    system_message(db, o, f"Предложена замена: «{it.title}» → «{l.product.title}», {l.qty} уп. на {rub(l.total)}"
                   + (f". {it.replacement['note']}" if it.replacement["note"] else ""), staff)


def remove(db: AsyncSession, o: Order, it: OrderItem, note: str | None, staff: StaffUser | None, by_client: bool = False) -> None:
    _editable(o)
    it.status, it.status_note = "removed", (note or "").strip() or it.status_note
    if it.replacement and it.replacement.get("state") == "proposed":
        it.replacement = {**it.replacement, "state": "declined"}
    service.recalc(o)
    o.updated_at = utcnow()
    who = "Клиент отказался от замены — позиция убрана" if by_client else "Позиция убрана из заказа"
    system_message(db, o, f"{who}: «{it.title}»" + (f" — {note}" if note and not by_client else ""), staff)


def restore(db: AsyncSession, o: Order, it: OrderItem, staff: StaffUser, silent: bool = False) -> None:
    """Вернуть позицию в заказ как было (в т.ч. откатить принятую замену к исходному товару)."""
    _editable(o)
    rep = it.replacement or {}
    if it.status == "replaced" and rep.get("original"):
        from app.orders.warehouse import reset_item

        reset_item(it)
        orig = rep["original"]
        it.product_id, it.title, it.pack_qty, it.price_unit = orig["product_id"], orig["title"], orig["pack_qty"], orig["price_unit"]
        it.unit_price, it.qty, it.image_key = Decimal(str(orig["unit_price"])), orig["qty"], orig.get("image_key")
    it.status, it.status_note, it.replacement = "ok", None, None
    service.recalc(o)
    _resync(o)
    o.updated_at = utcnow()
    if not silent:
        system_message(db, o, f"«{it.title}» снова в заказе", staff)


def decide(db: AsyncSession, o: Order, it: OrderItem, accept: bool) -> None:
    """Решение клиента по предложенной замене."""
    _editable(o)
    rep = it.replacement or {}
    if it.status != "replace" or rep.get("state") != "proposed":
        raise HTTPException(409, "Замена уже не актуальна — обновите страницу")
    if not accept:
        return remove(db, o, it, None, None, by_client=True)
    original = {"product_id": it.product_id, "title": it.title, "pack_qty": it.pack_qty, "price_unit": it.price_unit,
                "unit_price": float(it.unit_price), "qty": it.qty, "image_key": it.image_key}
    old_title = it.title
    it.product_id, it.title, it.pack_qty, it.price_unit = rep["product_id"], rep["title"], rep["pack_qty"], rep["price_unit"]
    it.unit_price, it.qty, it.image_key = Decimal(str(rep["unit_price"])), rep["qty"], rep.get("image_key")
    it.status, it.replacement = "replaced", {**rep, "state": "accepted", "original": original}
    from app.orders.warehouse import reset_item

    reset_item(it)  # собирать теперь другой товар
    service.recalc(o)
    _resync(o)
    o.updated_at = utcnow()
    system_message(db, o, f"Клиент согласился на замену: «{old_title}» → «{it.title}»")


def _resync(o: Order) -> None:
    from app.orders.warehouse import resync

    resync(o)


def pending_decisions(o: Order) -> int:
    return sum(1 for it in o.items if it.status == "replace" and (it.replacement or {}).get("state") == "proposed")


# ---------------- Чат ----------------

def message_out(m: OrderMessage, staff_names: dict[int, str] | None = None, people: dict[int, str] | None = None) -> dict:
    d = {"id": m.id, "author": m.author, "text": m.text, "at": m.created_at, "read": m.read_at is not None,
         "by": (staff_names or {}).get(m.staff_user_id) if m.author == "staff" else None,
         "attachments": m.attachments or [], "kind": m.kind or "text"}
    if m.org_id and m.author == "customer":  # в ИП пишут разные люди — кто именно
        d["who"] = (people or {}).get(m.customer_id)
        d["customer_id"] = m.customer_id
    return d


async def messages(db: AsyncSession, order_id: int, after: int = 0) -> list[OrderMessage]:
    return list((await db.execute(select(OrderMessage).where(OrderMessage.order_id == order_id, OrderMessage.id > after)
                                  .order_by(OrderMessage.id).limit(500))).scalars())


async def mark_read(db: AsyncSession, order_id: int, reader: str) -> int:
    """Отметить прочитанными сообщения другой стороны. reader: customer | staff."""
    other = ["staff", "system"] if reader == "customer" else ["customer"]
    res = await db.execute(update(OrderMessage).where(OrderMessage.order_id == order_id, OrderMessage.author.in_(other),
                                                      OrderMessage.read_at.is_(None)).values(read_at=utcnow()))
    return res.rowcount or 0


async def unread(db: AsyncSession, order_ids: list[int], reader: str) -> dict[int, int]:
    if not order_ids:
        return {}
    other = ["staff", "system"] if reader == "customer" else ["customer"]
    return dict((await db.execute(select(OrderMessage.order_id, func.count()).where(
        OrderMessage.order_id.in_(order_ids), OrderMessage.author.in_(other), OrderMessage.read_at.is_(None))
        .group_by(OrderMessage.order_id))).all())


def add_message(db: AsyncSession, o: Order, author: str, text: str, staff: StaffUser | None = None,
                attachments: list | None = None, kind: str = "text", writer_id: int | None = None) -> OrderMessage:
    """writer_id — кто из людей ИП написал (в ветку чужого заказа может писать владелец или «все адреса»)."""
    text = (text or "").strip()
    if not text and not attachments:
        raise HTTPException(422, "Пустое сообщение")
    cid = writer_id if (writer_id and author == "customer" and o.org_id) else o.customer_id
    m = OrderMessage(tenant_id=o.tenant_id, customer_id=cid, order_id=o.id, author=author, org_id=o.org_id,
                     staff_user_id=staff.id if staff else None, text=text[:MAX_MESSAGE],
                     attachments=attachments or [], kind=kind)
    db.add(m)
    return m
