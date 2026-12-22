"""Админка → Каталог: редактор карточек, фото, категории.

Поля, изменённые вручную, попадают в locked_fields — следующий импорт прайса их не перезапишет.
Фото: проверка (реальное изображение, размер, пиксели), обрезка 4:5 по выбранной точке, WebP 3 размеров.
"""
import hashlib
import io
import logging
import os
from datetime import datetime

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from redis.exceptions import RedisError
from sqlalchemy import func, or_, select

from app.catalog import catmemory, images, photos, tree
from app.catalog.public import media_url
from app.catalog.text import norm, search_text
from app.cli import slugify
from app.core.audit import audit
from app.core.deps import DB, CatalogAdmin, CurrentStaff, CurrentTenant, get_redis
from app.models import (
    Category, MatchMemory, PriceItem, PriceVersion, Product, ProductCategory, ProductImage,
)
from app.orders.service import pack_price

router = APIRouter(prefix="/api/admin/catalog", tags=["admin-catalog"])
MEDIA_DIR = "/data/media"
MAX_PHOTO_MB = 15
MAX_PIXELS = 40_000_000
VARIANTS = images.VARIANTS
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
EDITABLE = ("title", "kind", "variety", "country", "color", "stem_length_cm", "pack_qty", "price_unit", "description")


async def invalidate_catalog(tenant_id: int) -> None:
    """Сбросить кэш каталога (категории/фасеты) после правки карточек."""
    r = get_redis()
    try:
        async for k in r.scan_iter(f"cat:{tenant_id}:*"):
            await r.delete(k)
    except (RedisError, OSError) as e:
        # правка уже сохранена; кэш сам истечёт через 5 минут
        logging.getLogger("catalog").warning("кэш каталога не сброшен: Redis недоступен (%s)", type(e).__name__)


def _img_out(i: ProductImage) -> dict:
    v, k = i.variants, i.storage_key
    return {"id": i.id, "thumb": media_url(images.variant(v, k, "thumb")), "md": media_url(images.variant(v, k, "md")),
            "card": media_url(images.variant(v, k, "card")), "full": media_url(images.variant(v, k, "full")), "is_main": i.is_main, "placeholder": i.is_placeholder,
            "credit": i.credit, "width": i.width, "height": i.height}


def _brief(p: Product, pi: PriceItem | None) -> dict:
    img = p.images[0] if p.images else None
    return {
        "id": p.id, "title": p.title, "kind": p.kind, "variety": p.variety, "country": p.country, "color": p.color,
        "stem_length_cm": p.stem_length_cm, "pack_qty": p.pack_qty, "is_active": p.is_active, "hidden": p.hidden,
        "no_preorder": p.no_preorder, "in_price": pi is not None, "price": float(pack_price(pi)) if pi and pack_price(pi) is not None else None,
        "price_per_stem": float(pi.price_per_stem) if pi and pi.price_per_stem is not None else None,
        "image": _img_out(img) if img else None, "photos": len([i for i in p.images if not i.is_placeholder]),
        "category_ids": [c.category_id for c in p.category_links], "updated_at": p.updated_at,
    }


@router.get("/products")
async def list_products(
    db: DB, tenant: CurrentTenant, staff: CurrentStaff,
    q: str | None = Query(None, max_length=100), category: int | None = None,
    state: str = Query("price", pattern="^(price|all|hidden|out|nophoto|photo)$"),
    limit: int = Query(48, ge=1, le=100), offset: int = Query(0, ge=0),
):
    vid = tenant.current_price_version_id
    base = _filtered(tenant, q, category, state)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar()
    rows = (await db.execute(base.order_by(Product.title, Product.id).limit(limit).offset(offset))).all()
    nophoto = (await db.execute(select(func.count()).select_from(Product)
                                .join(PriceItem, (PriceItem.product_id == Product.id) & (PriceItem.version_id == (vid or 0)))
                                .where(Product.tenant_id == tenant.id, Product.id.not_in(
                                    select(ProductImage.product_id).where(ProductImage.is_placeholder.is_(False)))))).scalar()
    return {"items": [_brief(p, pi) for p, pi in rows], "total": total, "nophoto": nophoto}


def _filtered(tenant, q: str | None, category: int | None, state: str):
    """Карточки списка админки с фильтрами (поиск, категория, состояние) — порядок: название, id."""
    vid = tenant.current_price_version_id
    base = (select(Product, PriceItem)
            .outerjoin(PriceItem, (PriceItem.product_id == Product.id) & (PriceItem.version_id == (vid or 0)))
            .where(Product.tenant_id == tenant.id))
    if q:
        for w in norm(q).split()[:6]:
            base = base.where(or_(Product.search_text.ilike(f"%{w}%"), Product.title.ilike(f"%{w}%")))
    if category:
        sub = tree.subtree(category)
        base = base.where(Product.id.in_(select(ProductCategory.product_id).where(ProductCategory.category_id.in_(sub))))
    if state == "price":
        base = base.where(PriceItem.product_id.is_not(None))
    elif state == "hidden":
        base = base.where(Product.hidden.is_(True))
    elif state == "out":
        base = base.where(PriceItem.product_id.is_(None))
    elif state == "nophoto":
        has = select(ProductImage.product_id).where(ProductImage.is_placeholder.is_(False))
        base = base.where(PriceItem.product_id.is_not(None), Product.id.not_in(has))
    elif state == "photo":  # со своим фото — для «взять фото из другой карточки»
        has = select(ProductImage.product_id).where(ProductImage.is_placeholder.is_(False))
        base = base.where(Product.id.in_(has))
    return base


@router.get("/products/{pid}/nav")
async def product_nav(
    pid: int, db: DB, tenant: CurrentTenant, staff: CurrentStaff,
    q: str | None = Query(None, max_length=100), category: int | None = None,
    state: str = Query("price", pattern="^(price|all|hidden|out|nophoto)$"),
):
    """Соседние карточки в том же списке (поиск, категория, фильтр), что был открыт в каталоге.
    Если карточка уже выпала из списка (например, получила фото в «Без своего фото») — считаем от её места."""
    p = await _product(db, tenant, pid)
    base = _filtered(tenant, q, category, state).subquery()
    t, i = base.c.title, base.c.id
    after = (t > p.title) | ((t == p.title) & (i > p.id))
    before = (t < p.title) | ((t == p.title) & (i < p.id))
    nxt = (await db.execute(select(i).where(after).order_by(t, i).limit(1))).scalar()
    prv = (await db.execute(select(i).where(before).order_by(t.desc(), i.desc()).limit(1))).scalar()
    pos = (await db.execute(select(func.count()).select_from(base).where(before))).scalar()
    total = (await db.execute(select(func.count()).select_from(base))).scalar()
    return {"next": nxt, "prev": prv, "position": pos + 1, "total": total}


async def _product(db, tenant, pid: int) -> Product:
    p = await db.get(Product, pid)
    if not p or p.tenant_id != tenant.id:
        raise HTTPException(404, "Карточка не найдена")
    return p


async def _detail(db, tenant, p: Product) -> dict:
    await db.refresh(p)
    vid = tenant.current_price_version_id
    pi = (await db.execute(select(PriceItem).where(PriceItem.product_id == p.id, PriceItem.version_id == (vid or 0)))).scalar_one_or_none()
    hist = (await db.execute(select(PriceVersion.published_at, PriceVersion.file_name, PriceItem)
                             .join(PriceItem, PriceItem.version_id == PriceVersion.id)
                             .where(PriceItem.product_id == p.id, PriceVersion.status.in_(["published", "archived"]))
                             .order_by(PriceVersion.id.desc()).limit(12))).all()
    mem = (await db.execute(select(MatchMemory).where(MatchMemory.product_id == p.id))).scalars().all()
    d = _brief(p, pi)
    d.update({
        "aliases": p.aliases or [], "attributes": {k: v for k, v in (p.attributes or {}).items()
                                                   if k not in ("species", "variety_norm", "line", "name_norm", "image_key")},
        "description": p.description, "price_unit": p.price_unit, "locked_fields": p.locked_fields or [],
        "images": [_img_out(i) for i in p.images], "first_seen_at": p.first_seen_at, "created_at": p.created_at,
        "price_item": {"raw_name": pi.raw_name, "supplier_code": pi.supplier_code, "pack_qty": pi.pack_qty,
                       "price_unit": pi.price_unit,
                       "price_per_stem": float(pi.price_per_stem) if pi.price_per_stem is not None else None,
                       "price_per_pack": float(pi.price_per_pack) if pi.price_per_pack is not None else None} if pi else None,
        "price_history": [{"at": at, "file": fn, "price_per_stem": float(x.price_per_stem) if x.price_per_stem is not None else None,
                           "pack": float(pack_price(x)) if pack_price(x) is not None else None} for at, fn, x in hist],
        "match_keys": [m.source_key for m in mem],
        "family": [{"id": x.id, "title": x.title, "stem_length_cm": x.stem_length_cm, "photos": len(photos.own(x)),
                    "same_photo": bool({i.storage_key for i in photos.own(x)} & {i.storage_key for i in photos.own(p)})}
                   for x in await photos.family(db, tenant.id, p)],
    })
    return d


@router.get("/products/{pid}")
async def get_product(pid: int, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    return await _detail(db, tenant, await _product(db, tenant, pid))


class ProductPatch(BaseModel):
    title: str | None = Field(default=None, min_length=2, max_length=300)
    aliases: list[str] | None = Field(default=None, max_length=50)
    kind: str | None = Field(default=None, max_length=120)
    variety: str | None = Field(default=None, max_length=200)
    country: str | None = Field(default=None, max_length=80)
    color: str | None = Field(default=None, max_length=40)
    stem_length_cm: int | None = Field(default=None, ge=0, le=300)
    pack_qty: int | None = Field(default=None, ge=0, le=1000)
    price_unit: str | None = Field(default=None, pattern="^(stem|bunch|pack|piece)$")
    description: str | None = Field(default=None, max_length=4000)
    attributes: dict[str, str] | None = None
    category_ids: list[int] | None = Field(default=None, max_length=10)
    hidden: bool | None = None
    no_preorder: bool | None = None  # не показывать в предзаказе
    unlock: list[str] | None = None  # вернуть полю обновление из прайса


async def _same_sort_follow(db, tenant, p: Product, key: str, ids: list[int]) -> list[int]:
    """Карточки того же сорта (другая длина/упаковка), чьи категории руками не меняли, — в те же категории."""
    a = p.attributes or {}
    q = select(Product).where(Product.tenant_id == tenant.id, Product.id != p.id)
    if a.get("species"):
        q = q.where(Product.attributes["species"].astext == a["species"])
    else:
        first = (norm(p.title).split() or [""])[0]
        q = q.where(func.lower(Product.title).like(f"{first}%"))
    moved = []
    for x in (await db.execute(q.limit(500))).scalars():
        if "categories" in (x.locked_fields or []) or catmemory.key_of_product(x) != key:
            continue
        await db.refresh(x, ["category_links"])
        for link in list(x.category_links):
            x.category_links.remove(link)
        for i, c in enumerate(ids):
            x.category_links.append(ProductCategory(product_id=x.id, category_id=c, is_primary=i == 0))
        x.locked_fields = sorted(set(x.locked_fields or []) | {"categories"})
        moved.append(x.id)
    return moved


@router.patch("/products/{pid}")
async def patch_product(pid: int, body: ProductPatch, request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin):
    p = await _product(db, tenant, pid)
    locked = set(p.locked_fields or [])
    changed = {}
    for f in EDITABLE:
        v = getattr(body, f)
        if v is None:
            continue
        if isinstance(v, str):
            v = v.strip() or None
            if f == "title" and not v:
                raise HTTPException(422, "Название не может быть пустым")
        if f in ("stem_length_cm", "pack_qty") and v == 0:
            v = None
        if getattr(p, f) != v:
            setattr(p, f, v)
            changed[f] = v
            locked.add(f)
    if body.aliases is not None:
        p.aliases = list(dict.fromkeys(a.strip() for a in body.aliases if a.strip()))[:50]
        changed["aliases"] = p.aliases
    if body.attributes is not None:
        service_keys = {k: v for k, v in (p.attributes or {}).items() if k in ("species", "variety_norm", "line", "name_norm", "image_key")}
        clean = {k.strip()[:60]: str(v).strip()[:300] for k, v in body.attributes.items() if k.strip() and str(v).strip()}
        if len(clean) > 30:
            raise HTTPException(422, "Не больше 30 характеристик")
        p.attributes = {**service_keys, **clean}
        changed["attributes"] = clean
    if body.category_ids is not None:
        valid = set((await db.execute(select(Category.id).where(Category.tenant_id == tenant.id,
                                                                  Category.id.in_(body.category_ids or [0])))).scalars())
        ids = [c for c in dict.fromkeys(body.category_ids) if c in valid]
        for link in list(p.category_links):
            if link.category_id not in ids:
                p.category_links.remove(link)
        have = {l.category_id: l for l in p.category_links}
        for i, c in enumerate(ids):
            if c in have:
                have[c].is_primary = i == 0
            else:
                p.category_links.append(ProductCategory(product_id=p.id, category_id=c, is_primary=i == 0))
        locked.add("categories")
        changed["categories"] = ids
        # запомнить для сорта: новые позиции в следующих прайсах и нетронутые соседние длины — туда же
        key = catmemory.key_of_product(p)
        if key:
            catmemory.remember(tenant, key, ids)
            moved = await _same_sort_follow(db, tenant, p, key, ids)
            if moved:
                changed["categories_also"] = moved
    if body.hidden is not None and body.hidden != p.hidden:
        p.hidden = body.hidden
        changed["hidden"] = body.hidden
    if body.no_preorder is not None and body.no_preorder != p.no_preorder:
        p.no_preorder = body.no_preorder
        changed["no_preorder"] = body.no_preorder
    if body.unlock:
        locked -= set(body.unlock)
    p.locked_fields = sorted(locked)
    p.search_text = search_text(p.title, *(p.aliases or [])[-5:], p.variety, p.kind, p.country, p.color)
    await audit(db, tenant.id, staff.id, "product.edit", "product", p.id, changed, request)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return await _detail(db, tenant, p)


# ---------------- Фото ----------------

def _process(data: bytes, focus_x: float, focus_y: float) -> tuple[dict[str, bytes], int, int]:
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in ("JPEG", "PNG", "WEBP", "MPO", "HEIF", "AVIF"):
            raise HTTPException(415, "Нужна фотография JPEG, PNG или WebP")
        im.load()
    except HTTPException:
        raise
    except Image.DecompressionBombError:
        raise HTTPException(413, "Слишком большое изображение") from None
    except Exception:  # noqa: BLE001
        raise HTTPException(415, "Файл не похож на изображение") from None
    im = ImageOps.exif_transpose(im).convert("RGB")
    w, h = im.size
    if min(w, h) < 300:
        raise HTTPException(422, "Фото слишком маленькое — нужно хотя бы 300 пикселей по меньшей стороне")
    # Обрезка до 4:5 вокруг выбранной точки (по умолчанию центр) — все карточки одного формата
    tw, th = (w, int(w * 5 / 4)) if w * 5 / 4 <= h else (int(h * 4 / 5), h)
    cx, cy = focus_x * w, focus_y * h
    left = int(min(max(cx - tw / 2, 0), w - tw))
    top = int(min(max(cy - th / 2, 0), h - th))
    im = im.crop((left, top, left + tw, top + th))
    out = {}
    for name in VARIANTS:
        out[name] = images.encode(im, name)
    return out, tw, th


async def _store(files: list[UploadFile], tenant_id: int, folder: str, fx: float, fy: float) -> list[ProductImage]:
    """Проверить, обрезать и сохранить файлы; вернуть несохранённые в БД ProductImage-образцы."""
    if len(files) > 10:
        raise HTTPException(422, "Не больше 10 фото за раз")
    fx, fy = min(max(fx, 0), 1), min(max(fy, 0), 1)
    out = []
    for f in files:
        data = await f.read(MAX_PHOTO_MB * 1024 * 1024 + 1)
        if len(data) > MAX_PHOTO_MB * 1024 * 1024:
            raise HTTPException(413, f"Фото больше {MAX_PHOTO_MB} МБ")
        variants, w, h = _process(data, fx, fy)
        digest = hashlib.sha256(data).hexdigest()[:16]
        rel_dir = f"uploads/t{tenant_id}/{folder}"
        os.makedirs(os.path.join(MEDIA_DIR, rel_dir[len('uploads/'):]), exist_ok=True)
        keys = {}
        for name, blob in variants.items():
            key = f"{rel_dir}/{digest}-{int(fx * 100)}-{int(fy * 100)}-{name}.webp"
            with open(os.path.join(MEDIA_DIR, key[len("uploads/"):]), "wb") as fh:
                fh.write(blob)
            keys[name] = key
        out.append(ProductImage(tenant_id=tenant_id, storage_key=keys["full"], variants=keys, width=w, height=h))
    return out


def _attach(p: Product, imgs: list[ProductImage], main: bool = False) -> int:
    """Добавить фото карточке: первое своё становится главным, фото вида убираются; фото — ручная правка."""
    if len(photos.own(p)) + len(imgs) > 20:
        raise HTTPException(422, f"«{p.title}»: в галерее не больше 20 фото")
    n = photos.share(imgs, p, main)
    p.locked_fields = sorted(set(p.locked_fields or []) | {"images"})
    return n


async def _products(db, tenant, ids: list[int]) -> list[Product]:
    ids = list(dict.fromkeys(ids))[:200]
    rows = (await db.execute(select(Product).where(Product.tenant_id == tenant.id, Product.id.in_(ids)))).scalars().all()
    if len(rows) != len(ids):
        raise HTTPException(404, "Карточка не найдена")
    return sorted(rows, key=lambda x: ids.index(x.id))


def _ids(raw: str) -> list[int]:
    try:
        return [int(x) for x in raw.replace(" ", "").split(",") if x]
    except ValueError:
        raise HTTPException(422, "Неверный список карточек") from None


@router.post("/products/{pid}/images")
async def upload_images(pid: int, request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin,
                        files: list[UploadFile] = File(...), focus_x: float = Form(0.5), focus_y: float = Form(0.5),
                        also: str = Form(""), main: bool = Form(False), family: bool = Form(False)):
    """Фото карточки; also — id других карточек (например, той же розы другой длины), которым нужно то же фото;
    family=true — то же фото всем родственным карточкам, у которых своего фото ещё нет (загрузка из списка)."""
    p = await _product(db, tenant, pid)
    others = [x for x in await _products(db, tenant, _ids(also)) if x.id != p.id] if also else []
    if family:
        others += [x for x in await photos.family(db, tenant.id, p) if not photos.own(x) and x not in others]
    imgs = await _store(files, tenant.id, f"p{p.id}", focus_x, focus_y)
    n = _attach(p, imgs, main)
    for x in others:
        _attach(x, imgs)
    await audit(db, tenant.id, staff.id, "product.images_add", "product", p.id,
                {"count": n, "also": [x.id for x in others]}, request)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return {**await _detail(db, tenant, p), "also_ids": [x.id for x in others]}


@router.post("/images/bulk")
async def upload_bulk(request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin,
                      files: list[UploadFile] = File(...), product_ids: str = Form(...),
                      focus_x: float = Form(0.5), focus_y: float = Form(0.5), main: bool = Form(True)):
    """Одно и то же фото сразу нескольким карточкам (выбраны в каталоге); по умолчанию — главным."""
    prods = await _products(db, tenant, _ids(product_ids))
    if not prods:
        raise HTTPException(422, "Не выбраны карточки")
    imgs = await _store(files, tenant.id, f"p{prods[0].id}", focus_x, focus_y)
    for x in prods:
        _attach(x, imgs, main)
    await audit(db, tenant.id, staff.id, "product.images_bulk", "product", prods[0].id,
                {"products": [x.id for x in prods], "count": len(imgs)}, request)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return {"products": len(prods)}


class CopyIn(BaseModel):
    from_id: int
    to_ids: list[int] = Field(min_length=1, max_length=200)


@router.post("/images/copy")
async def copy_images(body: CopyIn, request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin):
    """Поставить фото уже готовой карточки другим карточкам (без повторной загрузки — те же файлы).
    Берём её главное фото; у получателей оно становится главным."""
    src = await _product(db, tenant, body.from_id)
    imgs = sorted(photos.own(src), key=lambda i: (not i.is_main, i.sort))[:1]
    if not imgs:
        raise HTTPException(422, f"У «{src.title}» нет своего фото")
    prods = [x for x in await _products(db, tenant, body.to_ids) if x.id != src.id]
    for x in prods:
        _attach(x, imgs, True)
    await audit(db, tenant.id, staff.id, "product.images_copy", "product", src.id,
                {"to": [x.id for x in prods]}, request)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return {"products": len(prods), "ids": [x.id for x in prods]}


class ImagePatch(BaseModel):
    main: bool | None = None
    sort: int | None = Field(default=None, ge=0, le=100)


@router.patch("/products/{pid}/images/{iid}")
async def patch_image(pid: int, iid: int, body: ImagePatch, db: DB, tenant: CurrentTenant, staff: CatalogAdmin):
    p = await _product(db, tenant, pid)
    img = next((i for i in p.images if i.id == iid), None)
    if not img:
        raise HTTPException(404, "Фото не найдено")
    if body.main:
        for i in p.images:
            i.is_main = i.id == iid
    if body.sort is not None:
        img.sort = body.sort
    await db.commit()
    await invalidate_catalog(tenant.id)
    return await _detail(db, tenant, p)


@router.delete("/products/{pid}/images/{iid}")
async def delete_image(pid: int, iid: int, request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin):
    p = await _product(db, tenant, pid)
    img = next((i for i in p.images if i.id == iid), None)
    if not img:
        raise HTTPException(404, "Фото не найдено")
    was_main = img.is_main
    await db.delete(img)
    await db.flush()
    await db.refresh(p, ["images"])
    if was_main and p.images:
        p.images[0].is_main = True
    # файлы удаляем только свои (uploads/) и только если фото не используется другими карточками
    shared = await photos.file_in_use(db, img.storage_key)
    for key in ([] if shared else (img.variants or {}).values()):
        if key.startswith("uploads/"):
            try:
                os.remove(os.path.join(MEDIA_DIR, key[len("uploads/"):]))
            except OSError:
                pass
    await audit(db, tenant.id, staff.id, "product.image_delete", "product", p.id, None, request)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return await _detail(db, tenant, p)


# ---------------- Категории ----------------

@router.get("/categories")
async def list_categories(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    vid = tenant.current_price_version_id or 0
    counts = dict((await db.execute(
        select(ProductCategory.category_id, func.count())
        .join(PriceItem, (PriceItem.product_id == ProductCategory.product_id) & (PriceItem.version_id == vid))
        .group_by(ProductCategory.category_id))).all())
    cats = list((await db.execute(select(Category).where(Category.tenant_id == tenant.id).order_by(Category.sort, Category.name))).scalars())
    total = tree.roll_up(cats, counts)
    return [{"id": c.id, "name": c.name, "parent_id": c.parent_id, "sort": c.sort, "is_active": c.is_active,
             "keywords": c.match_keywords or [], "count": total.get(c.id, 0)} for c in cats]


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    parent_id: int | None = None
    sort: int = Field(default=0, ge=0, le=10000)
    is_active: bool = True
    keywords: list[str] = Field(default_factory=list, max_length=50)


async def _check_parent(db, tenant, parent_id: int | None, self_id: int | None = None):
    """Не больше трёх уровней и без циклов."""
    if parent_id is None:
        return
    cats = list((await db.execute(select(Category).where(Category.tenant_id == tenant.id))).scalars())
    by_id = {c.id: c for c in cats}
    par = by_id.get(parent_id)
    if not par or par.id == self_id or (self_id and self_id in {a.id for a in tree.ancestors(par, by_id)}):
        raise HTTPException(422, "Нельзя вложить категорию саму в себя")
    if tree.depth(par, by_id) + (tree.height(self_id, cats) if self_id else 1) > tree.MAX_DEPTH:
        raise HTTPException(422, f"Не больше {tree.MAX_DEPTH} уровней вложенности")


@router.post("/categories")
async def create_category(body: CategoryIn, request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin):
    await _check_parent(db, tenant, body.parent_id)
    slug = slugify(body.name) or f"c{int(datetime.now().timestamp())}"
    if (await db.execute(select(Category.id).where(Category.tenant_id == tenant.id, Category.slug == slug))).first():
        slug = f"{slug}-{int(datetime.now().timestamp()) % 100000}"
    c = Category(tenant_id=tenant.id, name=body.name.strip(), slug=slug, parent_id=body.parent_id, sort=body.sort,
                 is_active=body.is_active, match_keywords=[norm(k) for k in body.keywords if k.strip()])
    db.add(c)
    await db.flush()
    await audit(db, tenant.id, staff.id, "category.create", "category", c.id, {"name": c.name}, request)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return await list_categories(db, tenant, staff)


@router.put("/categories/{cid}")
async def update_category(cid: int, body: CategoryIn, request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin):
    c = await db.get(Category, cid)
    if not c or c.tenant_id != tenant.id:
        raise HTTPException(404, "Категория не найдена")
    await _check_parent(db, tenant, body.parent_id, cid)
    c.name, c.parent_id, c.sort, c.is_active = body.name.strip(), body.parent_id, body.sort, body.is_active
    c.match_keywords = [norm(k) for k in body.keywords if k.strip()]
    await audit(db, tenant.id, staff.id, "category.edit", "category", c.id, body.model_dump(), request)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return await list_categories(db, tenant, staff)


@router.delete("/categories/{cid}")
async def delete_category(cid: int, request: Request, db: DB, tenant: CurrentTenant, staff: CatalogAdmin):
    c = await db.get(Category, cid)
    if not c or c.tenant_id != tenant.id:
        raise HTTPException(404, "Категория не найдена")
    await audit(db, tenant.id, staff.id, "category.delete", "category", c.id, {"name": c.name}, request)
    await db.delete(c)
    await db.commit()
    await invalidate_catalog(tenant.id)
    return await list_categories(db, tenant, staff)
