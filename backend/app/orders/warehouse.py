"""Склад: стена заказов и сборка кладовщиком.

Кладовщик не видит цен, сумм, телефонов клиента и даты получения — только состав (упаковки × разбанчовка, сорт,
плантация, цвет, длина) и кто менеджер. Сборка («собирается», «собран») и отметки кладовщика видны только
менеджеру: отметку менеджер подтверждает — тогда её видит клиент; «Собран» менеджер подтверждает сменой статуса.
"""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.catalog.text import norm
from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, require_perm
from app.catalog.public import media_url
from app.models import Customer, Order, Product, StaffUser
from app.models.orders import ITEM_STATUSES, WH_MARKS
from app.orders.delivery import delivery_out
from app.orders import events, service
from app.orders.router import notify

router = APIRouter(prefix="/api/admin/warehouse", tags=["warehouse"])
Keeper = Depends(require_perm("warehouse"))

# На стене: принятые менеджером и ещё не завершённые; «Собран» (подтверждённый) — пока не завершён
WALL = ("accepted", "processing", "awaiting", "assembled")


def _live(it) -> bool:
    return it.status != "removed"


def _need(it) -> tuple[int, int | None, str, str | None]:
    """Что собирать: (упаковок, штук в упаковке, название, image_key) — с учётом принятой замены."""
    r = it.replacement or {}
    if it.status == "replaced" and r.get("state") == "accepted":
        return int(r.get("qty") or it.qty), r.get("pack_qty"), r.get("title") or it.title, r.get("image_key") or it.image_key
    return it.qty, it.pack_qty, it.title, it.image_key


_HANDLED = ("missing", "quality", "missort")


def _progress(o: Order) -> dict:
    live = [it for it in o.items if _live(it)]
    # отмечено: взято полностью, есть отметка склада или менеджер уже сообщил клиенту о проблеме с позицией
    done = sum(1 for it in live if (it.picked or 0) >= _need(it)[0] or it.wh_mark or it.status in _HANDLED)
    return {"total": len(live), "done": done, "marks": sum(1 for it in live if it.wh_mark)}


def resync(o: Order) -> None:
    """Состав заказа изменился после сборки (добавили позицию, увеличили количество, клиент принял замену):
    «Собран» кладовщика уже неправда — заказ возвращается в сборку, на стене видно, что добрать."""
    if o.wh_state == "picked":
        pr = _progress(o)
        if pr["done"] < pr["total"]:
            o.wh_state, o.wh_done_at = "picking", None


def reset_item(it) -> None:
    """Товар позиции сменился (замена принята или откачена): прежние «взял» и отметка склада к нему не относятся."""
    it.picked, it.wh_mark, it.wh_note, it.wh_qty = None, None, None, None


async def _names(db, tenant_id: int) -> dict[int, str]:
    return {s.id: (s.name or s.email) for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant_id))).scalars()}


def _shop(o: Order, c: Customer | None) -> str:
    ct = o.contact or {}
    return (c.company if c and c.company else None) or ct.get("company") or (c.name if c else None) or ct.get("name") or "Клиент"


def _brief(o: Order, c: Customer | None, names: dict[int, str]) -> dict:
    return {"id": o.id, "number": o.number, "status": o.status, "kind": o.kind, "shop": _shop(o, c),
            "manager": {"id": o.manager_id, "name": names.get(o.manager_id) if o.manager_id else None},
            "wh_state": o.wh_state, "wh_by": names.get(o.wh_by) if o.wh_by else None, "wh_by_id": o.wh_by,
            "wh_done_at": o.wh_done_at, "created_at": o.created_at, "progress": _progress(o),
            "delivery": delivery_out(o.delivery, contacts=False)}  # без контактов точки


@router.get("")
async def wall(db: DB, tenant: CurrentTenant, staff: StaffUser = Keeper):
    since = service.utcnow() - timedelta(days=2)
    rows = (await db.execute(select(Order).where(
        Order.tenant_id == tenant.id, Order.status.in_(WALL),
        or_(Order.status != "assembled", Order.wh_done_at.is_(None), Order.wh_done_at >= since))
        .order_by(Order.id))).scalars().all()
    custs = {c.id: c for c in (await db.execute(select(Customer).where(
        Customer.id.in_({o.customer_id for o in rows} or {0})))).scalars()}
    names = await _names(db, tenant.id)
    managers = sorted({(o.manager_id, names.get(o.manager_id) or "Без менеджера") for o in rows}, key=lambda x: x[1])
    return {"items": [_brief(o, custs.get(o.customer_id), names) for o in rows],
            "managers": [{"id": i, "name": n} for i, n in managers], "me": staff.id}


def _plantation(line: str, kind: str | None) -> str | None:
    """«роза аннирозес премиум» у вида «Роза» → «Аннирозес премиум»."""
    kw = set(norm(kind or "").split()) | {"роза", "розы", "кустовая", "группа", "стандартная", "экстра"}
    words = norm(line or "").split()[1:]  # первое слово заголовка — вид («альстрамерия экуанроз» → «экуанроз»)
    words = [w for w in words if w not in kw]
    return " ".join(words).capitalize() or None


async def _order(db, tenant, oid: int, lock: bool = False) -> Order:
    q = select(Order).where(Order.id == oid, Order.tenant_id == tenant.id)
    if lock:
        q = q.with_for_update()
    o = (await db.execute(q)).scalar_one_or_none()
    if not o or o.status not in WALL:
        raise HTTPException(404, "Заказа нет на складе — его ещё не принял менеджер или он уже завершён")
    return o


async def _detail(db, tenant, o: Order) -> dict:
    await db.refresh(o)
    names = await _names(db, tenant.id)
    c = await db.get(Customer, o.customer_id)
    pids = set()
    for it in o.items:
        pids.add(it.product_id)
        if (it.replacement or {}).get("product_id"):
            pids.add(it.replacement["product_id"])
    prods = {p.id: p for p in (await db.execute(select(Product).where(Product.id.in_(pids - {None} or {0})))).scalars()}
    items = []
    for pos, it in enumerate(o.items, 1):
        if not _live(it):
            continue
        qty, pack, title, img = _need(it)
        pid = (it.replacement or {}).get("product_id") if it.status == "replaced" else it.product_id
        p = prods.get(pid)
        a = (p.attributes or {}) if p else {}
        items.append({
            "id": it.id, "pos": pos, "title": title, "qty": qty, "pack_qty": pack, "image": media_url(img),
            "kind": p.kind if p else None, "variety": p.variety if p else None, "color": p.color if p else None,
            "length": p.stem_length_cm if p else None, "country": p.country if p else None,
            "plantation": _plantation(a.get("line") or "", p.kind if p else None),
            "picked": it.picked, "mark": it.wh_mark, "mark_label": WH_MARKS.get(it.wh_mark or ""),
            "mark_note": it.wh_note, "mark_qty": it.wh_qty,
            "replaced": it.status == "replaced", "waiting_client": it.status == "replace",
            "problem": it.status in ("missing", "quality", "missort", "check"),
            "problem_label": ITEM_STATUSES.get(it.status) if it.status in ("missing", "quality", "missort", "check") else None,
        })
    # обход склада: по виду, плантации и названию
    items.sort(key=lambda x: (x["kind"] or "яяя", x["plantation"] or "", x["title"]))
    return {**_brief(o, c, names), "items": items}


@router.get("/{oid}")
async def order(oid: int, db: DB, tenant: CurrentTenant, staff: StaffUser = Keeper):
    return await _detail(db, tenant, await _order(db, tenant, oid))


async def _changed(db, o: Order, notify_kind: str | None = None) -> None:
    await db.commit()
    await events.publish(o.tenant_id, None, o.id, "warehouse")  # клиенту — нет: сборку видит только менеджер
    if notify_kind:
        await notify(o.id, notify_kind)


def _take(o: Order, staff: StaffUser) -> None:
    if o.wh_state == "picked":
        raise HTTPException(409, "Заказ уже собран — чтобы изменить, нажмите «Вернуть в сборку»")
    if not o.wh_state:
        o.wh_state, o.wh_by, o.wh_started_at = "picking", staff.id, service.utcnow()
    elif o.wh_by is None:
        o.wh_by = staff.id


class StartIn(BaseModel):
    force: bool = False  # перехватить заказ у другого кладовщика


@router.post("/{oid}/start")
async def start(oid: int, body: StartIn, db: DB, tenant: CurrentTenant, staff: StaffUser = Keeper):
    o = await _order(db, tenant, oid, lock=True)
    if o.wh_state == "picking" and o.wh_by and o.wh_by != staff.id:
        if not body.force:
            raise HTTPException(409, {"code": "taken", "message": "Этот заказ уже собирает другой кладовщик"})
        o.wh_by = staff.id
    _take(o, staff)
    await _changed(db, o)
    return await _detail(db, tenant, o)


class PickIn(BaseModel):
    picked: int | None = Field(default=None, ge=0, le=service.MAX_QTY)  # None — снять отметку «взял»


@router.post("/{oid}/items/{iid}/pick")
async def pick(oid: int, iid: int, body: PickIn, db: DB, tenant: CurrentTenant, staff: StaffUser = Keeper):
    o = await _order(db, tenant, oid, lock=True)
    it = next((x for x in o.items if x.id == iid and _live(x)), None)
    if not it:
        raise HTTPException(404, "Позиция не найдена")
    _take(o, staff)
    it.picked = None if body.picked is None else min(body.picked, _need(it)[0])
    if body.picked is not None and body.picked >= _need(it)[0] and it.wh_mark == "short":
        it.wh_mark, it.wh_note, it.wh_qty = None, None, None  # добрал полностью — «взял меньше» уже не нужно
    await _changed(db, o)
    return await _detail(db, tenant, o)


class MarkIn(BaseModel):
    mark: str | None = Field(default=None, pattern="^(short|missing|quality|missort)$")  # None — снять отметку
    note: str | None = Field(default=None, max_length=500)
    qty: int | None = Field(default=None, ge=0, le=service.MAX_QTY)  # для «взял меньше»: сколько упаковок есть


@router.post("/{oid}/items/{iid}/mark")
async def mark(oid: int, iid: int, body: MarkIn, db: DB, tenant: CurrentTenant, staff: StaffUser = Keeper):
    o = await _order(db, tenant, oid, lock=True)
    it = next((x for x in o.items if x.id == iid and _live(x)), None)
    if not it:
        raise HTTPException(404, "Позиция не найдена")
    _take(o, staff)
    need = _need(it)[0]
    if body.mark == "short":
        if body.qty is None or body.qty >= need:
            raise HTTPException(422, f"Укажите, сколько упаковок есть — меньше {need}")
        it.picked, it.wh_qty = body.qty, body.qty
    elif body.mark:
        it.wh_qty = None
        if body.mark == "missing":
            it.picked = 0
    else:
        it.wh_qty = None
    it.wh_mark, it.wh_note = body.mark, (body.note or "").strip() or None
    await audit(db, tenant.id, staff.id, "warehouse.mark", "order", o.id, {"item": iid, "mark": body.mark})
    stamp = int(service.utcnow().timestamp())
    await _changed(db, o, f"wh:mark:{iid}:{stamp}" if body.mark else None)
    return await _detail(db, tenant, o)


@router.post("/{oid}/done")
async def done(oid: int, db: DB, tenant: CurrentTenant, staff: StaffUser = Keeper):
    o = await _order(db, tenant, oid, lock=True)
    pr = _progress(o)
    if pr["done"] < pr["total"]:
        raise HTTPException(409, f"Не отмечено позиций: {pr['total'] - pr['done']} — возьмите или поставьте отметку")
    if o.wh_state != "picked":
        _take(o, staff)
    o.wh_state, o.wh_done_at = "picked", service.utcnow()
    o.wh_by = o.wh_by or staff.id
    await audit(db, tenant.id, staff.id, "warehouse.done", "order", o.id, pr)
    await _changed(db, o, f"wh:done:{int(o.wh_done_at.timestamp())}")
    return await _detail(db, tenant, o)


@router.post("/{oid}/reopen")
async def reopen(oid: int, db: DB, tenant: CurrentTenant, staff: StaffUser = Keeper):
    o = await _order(db, tenant, oid, lock=True)
    if o.status == "assembled":
        raise HTTPException(409, "Менеджер уже подтвердил сборку — попросите его вернуть заказ в работу")
    o.wh_state, o.wh_done_at = "picking", None
    await _changed(db, o)
    return await _detail(db, tenant, o)


async def wh_counts(db, tenant_id: int, scope: list) -> dict:
    """Для менеджера: собранные кладовщиком (ждут подтверждения) и отметки склада на проверке."""
    from app.models import OrderItem

    picked = (await db.execute(select(Order).where(
        Order.tenant_id == tenant_id, *scope, Order.wh_state == "picked",
        Order.status.in_(("accepted", "processing", "awaiting"))).order_by(Order.wh_done_at).limit(5))).scalars().all()
    picked_n = await db.scalar(select(func.count()).select_from(Order).where(
        Order.tenant_id == tenant_id, *scope, Order.wh_state == "picked", Order.status.in_(("accepted", "processing", "awaiting"))))
    marks = (await db.execute(select(Order, func.count(OrderItem.id), func.min(Order.wh_started_at)).join(
        OrderItem, OrderItem.order_id == Order.id).where(
        Order.tenant_id == tenant_id, *scope, OrderItem.wh_mark.is_not(None), Order.status.in_(WALL))
        .group_by(Order.id).order_by(Order.id).limit(5))).all()
    marks_n = await db.scalar(select(func.count(func.distinct(Order.id))).select_from(Order).join(
        OrderItem, OrderItem.order_id == Order.id).where(
        Order.tenant_id == tenant_id, *scope, OrderItem.wh_mark.is_not(None), Order.status.in_(WALL)))
    return {
        "picked": {"n": picked_n or 0, "items": [{"id": o.id, "number": o.number, "name": (o.contact or {}).get("name") or "Без имени",
                                                   "total": float(o.total), "at": o.wh_done_at} for o in picked]},
        "wh_marks": {"n": marks_n or 0, "items": [{"id": o.id, "number": o.number, "name": (o.contact or {}).get("name") or "Без имени",
                                                    "total": float(o.total), "at": o.wh_started_at or o.updated_at, "marks": int(n)}
                                                   for o, n, _ in marks]},
    }
