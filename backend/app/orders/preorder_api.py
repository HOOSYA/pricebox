"""Предзаказ: каталог для клиента (только пока открыт), расписание и сводка для закупки."""
import io
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm.attributes import flag_modified

from app.catalog import tree
from app.catalog.public import FlagT, Pool, SortT, list_products, media_url
from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, OptCustomer, require_perm
from app.models import Category, Order, OrderItem, Product, ProductCategory, StaffUser
from app.orders import preorder as pre, team

router = APIRouter(prefix="/api", tags=["preorder"])
PreorderStaff = Annotated[StaffUser, Depends(require_perm("preorder"))]


def _require_open(tenant) -> dict:
    st = pre.state(tenant)
    if not st["open"]:
        raise HTTPException(409, {"code": "preorder_closed", "message": st["message"] or "Предзаказ сейчас закрыт"})
    return st


# ---------------- Клиент ----------------

@router.get("/preorder")
async def preorder_info(db: DB, tenant: CurrentTenant):
    """Идёт ли предзаказ. Пока закрыт — клиент о нём не знает: кнопок и раздела нет."""
    st = pre.state(tenant)
    if not st["open"]:
        return {"open": False}
    return {"open": True, "closes_at": st["closes_at"], "round": st["round"], "show_prices": st["show_prices"],
            "items": await pre.count(db, tenant)}


@router.get("/preorder/products")
async def preorder_products(
    db: DB, tenant: CurrentTenant,
    q: str | None = Query(None, max_length=100), category: int | None = None,
    price_min: float | None = None, price_max: float | None = None,
    length: list[int] = Query(default=[]), color: list[str] = Query(default=[]),
    country: list[str] = Query(default=[]), unit: list[str] = Query(default=[]),
    sort: SortT = "name", flag: FlagT | None = None,
    limit: int = Query(40, ge=1, le=100), offset: int = Query(0, ge=0), customer: OptCustomer = None,
):
    _require_open(tenant)
    return await list_products(db, tenant, customer, Pool(tenant, preorder=True), q=q, category=category,
                               price_min=price_min, price_max=price_max, length=length, color=color, country=country,
                               unit=unit, sort=sort, flag=flag if flag == "mine" else None, limit=limit, offset=offset)


@router.get("/preorder/categories")
async def preorder_categories(db: DB, tenant: CurrentTenant):
    _require_open(tenant)
    _, _, conds = pre.pool(tenant)
    counts = dict((await db.execute(
        select(ProductCategory.category_id, func.count()).join(Product, Product.id == ProductCategory.product_id)
        .where(*conds).group_by(ProductCategory.category_id))).all())
    cats = (await db.execute(select(Category).where(Category.tenant_id == tenant.id, Category.is_active)
                             .order_by(Category.sort, Category.name))).scalars().all()
    total = tree.roll_up(cats, counts)
    return [{"id": c.id, "parent_id": c.parent_id, "name": c.name, "slug": c.slug, "icon": media_url(c.icon),
             "count": total.get(c.id, 0)} for c in cats]


@router.get("/preorder/facets")
async def preorder_facets(db: DB, tenant: CurrentTenant):
    _require_open(tenant)
    _, _, conds = pre.pool(tenant)

    async def distinct(col):
        return [x for (x,) in (await db.execute(select(col).distinct().where(*conds, col.is_not(None)).order_by(col))).all()]

    return {"lengths": await distinct(Product.stem_length_cm), "colors": await distinct(Product.color),
            "countries": await distinct(Product.country), "units": [], "price": None}


# ---------------- Сотрудники: расписание ----------------

class PeriodIn(BaseModel):
    from_day: int = Field(ge=0, le=6)
    from_: str = Field(alias="from", pattern=r"^\d{1,2}:\d{2}$")
    to_day: int = Field(ge=0, le=6)
    to: str = Field(pattern=r"^\d{1,2}:\d{2}$")


class SettingsIn(BaseModel):
    mode: str = Field(pattern="^(auto|open|closed)$")
    periods: list[PeriodIn] = Field(default_factory=list, max_length=pre.MAX_PERIODS)
    message: str = Field(default="", max_length=500)
    show_prices: bool = True


def _settings_out(tenant) -> dict:
    return {"settings": pre.settings_of(tenant), "state": pre.state(tenant)}


@router.get("/admin/preorder/settings")
async def get_settings(tenant: CurrentTenant, staff: PreorderStaff):
    return _settings_out(tenant)


@router.put("/admin/preorder/settings")
async def put_settings(body: SettingsIn, request: Request, db: DB, tenant: CurrentTenant, staff: PreorderStaff):
    old = pre.settings_of(tenant)
    new = {"mode": body.mode, "message": body.message.strip(), "show_prices": body.show_prices,
           "periods": [pre.clean_period(p.model_dump(by_alias=True)) for p in body.periods],
           "opened_at": old.get("opened_at")}
    if body.mode == "open" and (old["mode"] != "open" or not old.get("opened_at")):
        new["opened_at"] = datetime.now(team.TZ).isoformat()[:19]  # новый круг: сводка начнётся с этого момента
    tenant.settings = {**(tenant.settings or {}), "preorder": new}
    flag_modified(tenant, "settings")
    await audit(db, tenant.id, staff.id, "preorder.settings", "tenant", tenant.id, new, request)
    await db.commit()
    return _settings_out(tenant)


# ---------------- Сводка для закупки ----------------

def round_label(r: str | None) -> str:
    if not r:
        return "Без круга"
    try:
        d = datetime.fromisoformat(r)
    except ValueError:
        return r
    return f"{team.WEEKDAYS[d.weekday()]} {d:%d.%m}, {d:%H:%M}"


async def _rounds(db, tenant, staff) -> list[dict]:
    rows = (await db.execute(
        select(Order.preorder_round, func.count(), func.count(func.distinct(Order.customer_id)), func.max(Order.created_at))
        .where(Order.tenant_id == tenant.id, Order.kind == "preorder", Order.status != "cancelled", *team.order_scope(staff))
        .group_by(Order.preorder_round).order_by(func.max(Order.created_at).desc()).limit(30))).all()
    return [{"round": r, "label": round_label(r), "orders": n, "clients": c} for r, n, c, _ in rows]


async def summary(db, tenant, staff, rnd: str | None) -> dict:
    st = pre.state(tenant)
    rounds = await _rounds(db, tenant, staff)
    if rnd is None:
        rnd = st["round"] if st["round"] else (rounds[0]["round"] if rounds else None)
    if st["round"] and not any(r["round"] == st["round"] for r in rounds):
        rounds.insert(0, {"round": st["round"], "label": round_label(st["round"]), "orders": 0, "clients": 0})
    see_clients = team.has(staff, "orders")  # «Закупка» видит количества, но не клиентов
    rows = (await db.execute(
        select(OrderItem, Order).join(Order, Order.id == OrderItem.order_id)
        .where(Order.tenant_id == tenant.id, Order.kind == "preorder", Order.preorder_round == rnd,
               Order.status != "cancelled", OrderItem.status != "removed", *team.order_scope(staff))
        .order_by(OrderItem.title))).all()
    lines: dict = {}
    for it, o in rows:
        key = it.product_id or f"t:{it.title.lower()}"
        ln = lines.setdefault(key, {"product_id": it.product_id, "custom": it.product_id is None, "title": it.title, "image": media_url(it.image_key),
                                    "pack_qty": it.pack_qty, "price_unit": it.price_unit, "qty": 0, "units": 0,
                                    "amount": Decimal(0), "clients": set(), "orders": []})
        ln["qty"] += it.qty
        ln["units"] += it.qty * (it.pack_qty or 1)
        ln["amount"] += it.line_total or 0
        ln["clients"].add(o.customer_id)
        if see_clients:
            c = o.contact or {}
            ln["orders"].append({"order_id": o.id, "number": o.number, "qty": it.qty,
                                 "client": c.get("company") or c.get("name") or f"Клиент #{o.customer_id}"})
    out = sorted(lines.values(), key=lambda x: x["title"].lower())
    for ln in out:
        ln["clients"] = len(ln["clients"])
        ln["amount"] = float(ln["amount"])
        ln["orders"].sort(key=lambda x: -x["qty"])
    orders_n = len({o.id for _, o in rows})
    return {"state": st, "round": rnd, "label": round_label(rnd), "rounds": rounds, "see_clients": see_clients,
            "lines": out, "totals": {"positions": len(out), "qty": sum(x["qty"] for x in out),
                                     "units": sum(x["units"] for x in out), "orders": orders_n,
                                     "clients": len({o.customer_id for _, o in rows}),
                                     "amount": sum(x["amount"] for x in out)}}


@router.get("/admin/preorder/summary")
async def get_summary(db: DB, tenant: CurrentTenant, staff: PreorderStaff, round: str | None = Query(None, max_length=32)):  # noqa: A002
    return await summary(db, tenant, staff, round)


@router.get("/admin/preorder/summary.xlsx")
async def summary_xlsx(db: DB, tenant: CurrentTenant, staff: PreorderStaff, round: str | None = Query(None, max_length=32)):  # noqa: A002
    s = await summary(db, tenant, staff, round)
    wb = Workbook()
    ws = wb.active
    ws.title = "Сводка"
    head_font, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="7A1230")
    ws.append([f"Предзаказ · {s['label']}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Заказов: {s['totals']['orders']}, клиентов: {s['totals']['clients']}, позиций: {s['totals']['positions']}"])
    ws.append([])
    ws.append(["Позиция", "Упаковок", "Штук всего", "В упаковке", "Клиентов", "Сумма, ₽"])
    for c in ws[4]:
        c.font, c.fill = head_font, fill
    for x in s["lines"]:
        ws.append([x["title"], x["qty"], x["units"], x["pack_qty"], x["clients"], x["amount"]])
    ws.append(["Итого", s["totals"]["qty"], s["totals"]["units"], None, s["totals"]["clients"], s["totals"]["amount"]])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for col, w in zip("ABCDEF", (48, 11, 12, 12, 10, 12)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A5"
    if s["see_clients"]:
        ws2 = wb.create_sheet("По клиентам")
        ws2.append(["Позиция", "Клиент", "Заказ №", "Упаковок"])
        for c in ws2[1]:
            c.font, c.fill = head_font, fill
        for x in s["lines"]:
            for o in x["orders"]:
                ws2.append([x["title"], o["client"], o["number"], o["qty"]])
        for col, w in zip("ABCD", (48, 32, 10, 11)):
            ws2.column_dimensions[col].width = w
        ws2.freeze_panes = "A2"
    for row in ws.iter_rows(min_row=5):
        row[0].alignment = Alignment(wrap_text=True, vertical="top")
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"predzakaz-{(s['round'] or 'all')[:10]}.xlsx"
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})

