"""Заказы: расчёт по актуальному прайсу на сервере, оформление, статусы, редактирование.

Цены из корзины клиента никогда не используются — только как «ожидаемая сумма» для проверки,
что клиент видел актуальные цены. Сумма заказа считается по текущей опубликованной версии прайса.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.catalog.public import media_url
from app.core.security import utcnow
from app.models import (
    AuthIdentity, Customer, Order, OrderItem, OrderMessage, OrderNote, OrderStatusHistory, PriceItem, Product, StaffUser,
    SupplyMark, Tenant,
)
from app.models.orders import ITEM_PROBLEMS, ITEM_STATUSES, ORDER_STATUSES
from app.orders import team

FIRST_NUMBER = 1
MAX_LINES = 200
MAX_QTY = 999
CENT = Decimal("0.01")

# Допустимые переходы. Завершённый и отменённый заказ можно только вернуть в работу (owner/admin).
TRANSITIONS: dict[str, set[str]] = {
    "new": {"accepted", "processing", "awaiting", "cancelled"},
    "accepted": {"processing", "awaiting", "assembled", "done", "cancelled"},
    "processing": {"accepted", "awaiting", "assembled", "done", "cancelled"},
    "awaiting": {"accepted", "processing", "assembled", "done", "cancelled"},
    "assembled": {"processing", "awaiting", "done", "cancelled"},
    "done": {"processing"},
    "cancelled": {"new", "accepted"},
}
CLOSED = {"done", "cancelled"}
ACTIVE = {"new", "accepted", "processing", "awaiting", "assembled"}


def q2(x) -> Decimal:
    return Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)


def pack_price(pi: PriceItem) -> Decimal | None:
    """Цена одной единицы заказа (упаковки/банча). Совпадает с расчётом на клиенте (format.ts packPrice)."""
    if pi.price_per_pack is not None:
        return q2(pi.price_per_pack)
    if pi.price_per_stem is not None and pi.pack_qty:
        return q2(pi.price_per_stem * pi.pack_qty)
    if pi.price_per_stem is not None:
        return q2(pi.price_per_stem)
    return None


def _image_key(p: Product) -> str | None:
    if not p.images:
        return None
    im = p.images[0]
    from app.catalog import images

    return images.variant(im.variants, im.storage_key, "thumb")


@dataclass
class Line:
    product: Product
    pi: PriceItem
    qty: int
    unit_price: Decimal

    @property
    def total(self) -> Decimal:
        return q2(self.unit_price * self.qty)


async def price_lines(db: AsyncSession, tenant: Tenant, wanted: list[tuple[int, int]]) -> tuple[list[Line], list[int]]:
    """Позиции по текущему прайсу. Возвращает (строки, id товаров, которых нет в прайсе)."""
    vid = tenant.current_price_version_id
    qty: dict[int, int] = {}
    for pid, n in wanted:
        qty[pid] = min(MAX_QTY, qty.get(pid, 0) + int(n))
    if not vid or not qty:
        return [], list(qty)
    rows = (await db.execute(
        select(Product, PriceItem).join(PriceItem, PriceItem.product_id == Product.id)
        .where(Product.tenant_id == tenant.id, PriceItem.version_id == vid, Product.id.in_(list(qty)),
               Product.hidden.is_(False))
    )).all()
    found = {p.id: (p, pi) for p, pi in rows}
    lines, missing = [], []
    for pid, n in qty.items():
        if pid not in found or n <= 0:
            if n > 0:
                missing.append(pid)
            continue
        p, pi = found[pid]
        up = pack_price(pi)
        if up is None:
            missing.append(pid)
            continue
        lines.append(Line(p, pi, n, up))
    return lines, missing


async def preorder_lines(db: AsyncSession, tenant: Tenant, wanted: list[tuple[int, int]]) -> tuple[list[Line], list[int]]:
    """Позиции предзаказа: любая карточка полного каталога, цена — из последнего прайса, где она была.
    Карточка без известной цены (или цены в предзаказе скрыты) — цена 0, её назовёт менеджер."""
    from app.orders import preorder as pre

    qty: dict[int, int] = {}
    for pid, n in wanted:
        qty[pid] = min(MAX_QTY, qty.get(pid, 0) + int(n))
    if not qty:
        return [], []
    lp, on, conds = pre.pool(tenant)
    rows = (await db.execute(select(Product, lp).outerjoin(lp, on).where(*conds, Product.id.in_(list(qty))))).all()
    found = {p.id: (p, pi) for p, pi in rows}
    show = pre.settings_of(tenant)["show_prices"]
    lines, missing = [], []
    for pid, n in qty.items():
        if n <= 0:
            continue
        if pid not in found:
            missing.append(pid)
            continue
        p, pi = found[pid]
        if pi is None:
            pi = PriceItem(product_id=p.id, pack_qty=p.pack_qty, price_unit=p.price_unit or "stem")
        up = (pack_price(pi) if show else None) or Decimal(0)
        lines.append(Line(p, pi, n, up))
    return lines, missing


MAX_DISCOUNT = Decimal(15)
MAX_CUSTOM = 30  # своих позиций в одном предзаказе


def max_discount(tenant: Tenant | None) -> Decimal:
    """Потолок персональной скидки (%), по умолчанию 15."""
    try:
        v = Decimal(str((tenant.settings or {}).get("max_discount", MAX_DISCOUNT))) if tenant else MAX_DISCOUNT
    except Exception:  # noqa: BLE001
        v = MAX_DISCOUNT
    return min(Decimal(90), max(Decimal(0), v))


def clamp_discount(tenant: Tenant | None, pct) -> Decimal:
    return q2(min(max_discount(tenant), max(Decimal(0), Decimal(str(pct or 0)))))


def with_discount(subtotal: Decimal, pct) -> Decimal:
    return q2(Decimal(subtotal) * (Decimal(100) - Decimal(str(pct or 0))) / Decimal(100))


def line_out(l: Line) -> dict:
    return {
        "product_id": l.product.id, "title": l.product.title, "image": media_url(_image_key(l.product)),
        "pack_qty": l.pi.pack_qty, "price_unit": l.pi.price_unit,
        "price_per_stem": float(l.pi.price_per_stem) if l.pi.price_per_stem is not None else None,
        "unit_price": float(l.unit_price), "qty": l.qty, "line_total": float(l.total),
    }


async def quote(db: AsyncSession, tenant: Tenant, wanted: list[tuple[int, int]], preorder: bool = False) -> dict:
    lines, missing = await (preorder_lines if preorder else price_lines)(db, tenant, wanted)
    return {
        "version_id": None if preorder else tenant.current_price_version_id,
        "lines": [line_out(l) for l in lines],
        "missing": missing,
        "total": float(sum((l.total for l in lines), Decimal(0))),
    }


async def _lock_tenant(db: AsyncSession, tenant_id: int) -> Tenant:
    """Блокировка строки арендатора: сериализует выдачу номеров и проверку ключа идемпотентности."""
    return (await db.execute(select(Tenant).where(Tenant.id == tenant_id).with_for_update())).scalar_one()


async def next_number(db: AsyncSession, tenant: Tenant) -> int:
    """Сквозной счётчик в настройках арендатора (строка заблокирована): номера удалённых заказов не переиспользуются."""
    cur = (await db.execute(select(func.max(Order.number)).where(Order.tenant_id == tenant.id))).scalar() or 0
    seq = int((tenant.settings or {}).get("order_seq") or 0)
    n = max(cur, seq, FIRST_NUMBER - 1) + 1
    tenant.settings = {**(tenant.settings or {}), "order_seq": n}
    return n


def validate_desired_date(d: date | None) -> None:
    if d is None:
        return
    today = datetime.now(team.TZ).date()  # «сегодня» магазина (Москва), а не UTC: с 00:00 до 03:00 они расходятся
    if d < today:
        raise HTTPException(422, "Желаемая дата не может быть в прошлом")
    if d > today + timedelta(days=90):
        raise HTTPException(422, "Желаемая дата — не позже чем через 90 дней")


async def active_manager_id(db: AsyncSession, customer: Customer) -> int | None:
    if not customer.manager_id:
        return None
    m = await db.get(StaffUser, customer.manager_id)
    return m.id if m and m.is_active else None


async def adopt_orphan_orders(db: AsyncSession, customer_ids: list[int]) -> None:
    """Заказы, оформленные, пока у клиента не было менеджера, переходят к его менеджеру (любой статус).

    Вызывать после того, как клиенту (клиентам) проставили manager_id. Чужие заказы не трогает:
    только ``manager_id IS NULL``.
    """
    ids = [i for i in customer_ids if i]
    if not ids:
        return
    await db.flush()
    mgr = (select(Customer.manager_id).where(Customer.id == Order.customer_id)
           .where(Customer.manager_id.is_not(None)).scalar_subquery())
    await db.execute(update(Order).where(Order.customer_id.in_(ids), Order.manager_id.is_(None),
                                         Order.customer_id.in_(select(Customer.id).where(
                                             Customer.id.in_(ids), Customer.manager_id.is_not(None))))
                     .values(manager_id=mgr).execution_options(synchronize_session=False))


async def ordering_for(db: AsyncSession, tenant: Tenant, customer: Customer | None) -> dict:
    from app.orders.team import ordering_state

    mid = await active_manager_id(db, customer) if customer else None
    return ordering_state(tenant, await db.get(StaffUser, mid) if mid else None)


async def ensure_ordering_open(db: AsyncSession, tenant: Tenant, customer: Customer) -> None:
    st = await ordering_for(db, tenant, customer)
    if not st["open"]:
        raise HTTPException(409, {"code": "ordering_closed", "message": st["message"], "ordering": st})


async def org_chat_common(db: AsyncSession, tenant: Tenant, manager_id: int | None) -> bool:
    """Чат нового заказа ИП по умолчанию в общем чате (rules.org_chat == "common")."""
    from app.orders import rules

    return rules.merged(tenant, await db.get(StaffUser, manager_id) if manager_id else None)["org_chat"] == "common"


async def create_order(
    db: AsyncSession, tenant: Tenant, customer: Customer, *, items: list[tuple[int, int]], contact: dict,
    comment: str | None, desired_date: date | None, idempotency_key: str, expected_total: Decimal | None,
    delivery=None,
    kind: str = "order", custom: list[tuple[str, int, str]] | None = None, org=None,
) -> tuple[Order, bool]:
    """Создаёт заказ. Возвращает (заказ, создан_сейчас). Повтор с тем же ключом отдаёт уже созданный заказ."""
    await _lock_tenant(db, tenant.id)
    existing = (await db.execute(select(Order).where(
        Order.tenant_id == tenant.id, Order.idempotency_key == idempotency_key))).scalar_one_or_none()
    if existing:
        if existing.customer_id != customer.id:
            raise HTTPException(409, "Повторите оформление заказа")
        return existing, False
    if callable(delivery):  # снимок доставки строится после проверки ключа (может сохранить новую точку клиента)
        delivery = await delivery()

    custom = [(" ".join(t.split())[:200], n, u) for t, n, u in custom or [] if len(t.strip()) >= 2]
    if custom and kind != "preorder":
        raise HTTPException(422, "Свои позиции можно добавить только в предзаказ")
    if len(custom) > MAX_CUSTOM:
        raise HTTPException(422, f"Не больше {MAX_CUSTOM} своих позиций")
    if not items and not custom:
        raise HTTPException(422, "Корзина пуста")
    if len(items) > MAX_LINES:
        raise HTTPException(422, f"Не больше {MAX_LINES} позиций в одном заказе")
    validate_desired_date(desired_date)
    if kind != "preorder" and isinstance(delivery, dict):
        from app.orders.delivery import check_date

        check_date(tenant, delivery.get("type"), desired_date)
    pre_round = None
    if kind == "preorder":
        from app.orders import preorder as pre

        st = pre.state(tenant)
        if not st["open"]:
            raise HTTPException(409, {"code": "preorder_closed", "message": st["message"] or "Предзаказ сейчас закрыт",
                                      "preorder": st})
        pre_round = st["round"]
    else:
        await ensure_ordering_open(db, tenant, customer)

    # Читаем прайс после блокировки: публикация нового прайса тоже меняет строку арендатора,
    # поэтому заказ считается строго по одной целостной версии.
    await db.refresh(tenant)
    lines, missing = await (preorder_lines if kind == "preorder" else price_lines)(db, tenant, items)
    total = sum((l.total for l in lines), Decimal(0))
    if missing or not (lines or custom) or (expected_total is not None and abs(q2(expected_total) - q2(total)) > Decimal("0.05")):
        q = {"version_id": None if kind == "preorder" else tenant.current_price_version_id,
             "lines": [line_out(l) for l in lines], "missing": missing, "total": float(total)}
        raise HTTPException(409, {"code": "cart_changed",
                                  "message": "Цены или наличие изменились — проверьте корзину", "quote": q})

    from app.customers import orgs

    # в ИП скидка одна на организацию — скидка владельца
    disc = clamp_discount(tenant, (await orgs.pricing_customer(db, org, customer)).discount_pct)
    mid = await active_manager_id(db, customer)
    order = Order(
        tenant_id=tenant.id, number=await next_number(db, tenant), customer_id=customer.id, status="new",
        contact=contact, comment=comment, desired_date=desired_date, subtotal=q2(total),
        delivery=delivery, discount_pct=disc,
        total=with_discount(total, disc), kind=kind, preorder_round=pre_round,
        price_version_id=None if kind == "preorder" else tenant.current_price_version_id, idempotency_key=idempotency_key,
        manager_id=mid,  # заказ сразу уходит закреплённому менеджеру
        org_id=org.org.id if org else None, point_id=(delivery or {}).get("point_id") if org else None,
        # ИП: ветка адреса или сразу в общем чате — как настроил менеджер клиента (или компания)
        chat_in_common=bool(org) and await org_chat_common(db, tenant, mid),
    )
    order.items = [
        OrderItem(product_id=l.product.id, title=l.product.title, pack_qty=l.pi.pack_qty, price_unit=l.pi.price_unit,
                  unit_price=l.unit_price, qty=l.qty, line_total=l.total, image_key=_image_key(l.product))
        for l in lines
    ] + [  # своих позиций нет в каталоге: без карточки и цены, цену поставит менеджер в заказе
        OrderItem(product_id=None, title=t, pack_qty=None, price_unit=u, unit_price=Decimal(0), qty=n, line_total=Decimal(0))
        for t, n, u in custom
    ]
    marks = await supply_marks(db, tenant.id, [l.product.id for l in lines])
    for it in order.items:  # закупка уже отметила товар (не приехал, брак, пересорт) — позиция сразу с отметкой
        if m := marks.get(it.product_id):
            it.status, it.status_note = m.status, m.note
    db.add(order)
    await db.flush()
    db.add(OrderStatusHistory(order_id=order.id, from_status=None, to_status="new", source="customer"))
    for it in order.items if marks_shown(tenant) else ():
        if it.product_id in marks:
            db.add(OrderMessage(tenant_id=order.tenant_id, customer_id=order.customer_id, order_id=order.id, author="system",
                                org_id=order.org_id, text=(
                f"«{it.title}»: {ITEM_STATUSES[it.status].lower()}" + (f" — {it.status_note}" if it.status_note else ""))))

    # Контакты из заказа дополняют профиль: в следующий раз вводить их не придётся
    if not customer.name and contact.get("name"):
        customer.name = contact["name"]
    if not customer.phone and contact.get("phone"):
        customer.phone = contact["phone"]
    if not customer.company and contact.get("company"):
        customer.company = contact["company"]
    customer.last_seen_at = utcnow()
    return order, True


async def set_status(
    db: AsyncSession, order: Order, to: str, *, staff: StaffUser | None, source: str, comment: str | None = None,
) -> bool:
    """Меняет статус с записью в историю. Возвращает False, если статус уже такой (повторное нажатие)."""
    if to not in ORDER_STATUSES:
        raise HTTPException(422, "Неизвестный статус")
    if order.status == to:
        return False
    if to not in TRANSITIONS.get(order.status, set()):
        raise HTTPException(409, f"Нельзя перевести заказ из «{ORDER_STATUSES[order.status]}» в «{ORDER_STATUSES[to]}»")
    if order.status in CLOSED and (staff is None or not team.is_senior(staff)):
        raise HTTPException(403, "Вернуть закрытый заказ в работу может только администратор")
    db.add(OrderStatusHistory(order_id=order.id, from_status=order.status, to_status=to,
                              staff_user_id=staff.id if staff else None, source=source, comment=comment))
    order.status = to
    order.updated_at = utcnow()
    return True


async def supply_marks(db: AsyncSession, tenant_id: int, product_ids: list[int]) -> dict[int, SupplyMark]:
    if not product_ids:
        return {}
    rows = (await db.execute(select(SupplyMark).where(
        SupplyMark.tenant_id == tenant_id, SupplyMark.product_id.in_(product_ids)))).scalars()
    return {m.product_id: m for m in rows}


def recalc(order: Order) -> None:
    """Сумма заказа — без убранных позиций (не приехал и клиент отказался от замены и т.п.)."""
    for it in order.items:
        it.line_total = q2(it.unit_price * it.qty)
    order.subtotal = q2(sum((it.line_total for it in order.items if it.status != "removed"), Decimal(0)))
    order.total = with_discount(order.subtotal, order.discount_pct)


async def telegram_of(db: AsyncSession, customer_ids: list[int]) -> dict[int, dict]:
    if not customer_ids:
        return {}
    rows = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id.in_(customer_ids), AuthIdentity.provider == "telegram"))).scalars()
    return {i.customer_id: {"id": i.provider_uid, "username": (i.data or {}).get("username")} for i in rows}


def item_out(it: OrderItem) -> dict:
    return {
        "id": it.id, "product_id": it.product_id, "title": it.title, "pack_qty": it.pack_qty,
        "price_unit": it.price_unit, "unit_price": float(it.unit_price), "qty": it.qty,
        "line_total": float(it.line_total), "image": media_url(it.image_key),
        "status": it.status or "ok", "status_label": ITEM_STATUSES.get(it.status or "ok", it.status),
        "status_note": it.status_note, "replacement": _replacement_out(it.replacement),
    }


def _replacement_out(r: dict | None) -> dict | None:
    if not r:
        return None
    out = {k: r.get(k) for k in ("state", "product_id", "title", "pack_qty", "price_unit", "unit_price", "qty", "line_total", "note", "reason")}
    out["image"] = media_url(r.get("image_key"))
    if r.get("original"):
        out["original_title"] = r["original"].get("title")
    return out


def marks_shown(tenant: Tenant | None) -> bool:
    """Показывать ли клиенту отметки закупки («не приехал», «брак», «пересорт»). По умолчанию — нет:
    клиент видит позицию «в заказе», пока менеджер не предложит замену или не уберёт её."""
    return bool(tenant and (tenant.settings or {}).get("show_item_marks"))


def client_view(d: dict, tenant: Tenant | None) -> dict:
    """Заказ глазами клиента: без отметок закупки, если они скрыты в настройках."""
    if marks_shown(tenant):
        return d
    d["problems"] = 0
    for it in d.get("items") or []:
        if it["status"] in ITEM_PROBLEMS:
            it.update(status="ok", status_label=ITEM_STATUSES["ok"], status_note=None)
        if it.get("replacement"):
            it["replacement"]["reason"] = None
    return d


from app.orders.delivery import delivery_out  # noqa: E402


def order_out(o: Order, *, telegram: dict | None = None, full: bool = True) -> dict:
    d = {
        "id": o.id, "number": o.number, "status": o.status, "status_label": ORDER_STATUSES.get(o.status, o.status),
        "created_at": o.created_at, "updated_at": o.updated_at, "total": float(o.total),
        "subtotal": float(o.subtotal if o.subtotal is not None else o.total), "discount_pct": float(o.discount_pct or 0),
        "kind": o.kind or "order", "preorder_round": o.preorder_round,
        "contact": o.contact or {}, "comment": o.comment, "desired_date": o.desired_date,
        "customer_id": o.customer_id, "positions": len([it for it in o.items if it.status != "removed"]), "telegram": telegram,
        "decisions": sum(1 for it in o.items if it.status == "replace" and (it.replacement or {}).get("state") == "proposed"),
        "problems": sum(1 for it in o.items if it.status in ("check", "missing", "quality", "missort")),
        "rating": o.rating, "rating_comment": o.rating_comment, "rated_at": o.rated_at,
        "claim_status": o.claim_status, "claim_at": o.claim_at,
        "delivery": delivery_out(o.delivery),
    }
    if o.org_id:  # заказ ИП: адрес организации и ветка чата
        d.update(org_id=o.org_id, point_id=o.point_id, chat_in_common=bool(o.chat_in_common))
    if full:
        d["items"] = [item_out(it) for it in sorted(o.items, key=lambda x: x.id or 0)]
    return d


async def history_out(db: AsyncSession, order_id: int) -> tuple[list[dict], list[dict]]:
    hist = (await db.execute(select(OrderStatusHistory).where(OrderStatusHistory.order_id == order_id)
                             .order_by(OrderStatusHistory.id))).scalars().all()
    notes = (await db.execute(select(OrderNote).where(OrderNote.order_id == order_id)
                              .order_by(OrderNote.id))).scalars().all()
    # только авторы этих записей — а не все сотрудники всех магазинов
    ids = {x.staff_user_id for x in (*hist, *notes) if x.staff_user_id}
    staff = {s.id: s.name or s.email for s in (await db.execute(
        select(StaffUser).where(StaffUser.id.in_(ids)))).scalars()} if ids else {}
    return (
        [{"from": h.from_status, "to": h.to_status, "at": h.created_at, "source": h.source, "comment": h.comment,
          "by": staff.get(h.staff_user_id)} for h in hist],
        [{"id": n.id, "text": n.text, "at": n.created_at, "by": staff.get(n.staff_user_id)} for n in notes],
    )
