"""Корзина на сервере: одна на аккаунт — сайт, мини-приложения Telegram и MAX, любые устройства.

Строка корзины — снимок для показа (название, фото, цена на момент добавления). Цены всё равно пересчитываются
сервером при оформлении (/cart/quote, /orders), поэтому снимок не влияет на сумму заказа.
"""
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from app.core.deps import DB, CurrentCustomer, CurrentTenant, rate_limit
from app.core.security import utcnow
from app.models import Cart

router = APIRouter(prefix="/api/cart", tags=["cart"])
MAX_LINES = 300


class Line(BaseModel):
    id: int = Field(ge=-(2**53), le=2**53)  # меньше нуля — своя позиция предзаказа (нет в каталоге)
    custom: bool = False
    qty: int = Field(ge=1, le=999)
    title: str = Field(default="", max_length=300)
    image: str | None = Field(default=None, max_length=500)
    pack_qty: int | None = Field(default=None, ge=0, le=100000)
    price_unit: str = Field(default="stem", max_length=10)
    unit_price: float = Field(default=0, ge=0, le=10_000_000)
    price_per_stem: float | None = Field(default=None, ge=0, le=10_000_000)
    price_version_id: int | None = None


class CartIn(BaseModel):
    lines: list[Line] = Field(default_factory=list, max_length=MAX_LINES)
    merge: bool = False  # гостевая корзина при входе: складываем с сохранённой, а не заменяем


KindQ = Query("order", pattern="^(order|pre)$")  # pre — корзина предзаказа (отдельная от обычной)


def _field(kind: str) -> str:
    return "pre_lines" if kind == "pre" else "lines"


def _out(c: Cart | None, kind: str = "order") -> dict:
    return {"lines": (getattr(c, _field(kind)) if c else []) or [],
            "updated_at": c.updated_at.isoformat() if c and c.updated_at else None}


@router.get("")
async def get_cart(db: DB, customer: CurrentCustomer, kind: str = KindQ):
    return _out(await db.get(Cart, customer.id), kind)


@router.put("", dependencies=[rate_limit("cart", 240, 60)])
async def put_cart(body: CartIn, db: DB, tenant: CurrentTenant, customer: CurrentCustomer, kind: str = KindQ):
    c = await db.get(Cart, customer.id, with_for_update=True)
    lines = [x.model_dump() for x in body.lines if x.id > 0 or (kind == "pre" and x.custom and x.title.strip())]
    f = _field(kind)
    if body.merge and c:
        by = {int(x["id"]): x for x in getattr(c, f) or []}
        for x in lines:
            old = by.get(x["id"])
            by[x["id"]] = {**x, "qty": max(x["qty"], int((old or {}).get("qty") or 0))}
        lines = list(by.values())[:MAX_LINES]
    # Без merge клиент присылает корзину целиком: последнее изменение побеждает (как в любом интернет-магазине)
    if c:
        setattr(c, f, lines)
        c.updated_at = utcnow()
    else:
        c = Cart(customer_id=customer.id, tenant_id=tenant.id, updated_at=utcnow(), **{f: lines})
        db.add(c)
    await db.commit()
    await db.refresh(c)
    return _out(c, kind)
