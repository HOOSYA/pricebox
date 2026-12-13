import json
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy import and_, case, func, select

from app.catalog import showcase, tree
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


def hide_prices(d: dict) -> dict:
    """Цены скрыты (включено одобрение регистраций, а клиент гость или ещё не одобрен)."""
    d["price_per_stem"] = d["price_per_pack"] = None
    d["price_hidden"] = True
    return d


def product_out(p: Product, pi: PriceItem) -> dict:
    main = p.images[0] if p.images else None
    return {
        "id": p.id,
        "title": p.title,
        "kind": p.kind,
        "variety": p.variety,
        "country": p.country,
        "color": p.color,
        "stem_length_cm": p.stem_length_cm,
        "pack_qty": pi.pack_qty,
        "price_unit": pi.price_unit,
        "price_per_stem": float(pi.price_per_stem) if pi.price_per_stem is not None else None,
        "price_per_pack": float(pi.price_per_pack) if pi.price_per_pack is not None else None,
        "is_new": pi.is_new,
        "category_ids": [c.category_id for c in p.category_links],
        "image": {
            "thumb": media_url((main.variants or {}).get("thumb") or main.storage_key),
            "card": media_url((main.variants or {}).get("card") or main.storage_key),
            "placeholder": main.is_placeholder,
        } if main else None,
        "attributes": p.attributes or {},
    }


async def _cached(key: str, ttl: int, fn):
    r = get_redis()
    hit = await r.get(key)
    if hit:
        return json.loads(hit)
    val = await fn()
    await r.set(key, json.dumps(val, ensure_ascii=False, default=str), ex=ttl)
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
    icon = b["logo"] or "/icon.svg"
    return JSONResponse({
        "name": f"{b['title']} — {b['short']}", "short_name": b["short"][:24], "description": b["about"] or b["title"],
        "lang": "ru", "theme_color": b["accent"], "background_color": "#FBF7F5", "display": "standalone", "start_url": "/",
        "icons": [{"src": icon, "sizes": "any", "type": "image/svg+xml" if icon.endswith(".svg") else "image/png", "purpose": "any maskable"}],
    }, media_type="application/manifest+json")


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
            covers = {cid: (v or {}).get("thumb") or (v or {}).get("card") or key for cid, v, key in rows.all()}
            by_id = {c.id: c for c in cats}
            for c in sorted(cats, key=lambda c: -tree.depth(c, by_id)):  # снизу вверх: обложка с самого глубокого уровня
                if c.parent_id and c.id in covers:
                    covers.setdefault(c.parent_id, covers[c.id])
        return [{"id": c.id, "parent_id": c.parent_id, "name": c.name, "slug": c.slug,
                 "icon": media_url(c.icon or covers.get(c.id)), "count": total.get(c.id, 0)} for c in cats]

    return await _cached(f"cat:{tenant.id}:{vid}:cats", 300, load)


SortT = Literal["price_asc", "price_desc", "name", "new"]


@router.get("/catalog/products")
async def products(
    db: DB,
    tenant: CurrentTenant,
    q: str | None = Query(None, max_length=100),
    category: int | None = None,
    price_min: float | None = None,
    price_max: float | None = None,
    length: list[int] = Query(default=[]),
    color: list[str] = Query(default=[]),
    country: list[str] = Query(default=[]),
    unit: list[str] = Query(default=[]),
    sort: SortT = "name",
    limit: int = Query(40, ge=1, le=100),
    offset: int = Query(0, ge=0),
    customer: OptCustomer = None,
):
    vid = tenant.current_price_version_id
    if not vid:
        return {"items": [], "total": 0}
    open_ = await access.is_open(db, tenant, customer)
    if not open_:  # без цен нельзя ни фильтровать, ни сортировать по цене — иначе цены угадываются
        price_min = price_max = None
        sort = "name" if sort.startswith("price") else sort
    conds = [Product.tenant_id == tenant.id, PriceItem.version_id == vid, Product.hidden.is_(False)]
    if q:
        for word in norm(q).split()[:6]:
            conds.append(Product.search_text.ilike(f"%{word}%"))
    if category:
        sub = tree.subtree(category)
        conds.append(Product.id.in_(select(ProductCategory.product_id).where(ProductCategory.category_id.in_(sub))))
    if price_min is not None:
        conds.append(PriceItem.price_per_stem >= Decimal(str(price_min)))
    if price_max is not None:
        conds.append(PriceItem.price_per_stem <= Decimal(str(price_max)))
    if length:
        conds.append(Product.stem_length_cm.in_(length))
    if color:
        conds.append(Product.color.in_(color))
    if country:
        conds.append(Product.country.in_(country))
    if unit:
        conds.append(PriceItem.price_unit.in_(unit))

    order = {
        "price_asc": [PriceItem.price_per_stem.asc().nulls_last(), Product.title],
        "price_desc": [PriceItem.price_per_stem.desc().nulls_last(), Product.title],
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
    base = select(Product, PriceItem).join(PriceItem, PriceItem.product_id == Product.id).where(*conds)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar()
    if sort == "new":  # витрина новинок: виды по кругу, а не по алфавиту
        r = showcase.rank(vid)
        base, order = base.join(r, r.c.pid == Product.id), showcase.order(r)
    rows = (await db.execute(base.order_by(*order).limit(limit).offset(offset))).all()
    items = [product_out(p, pi) for p, pi in rows]
    return {"items": items if open_ else [hide_prices(x) for x in items], "total": total, "prices": open_}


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

        pr = (await db.execute(select(func.min(j.c.price_per_stem), func.max(j.c.price_per_stem)))).one()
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
    d["gallery"] = [{"card": media_url((i.variants or {}).get("card") or i.storage_key),
                     "full": media_url((i.variants or {}).get("full") or i.storage_key)} for i in p.images]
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
                    "thumb": media_url("/media/library/" + x["photo"]) if x.get("photo") else None})
    return out
