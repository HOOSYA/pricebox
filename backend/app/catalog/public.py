import json
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import and_, case, func, select

from app.catalog import images, showcase, tree
from app.catalog.text import norm
from app import modules
from app.core.brand import brand_of
from app.core import integrations
from app.core.config import settings
from app.core.deps import DB, CurrentTenant, OptCustomer, get_redis
from app.customers import access
from app.models import Category, PriceItem, PriceVersion, Product, ProductCategory, ProductImage

router = APIRouter(prefix="/api", tags=["catalog"])



def media_url(key: str | None) -> str | None:
    if not key:
        return None
    if key.startswith(("http://", "https://", "/")):
        return key
    return f"{settings.s3_public_url.rstrip('/')}/{key}"


def hide_prices(d: dict, why: str = "access") -> dict:
    """Цены скрыты: access — одобрение регистраций (клиент гость или ещё не одобрен),
    preorder — в предзаказе цены не показываются (настройка предзаказа)."""
    d["price_per_stem"] = d["price_per_pack"] = d["prev_price"] = None
    d["price_hidden"] = why
    return d


def product_out(p: Product, pi: PriceItem | None, preorder: bool = False) -> dict:
    main = p.images[0] if p.images else None
    price = None
    if pi is not None and not preorder and pi.prev_price is not None:
        from app.pricing.service import unit_price

        cur = unit_price(pi)
        price = float(pi.prev_price) if cur is not None and pi.prev_price > cur else None  # показываем только снижение
    return {
        "id": p.id,
        "title": p.title,
        "kind": p.kind,
        "variety": p.variety,
        "country": p.country,
        "color": p.color,
        "stem_length_cm": p.stem_length_cm,
        "pack_qty": pi.pack_qty if pi is not None else p.pack_qty,
        "price_unit": pi.price_unit if pi is not None else p.price_unit,
        "price_per_stem": float(pi.price_per_stem) if pi is not None and pi.price_per_stem is not None else None,
        "price_per_pack": float(pi.price_per_pack) if pi is not None and pi.price_per_pack is not None else None,
        "is_new": bool(pi is not None and pi.is_new and not preorder),
        "prev_price": price,  # «подешевело»: цена единицы в прошлом прайсе
        "is_back": bool(pi is not None and pi.is_back and not preorder),  # снова в продаже
        "category_ids": [c.category_id for c in p.category_links],
        "image": {
            "thumb": media_url(images.variant(main.variants, main.storage_key, "thumb")),
            "md": media_url(images.variant(main.variants, main.storage_key, "md")),
            "card": media_url(images.variant(main.variants, main.storage_key, "card")),
            "placeholder": main.is_placeholder,
        } if main else None,
        "attributes": p.attributes or {},
    }


async def _cached(key: str, ttl: int, fn):
    r = get_redis()
    try:
        hit = await r.get(key)
    except (RedisError, OSError):
        return await fn()  # кэш недоступен — считаем без него
    if hit:
        return json.loads(hit)
    val = await fn()
    try:
        await r.set(key, json.dumps(val, ensure_ascii=False, default=str), ex=ttl)
    except (RedisError, OSError):
        pass
    return val


@router.get("/public/info")
async def info(db: DB, tenant: CurrentTenant):
    v = await db.get(PriceVersion, tenant.current_price_version_id) if tenant.current_price_version_id else None
    count = 0
    if v:
        count = (await db.execute(select(func.count()).select_from(PriceItem).join(Product, Product.id == PriceItem.product_id)
                                  .where(PriceItem.version_id == v.id, Product.hidden.is_(False)))).scalar()
    cfg = await integrations.get()
    return {
        "title": tenant.title,
        "manager_name": tenant.manager_name,
        "org_name": tenant.name,
        "brand": brand_of(tenant),
        "modules": modules.active(tenant),
        "vocab": modules.vocab(tenant),  # слова интерфейса: ядро + включённые модули («стебель», «банч»…)
        "price": {
            "version_id": v.id,
            "published_at": v.published_at,
            "price_date": v.price_date,
            # «Новое поступление от …» — дата публикации актуального прайса
            "arrival_date": (v.published_at.date() if v.published_at else v.price_date),
            "items": count,
            "new_items": (v.stats or {}).get("new", 0),
            "cheaper": (v.stats or {}).get("cheaper", 0),  # подешевело с прошлого прайса
            "back": (v.stats or {}).get("back", 0),  # снова в продаже
        } if v else None,
        "telegram_bot": (tg_bot := (await integrations.client_username()) or None),
        # Кнопки «Прайс в Telegram / MAX» на главной — только для ботов, чей токен задан в админке
        "bots": {"telegram": tg_bot, "max": (cfg.max_username or None) if cfg.max_token else None},
        # Правила доступа: одобрение регистраций (цены — только одобренным) и подтверждение email
        "access": access.settings_of(tenant),
    }


@router.get("/public/manifest")
async def manifest(tenant: CurrentTenant):
    b = brand_of(tenant)
    v = _icon_version(b)
    icon = lambda n: f"/api/public/icon/{n}.png?v={v}"  # noqa: E731
    return JSONResponse({
        "id": "/", "name": f"{b['title']} — {b['short']}", "short_name": b["short"][:24], "description": b["about"] or b["title"],
        "lang": "ru", "theme_color": b["accent"], "background_color": "#FBF7F5", "display": "standalone",
        "start_url": "/?source=app", "scope": "/", "orientation": "portrait",
        "icons": [{"src": icon(192), "sizes": "192x192", "type": "image/png", "purpose": "any"},
                  {"src": icon(512), "sizes": "512x512", "type": "image/png", "purpose": "any"},
                  {"src": icon(512) + "&maskable=1", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
        "shortcuts": [{"name": "Каталог", "url": "/catalog"}, {"name": "Заказ", "url": "/cart"}, {"name": "Чат", "url": "/chat"}],
    }, media_type="application/manifest+json")


def _icon_version(b: dict) -> str:
    import hashlib

    return hashlib.sha1(f"{b.get('logo')}{b.get('accent')}".encode()).hexdigest()[:8]


@router.get("/public/icon/{size}.png")
async def app_icon(size: int, tenant: CurrentTenant, maskable: bool = False):
    """Значок приложения (главный экран телефона, push): логотип компании на фирменном цвете.
    Без логотипа — простой знак «прайс» из фигур (шрифты в контейнере не нужны)."""
    import io
    import os

    from fastapi.responses import Response
    from PIL import Image, ImageDraw

    if size not in (72, 96, 180, 192, 512):
        raise HTTPException(404)
    b = brand_of(tenant)
    accent = b.get("accent") or "#7A1230"
    rgb = tuple(int(accent[i:i + 2], 16) for i in (1, 3, 5))
    big = 512
    img = Image.new("RGBA", (big, big), rgb + (255,))
    logo = b.get("logo") or ""
    path = os.path.join("/data/media", logo.removeprefix("/media/")) if logo.startswith("/media/") else None
    if path and os.path.exists(path) and path.endswith(".png"):
        lg = Image.open(path).convert("RGBA")
        pad = 0.62 if maskable else 0.74  # maskable: ОС обрезает края — логотип меньше
        lg.thumbnail((int(big * pad), int(big * pad)))
        plate = Image.new("RGBA", (big, big), (255, 255, 255, 255))
        plate.alpha_composite(lg, ((big - lg.width) // 2, (big - lg.height) // 2))
        img = plate
    else:
        d = ImageDraw.Draw(img)
        k = 0.8 if maskable else 1.0
        c, r = big / 2, big * 0.27 * k
        d.rounded_rectangle((c - r, c - r * 1.15, c + r, c + r * 1.15), radius=int(r * 0.28), outline="white", width=int(big * 0.045 * k))
        for i, w in enumerate((1.0, 0.7, 0.85)):
            y = c - r * 0.55 + i * r * 0.55
            d.rounded_rectangle((c - r * 0.6, y - big * 0.018 * k, c - r * 0.6 + r * 1.2 * w, y + big * 0.018 * k), radius=8, fill="white")
    out = img.convert("RGB").resize((size, size), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/catalog/categories")
async def categories(db: DB, tenant: CurrentTenant):
    vid = tenant.current_price_version_id

    async def load():
        counts = {}
        if vid:
            rows = await db.execute(
                select(ProductCategory.category_id, func.count())
                .join(PriceItem, and_(PriceItem.product_id == ProductCategory.product_id, PriceItem.version_id == vid))
                .join(Product, and_(Product.id == ProductCategory.product_id, Product.hidden.is_(False)))
                .group_by(ProductCategory.category_id)
            )
            counts = dict(rows.all())
        cats = (await db.execute(select(Category).where(Category.tenant_id == tenant.id, Category.is_active)
                                 .order_by(Category.sort, Category.name))).scalars().all()
        total = tree.roll_up(cats, counts)  # родитель показывает и товары подкатегорий (на всех уровнях)
        # Обложка категории без своей картинки — фото товара из актуального прайса
        # (настоящее фото сорта важнее заглушки вида; у родителя — фото подкатегории)
        covers: dict[int, str] = {}
        if vid:
            rows = await db.execute(
                select(ProductCategory.category_id, ProductImage.variants, ProductImage.storage_key)
                .distinct(ProductCategory.category_id)
                .join(PriceItem, and_(PriceItem.product_id == ProductCategory.product_id, PriceItem.version_id == vid))
                .join(Product, and_(Product.id == ProductCategory.product_id, Product.hidden.is_(False)))
                .join(ProductImage, ProductImage.product_id == Product.id)
                .order_by(ProductCategory.category_id, ProductImage.is_placeholder, ProductImage.is_main.desc(),
                          ProductImage.sort, Product.id)
            )
            covers = {cid: images.variant(v, key, "thumb") for cid, v, key in rows.all()}
            by_id = {c.id: c for c in cats}
            for c in sorted(cats, key=lambda c: -tree.depth(c, by_id)):  # снизу вверх: обложка с самого глубокого уровня
                if c.parent_id and c.id in covers:
                    covers.setdefault(c.parent_id, covers[c.id])
        return [{"id": c.id, "parent_id": c.parent_id, "name": c.name, "slug": c.slug,
                 "icon": media_url(c.icon or covers.get(c.id)), "count": total.get(c.id, 0)} for c in cats]

    return await _cached(f"cat:{tenant.id}:{vid}:cats", 300, load)


SortT = Literal["price_asc", "price_desc", "name", "new"]
FlagT = Literal["new", "cheaper", "back", "mine"]


def _mine(customer) -> "select":
    """Что клиент уже заказывал (кроме отменённых заказов) и сколько раз."""
    from app.models import Order, OrderItem

    return (select(OrderItem.product_id.label("pid"), func.count(func.distinct(Order.id)).label("times"))
            .join(Order, Order.id == OrderItem.order_id)
            .where(Order.customer_id == customer.id, Order.status != "cancelled", OrderItem.product_id.is_not(None))
            .group_by(OrderItem.product_id)).subquery("mine")


class Pool:
    """Откуда берутся позиции: текущий прайс или полный каталог предзаказа (последняя известная цена)."""

    def __init__(self, tenant, preorder: bool = False):
        self.preorder = preorder
        if preorder:
            from app.orders import preorder as pre

            self.PI, self.on, self.conds = pre.pool(tenant)
        else:
            vid = tenant.current_price_version_id
            self.PI, self.on = PriceItem, and_(PriceItem.product_id == Product.id, PriceItem.version_id == vid)
            self.conds = [Product.tenant_id == tenant.id, Product.hidden.is_(False), PriceItem.version_id == vid]

    def select(self, *cols):
        base = select(*cols)
        return base.outerjoin(self.PI, self.on) if self.preorder else base.join(self.PI, self.on)


async def list_products(db, tenant, customer, pool: Pool, *, q=None, category=None, price_min=None, price_max=None,
                        length=(), color=(), country=(), unit=(), sort: str = "name", flag: str | None = None,
                        limit: int = 40, offset: int = 0) -> dict:
    PI = pool.PI
    open_ = await access.is_open(db, tenant, customer)
    if not open_:  # без цен нельзя ни фильтровать, ни сортировать по цене — иначе цены угадываются
        price_min = price_max = None
        sort = "name" if sort.startswith("price") else sort
    conds = list(pool.conds)
    if q:
        for word in norm(q).split()[:6]:
            conds.append(Product.search_text.ilike(f"%{word}%"))
    if category:
        sub = tree.subtree(category)
        conds.append(Product.id.in_(select(ProductCategory.product_id).where(ProductCategory.category_id.in_(sub))))
    # Цена за единицу; у позиции только с ценой упаковки (без разбанчовки) — цена упаковки.
    # Раньше такие позиции выпадали из фильтра по цене и всегда оказывались в конце сортировки.
    unit_price = func.coalesce(PI.price_per_stem, PI.price_per_pack)
    if price_min is not None:
        conds.append(unit_price >= Decimal(str(price_min)))
    if price_max is not None:
        conds.append(unit_price <= Decimal(str(price_max)))
    if length:
        conds.append(Product.stem_length_cm.in_(length))
    if color:
        conds.append(Product.color.in_(color))
    if country:
        conds.append(Product.country.in_(country))
    if unit:
        conds.append(PI.price_unit.in_(unit))
    if not pool.preorder and flag == "new":
        conds.append(PI.is_new.is_(True))
    if not pool.preorder and flag == "back":
        conds.append(PI.is_back.is_(True))
    if not pool.preorder and flag == "cheaper":
        cur = func.coalesce(PI.price_per_pack, PI.price_per_stem * func.coalesce(PI.pack_qty, 1))
        conds.append(and_(PI.prev_price.is_not(None), PI.prev_price > cur))

    order = {
        "price_asc": [unit_price.asc().nulls_last(), Product.title],
        "price_desc": [unit_price.desc().nulls_last(), Product.title],
        "name": [Product.title],
        "new": [],
    }[sort]
    if q and sort == "name" and norm(q).split():
        # Релевантность: «роза» — сначала розы (вид/название начинаются со слова), потом слово в начале
        # другого слова названия, и только потом «гербера … розата»
        w = norm(q).split()[0]
        kind_l = func.replace(func.lower(func.coalesce(Product.kind, "")), "ё", "е")
        title_l = func.replace(func.lower(Product.title), "ё", "е")
        order = [case(
            (kind_l.like(f"{w}%"), 0),
            (title_l.like(f"{w}%"), 1),
            (title_l.like(f"% {w}%"), 2),
            else_=3), *order]
    mine = None
    if flag == "mine":
        if customer is None:
            return {"items": [], "total": 0, "prices": open_}
        mine = _mine(customer)
    base = pool.select(Product, PI)
    if mine is not None:
        base = base.join(mine, mine.c.pid == Product.id)
        if sort == "name" and not q:
            order = [mine.c.times.desc(), *order]  # «Я заказывал»: сначала то, что берёт чаще
    base = base.where(*conds)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar()
    if sort == "new" and not pool.preorder:  # витрина новинок: виды по кругу, а не по алфавиту
        r = showcase.rank(tenant.current_price_version_id)
        base, order = base.join(r, r.c.pid == Product.id), showcase.order(r)
    elif sort == "new":
        order = [Product.first_seen_at.desc(), Product.title]
    rows = (await db.execute(base.order_by(*order, Product.id).limit(limit).offset(offset))).all()
    items = [product_out(p, pi, pool.preorder) for p, pi in rows]
    if pool.preorder and not pre_prices(tenant):
        items = [hide_prices(x, "preorder") for x in items]
    return {"items": items if open_ else [hide_prices(x) for x in items], "total": total, "prices": open_}


def pre_prices(tenant) -> bool:
    from app.orders import preorder as pre

    return pre.settings_of(tenant)["show_prices"]


@router.get("/catalog/products")
async def products(
    db: DB,
    tenant: CurrentTenant,
    q: str | None = Query(None, max_length=100),
    category: int | None = None,
    price_min: float | None = Query(None, ge=0, le=100_000_000),
    price_max: float | None = Query(None, ge=0, le=100_000_000),
    length: list[int] = Query(default=[], max_length=50),
    color: list[str] = Query(default=[], max_length=50),
    country: list[str] = Query(default=[], max_length=50),
    unit: list[str] = Query(default=[], max_length=10),
    sort: SortT = "name",
    flag: FlagT | None = None,
    limit: int = Query(40, ge=1, le=100),
    offset: int = Query(0, ge=0),
    customer: OptCustomer = None,
):
    if not tenant.current_price_version_id:
        return {"items": [], "total": 0}
    return await list_products(db, tenant, customer, Pool(tenant), q=q, category=category, price_min=price_min,
                               price_max=price_max, length=length, color=color, country=country, unit=unit,
                               sort=sort, flag=flag, limit=limit, offset=offset)


@router.get("/catalog/facets")
async def facets(db: DB, tenant: CurrentTenant, customer: OptCustomer = None):
    vid = tenant.current_price_version_id
    if not vid:
        return {"lengths": [], "colors": [], "countries": [], "units": [], "price": None}

    async def load():
        j = select(Product, PriceItem).join(PriceItem, PriceItem.product_id == Product.id).where(
            Product.tenant_id == tenant.id, PriceItem.version_id == vid, Product.hidden.is_(False)).subquery()

        async def distinct(col):
            return [x for (x,) in (await db.execute(select(col).distinct().where(col.is_not(None)).order_by(col))).all()]

        up = func.coalesce(j.c.price_per_stem, j.c.price_per_pack)  # как в фильтре по цене
        pr = (await db.execute(select(func.min(up), func.max(up)))).one()
        return {
            "lengths": await distinct(j.c.stem_length_cm),
            "colors": await distinct(j.c.color),
            "countries": await distinct(j.c.country),
            "units": await distinct(j.c.price_unit),
            "price": {"min": float(pr[0]), "max": float(pr[1])} if pr[0] is not None else None,
        }

    out = await _cached(f"cat:{tenant.id}:{vid}:facets", 300, load)
    if not await access.is_open(db, tenant, customer):
        out = {**out, "price": None}
    return out


@router.get("/catalog/products/{pid}")
async def product(pid: int, db: DB, tenant: CurrentTenant, customer: OptCustomer = None):
    vid = tenant.current_price_version_id
    row = (await db.execute(select(Product, PriceItem).join(PriceItem, PriceItem.product_id == Product.id)
                            .where(Product.id == pid, Product.tenant_id == tenant.id, PriceItem.version_id == vid,
                                   Product.hidden.is_(False)))).first()
    if not row:
        raise HTTPException(404, "Товара нет в актуальном прайсе")
    p, pi = row
    d = product_out(p, pi)
    if not await access.is_open(db, tenant, customer):
        hide_prices(d)
    d["description"] = p.description
    d["gallery"] = [{"card": media_url(images.variant(i.variants, i.storage_key, "card")),
                     "full": media_url(images.variant(i.variants, i.storage_key, "full"))} for i in p.images]
    return d


@router.get("/public/credits")
async def credits():
    """Авторы и лицензии фото-базы видов (CC BY / CC BY-SA требуют указания автора)."""
    import os

    path = "/srv/library/manifest.json"
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        m = json.load(f)
    out = []
    for key, x in sorted((m.get("images") or {}).items(), key=lambda kv: kv[1].get("title") or kv[0]):
        out.append({"key": key, "title": x.get("title"), "author": x.get("author"), "license": x.get("license"),
                    "license_url": x.get("license_url"), "source": x.get("source"),
                    "thumb": media_url(images.variant(None, "library/" + x["photo"], "thumb")) if x.get("photo") else None})
    return out
