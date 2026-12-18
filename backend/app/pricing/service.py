"""Импорт прайса: загрузка → разбор → сопоставление → отчёт → ручная проверка → атомарная публикация."""
import hashlib
import json
import logging
import os
from decimal import Decimal

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import modules
from app.catalog import photos
from app.catalog.text import search_text
from app.core.security import utcnow
from app.models import (
    Category, ImportProfile, MatchMemory, PriceItem, PriceRow, PriceVersion, Product, ProductCategory, ProductImage,
    Tenant,
)
from app.pricing import parser
from app.pricing.matcher import decide, match_all, product_ref
from app.catalog import catmemory
from app.pricing.normalize import Parsed, guess_categories, parse_item

log = logging.getLogger(__name__)
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/data/uploads")
LIBRARY_DIR = os.environ.get("LIBRARY_DIR", "/srv/library")  # фото-база видов (assets/flowers)


class ImportError_(ValueError):
    pass


# ---------- загрузка ----------

def store_upload(data: bytes, file_name: str) -> tuple[str, str]:
    sha = hashlib.sha256(data).hexdigest()
    ext = parser.sniff(data)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    key = f"{sha}.{ext}"
    path = os.path.join(UPLOAD_DIR, key)
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(data)
    return sha, key


# ---------- разбор и сопоставление ----------

async def _current_codes(db: AsyncSession, tenant: Tenant) -> dict[int, str]:
    """Код поставщика каждой карточки — из последнего опубликованного прайса, где она была: позиция,
    пропавшая на одну поставку, при возвращении находит свою карточку, а не заводит новую."""
    rows = await db.execute(
        select(PriceItem.product_id, PriceItem.supplier_code).join(PriceVersion, PriceVersion.id == PriceItem.version_id)
        .where(PriceVersion.tenant_id == tenant.id, PriceVersion.status.in_(("published", "archived")),
               PriceItem.supplier_code.is_not(None))
        .distinct(PriceItem.product_id).order_by(PriceItem.product_id, PriceItem.version_id.desc()))
    return {pid: code for pid, code in rows.all() if code}


async def process_version(db: AsyncSession, version_id: int, column_map: dict | None = None) -> PriceVersion:
    """Разобрать файл версии и сопоставить строки. Каталог не меняется."""
    v = await db.get(PriceVersion, version_id)
    tenant = await db.get(Tenant, v.tenant_id)
    try:
        with open(os.path.join(UPLOAD_DIR, v.storage_key), "rb") as f:
            data = f.read()
        book = parser.read_workbook(data)

        # Структура: явная карта колонок → сохранённый профиль по подписи шапки → автоопределение
        items, structures = [], []
        profiles = {p.header_signature: p for p in (await db.execute(
            select(ImportProfile).where(ImportProfile.tenant_id == tenant.id))).scalars()}
        for sheet, rows in book.items():
            st = parser.detect_structure(sheet, rows)
            manual = (column_map or {}).get(sheet)  # {"header_row": n, "map": {поле: колонка}}
            prof = profiles.get(st.signature)
            if manual and manual.get("map"):
                hr = int(manual.get("header_row", st.header_row or 0))
                headers = [str(x or "") for x in rows[hr]] if hr < len(rows) else []
                st = parser.Structure(sheet, hr, {k: int(i) for k, i in manual["map"].items()},
                                      headers, parser.header_signature(headers), True)
            elif prof:
                st = parser.Structure(sheet, prof.header_row, {k: int(i) for k, i in prof.column_map.items()},
                                      st.headers, st.signature, True)
                v.profile_id = prof.id
            structures.append(st)
            if st.confident:
                items += parser.extract_items(rows, st)
        price_date = next((d for d in (parser.find_price_date(r) for r in book.values()) if d), None)

        if not items:
            v.status = "mapping"
            v.stats = {"structures": [
                {"sheet": s.sheet, "header_row": s.header_row, "headers": s.headers, "column_map": s.column_map,
                 "preview": [[c for c in r] for r in book[s.sheet][: (s.header_row or 0) + 12]]}
                for s in structures]}
            v.error = "Не удалось распознать колонки — укажите их вручную"
            await db.commit()
            return v

        ext = modules.first(tenant, "parse")  # отраслевой разбор названий — у включённого модуля
        parsed = [parse_item(it, ext) for it in items]
        codes = await _current_codes(db, tenant)
        products = (await db.execute(select(Product).where(Product.tenant_id == tenant.id))).scalars().all()
        refs = [product_ref(p, codes.get(p.id)) for p in products]
        memory = dict((await db.execute(select(MatchMemory.source_key, MatchMemory.product_id)
                                        .where(MatchMemory.tenant_id == tenant.id))).all())
        matches = match_all([(it.code, pr) for it, pr in zip(items, parsed)], refs, memory)
        st_auto = int(tenant.settings.get("match_auto_threshold", 95))
        st_rev = int(tenant.settings.get("match_review_threshold", 80))

        await db.execute(delete(PriceRow).where(PriceRow.version_id == v.id))
        for it, pr, m in zip(items, parsed, matches):
            db.add(PriceRow(
                version_id=v.id, sheet=it.sheet, row_index=it.row_index, raw=_jsonable(it.raw),
                supplier_code=it.code, raw_name=it.name[:500], group_name=it.group, parsed=pr.dict(),
                match_product_id=m.product_id, confidence=m.confidence,
                match_reasons={**m.reasons, "alternatives": m.alternatives},
                decision=decide(m.confidence, m.product_id, st_auto, st_rev), errors=it.errors,
            ))
        v.price_date = price_date
        v.status = "review"
        v.error = None
        await db.flush()
        v.stats = await preview_stats(db, v, tenant)
        await db.commit()
        return v
    except parser.PriceFileError as e:
        v.status, v.error = "failed", str(e)
        await db.commit()
        return v
    except Exception as e:  # noqa: BLE001
        log.exception("price import failed")
        await db.rollback()
        v = await db.get(PriceVersion, version_id)
        v.status, v.error = "failed", f"Ошибка обработки: {e}"
        await db.commit()
        return v


def _jsonable(raw: dict) -> dict:
    return json.loads(json.dumps(raw, default=str))


# ---------- отчёт ----------

async def base_version_id(db: AsyncSession, v: PriceVersion, tenant: Tenant) -> int | None:
    """С чем сравнивать версию: черновик — с текущим прайсом; опубликованную — с прайсом, который действовал до неё.
    Так счётчики «изменились цены», «будут скрыты» и строки под фильтрами всегда считаются от одной базы."""
    if v.published_at is None:
        return tenant.current_price_version_id if tenant.current_price_version_id != v.id else None
    return (await db.execute(select(PriceVersion.id).where(
        PriceVersion.tenant_id == v.tenant_id, PriceVersion.id != v.id, PriceVersion.published_at.is_not(None),
        PriceVersion.published_at < v.published_at).order_by(PriceVersion.published_at.desc()).limit(1))).scalar()


async def preview_stats(db: AsyncSession, v: PriceVersion, tenant: Tenant) -> dict:
    rows = (await db.execute(select(PriceRow).where(PriceRow.version_id == v.id))).scalars().all()
    cur = {}
    if base := await base_version_id(db, v, tenant):
        cur = {pi.product_id: pi for pi in (await db.execute(
            select(PriceItem).where(PriceItem.version_id == base))).scalars()}
    counts = {"total": len(rows), "auto": 0, "confirmed": 0, "new": 0, "skip": 0, "pending": 0,
              "price_changed": 0, "pack_changed": 0, "errors": 0, "unchanged": 0}
    matched = set()
    for r in rows:
        counts[r.decision] = counts.get(r.decision, 0) + 1
        if r.errors:
            counts["errors"] += 1
        if r.decision in ("auto", "confirmed") and r.match_product_id:
            matched.add(r.match_product_id)
            old = cur.get(r.match_product_id)
            if old:
                ps = r.parsed.get("price_per_stem")
                if ps is not None and old.price_per_stem is not None and abs(float(old.price_per_stem) - ps) > 0.004:
                    counts["price_changed"] += 1
                elif r.parsed.get("pack_qty") == old.pack_qty:
                    counts["unchanged"] += 1
                if r.parsed.get("pack_qty") != old.pack_qty:
                    counts["pack_changed"] += 1
    counts["updated"] = counts["auto"] + counts["confirmed"]
    counts["hidden"] = len(set(cur) - matched)
    return counts


async def hidden_products(db: AsyncSession, v: PriceVersion, tenant: Tenant) -> list[Product]:
    base = await base_version_id(db, v, tenant)
    if not base:
        return []
    matched = select(PriceRow.match_product_id).where(
        PriceRow.version_id == v.id, PriceRow.decision.in_(("auto", "confirmed")), PriceRow.match_product_id.is_not(None))
    q = (select(Product).join(PriceItem, PriceItem.product_id == Product.id)
         .where(PriceItem.version_id == base, Product.id.not_in(matched))
         .order_by(Product.title))
    return list((await db.execute(q)).scalars())


# ---------- публикация ----------

UPDATABLE = ("pack_qty", "price_unit", "color", "country")  # из прайса; ручные (locked_fields) не трогаем


def _library_credit(image_key: str) -> tuple[str | None, str | None]:
    try:
        with open(os.path.join(LIBRARY_DIR, "manifest.json")) as f:
            im = json.load(f)["images"].get(image_key)
    except (OSError, ValueError, KeyError):
        return None, None
    if not im:
        return None, None
    return f"library/{im['photo']}", f"{im['author']} · {im['license']} · {im['source']}"[:500]


def unit_price(pi: PriceItem) -> Decimal | None:
    """Цена единицы заказа (упаковки/банча) — как в заказе (orders.service.pack_price)."""
    q = Decimal("0.01")
    if pi.price_per_pack is not None:
        return Decimal(pi.price_per_pack).quantize(q)
    if pi.price_per_stem is not None:
        return (Decimal(pi.price_per_stem) * (pi.pack_qty or 1)).quantize(q)
    return None


async def publish(db: AsyncSession, version_id: int, staff_id: int | None) -> PriceVersion:
    """Атомарная публикация: всё в одной транзакции, при ошибке каталог остаётся прежним."""
    tenant_id = (await db.execute(select(PriceVersion.tenant_id).where(PriceVersion.id == version_id))).scalar_one()
    # Блокируем арендатора: две публикации одновременно невозможны
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id).with_for_update())).scalar_one()
    v = (await db.execute(select(PriceVersion).where(PriceVersion.id == version_id).with_for_update())).scalar_one()
    if v.status != "review":
        raise ImportError_("Публиковать можно только проверенную версию")
    rows = (await db.execute(select(PriceRow).where(PriceRow.version_id == v.id).order_by(PriceRow.id))).scalars().all()
    pending = [r for r in rows if r.decision == "pending"]
    if pending:
        raise ImportError_(f"Осталось спорных совпадений: {len(pending)}")
    used: dict[int, int] = {}
    for r in rows:
        if r.decision in ("auto", "confirmed"):
            if not r.match_product_id:
                raise ImportError_(f"Строка {r.row_index + 1}: не выбрана карточка")
            if r.match_product_id in used:
                raise ImportError_(f"Строки {used[r.match_product_id] + 1} и {r.row_index + 1} указывают на одну карточку")
            used[r.match_product_id] = r.row_index

    categories = (await db.execute(select(Category).where(Category.tenant_id == tenant.id))).scalars().all()
    now = utcnow()
    created = 0
    items: dict[int, dict] = {}
    for r in rows:
        if r.decision == "skip":
            continue
        p: Parsed = Parsed(**r.parsed)
        if r.decision == "new":
            prod = Product(
                tenant_id=tenant.id, title=p.title[:300], kind=p.kind, variety=p.variety, country=p.country,
                color=p.color, stem_length_cm=p.stem_length_cm, pack_qty=p.pack_qty, price_unit=p.price_unit,
                aliases=[r.raw_name], is_active=True, locked_fields=[],
                attributes={"species": p.species, "variety_norm": p.variety_norm, "line": p.line, "name_norm": p.name_norm,
                            "image_key": p.image_key},
                search_text=search_text(p.title, r.raw_name, p.variety, p.kind, p.country, p.color, r.group_name),
            )
            db.add(prod)
            await db.flush()
            # ручная категория этого сорта из прошлых прайсов важнее автоопределения
            cat_ids = catmemory.recall(tenant, catmemory.key_of(p.species, p.variety_norm, p.name_norm), {c.id for c in categories})
            if cat_ids:
                prod.locked_fields = ["categories"]
            else:
                cat_ids, _ = guess_categories(p, r.group_name, r.raw_name, categories, modules.first(tenant, "parse"))
            for i, cid in enumerate(cat_ids):
                db.add(ProductCategory(product_id=prod.id, category_id=cid, is_primary=i == 0))
            await db.refresh(prod, ["images"])
            borrowed = await photos.borrow(db, tenant.id, prod)  # своё фото родственной карточки важнее фото вида
            if p.image_key and not borrowed:
                key, credit = _library_credit(p.image_key)
                if key:
                    db.add(ProductImage(tenant_id=tenant.id, product_id=prod.id, storage_key=key, is_main=True,
                                        is_placeholder=True, credit=credit))
            r.match_product_id = prod.id
            created += 1
            is_new = True
        else:
            prod = await db.get(Product, r.match_product_id)
            locked = set(prod.locked_fields or [])
            for f in UPDATABLE:
                val = getattr(p, f)
                if f not in locked and val is not None:
                    setattr(prod, f, val)
            if r.raw_name not in (prod.aliases or []):
                prod.aliases = [*(prod.aliases or []), r.raw_name][-20:]
            prod.updated_at = now
            is_new = False
        if r.remember or r.decision == "confirmed":
            for key in ([f"code:{r.supplier_code}"] if r.supplier_code else []) + [f"name:{p.name_norm}"]:
                await db.execute(pg_insert(MatchMemory).values(
                    tenant_id=tenant.id, source_key=key[:300], product_id=r.match_product_id, created_by=staff_id,
                ).on_conflict_do_update(index_elements=["tenant_id", "source_key"],
                                        set_={"product_id": r.match_product_id, "created_by": staff_id}))
        items[r.match_product_id] = dict(
            version_id=v.id, product_id=r.match_product_id, supplier_code=r.supplier_code, raw_name=r.raw_name[:500],
            pack_qty=p.pack_qty, price_unit=p.price_unit,
            price_per_stem=Decimal(str(p.price_per_stem)) if p.price_per_stem is not None else None,
            price_per_pack=Decimal(str(p.price_per_pack)) if p.price_per_pack is not None else None,
            is_new=is_new,
        )
    if not items:
        raise ImportError_("В прайсе нет позиций для публикации")
    # Пометки для клиентов: цена изменилась по сравнению с прошлым прайсом, позиция вернулась после перерыва
    prev_vid = tenant.current_price_version_id if tenant.current_price_version_id != v.id else None
    prev = {}
    if prev_vid:
        prev = {pi.product_id: pi for pi in (await db.execute(
            select(PriceItem).where(PriceItem.version_id == prev_vid, PriceItem.product_id.in_(list(items))))).scalars()}
    cheaper = back = 0
    for pid, it in items.items():
        it["prev_price"], it["is_back"] = None, False
        if pid in prev:
            old, cur = unit_price(prev[pid]), unit_price(PriceItem(**it))
            if old is not None and cur is not None and old != cur:
                it["prev_price"] = old
                cheaper += cur < old
        elif prev_vid and not it["is_new"]:
            it["is_back"] = True
            back += 1
    await db.execute(delete(PriceItem).where(PriceItem.version_id == v.id))
    await db.execute(pg_insert(PriceItem), list(items.values()))

    # Видимость: активны ровно товары нового прайса
    ids = list(items)
    await db.execute(update(Product).where(Product.tenant_id == tenant.id, Product.id.in_(ids)).values(is_active=True))
    await db.execute(update(Product).where(Product.tenant_id == tenant.id, Product.id.not_in(ids), Product.is_active)
                     .values(is_active=False))

    stats = await preview_stats(db, v, tenant)
    stats["new"] = created
    stats["cheaper"], stats["back"] = cheaper, back
    stats["published_items"] = len(items)
    if tenant.current_price_version_id and tenant.current_price_version_id != v.id:
        await db.execute(update(PriceVersion).where(PriceVersion.id == tenant.current_price_version_id)
                         .values(status="archived"))
    v.status, v.published_at, v.published_by, v.stats = "published", now, staff_id, stats
    tenant.current_price_version_id = v.id
    await db.commit()
    return v


async def count_active(db: AsyncSession, tenant: Tenant) -> int:
    return (await db.execute(select(func.count()).select_from(Product)
                             .where(Product.tenant_id == tenant.id, Product.is_active, Product.hidden.is_(False)))).scalar()
