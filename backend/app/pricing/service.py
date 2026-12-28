"""Импорт прайса: загрузка → разбор → сопоставление → отчёт → ручная проверка → атомарная публикация."""
import asyncio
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


DRAFT = ("parsing", "review", "mapping")


async def discard_drafts(db: AsyncSession, tenant_id: int) -> None:
    """Незавершённые черновики заменяются новой загрузкой. Одним UPDATE с условием на статус: если черновик
    в этот момент публикуется, запрос дождётся конца публикации и опубликованную версию уже не тронет
    (раньше статус читался заранее, и опубликованный прайс мог стать «отменённым»)."""
    await db.execute(update(PriceVersion).where(PriceVersion.tenant_id == tenant_id, PriceVersion.status.in_(DRAFT))
                     .values(status="discarded").execution_options(synchronize_session=False))


async def lock_version(db: AsyncSession, tenant_id: int, vid: int) -> PriceVersion | None:
    """Версия под блокировкой строки — правки черновика не пересекаются с публикацией и отменой."""
    v = (await db.execute(select(PriceVersion).where(PriceVersion.id == vid, PriceVersion.tenant_id == tenant_id)
                          .with_for_update().execution_options(populate_existing=True))).scalar_one_or_none()
    return v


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
    if v is None or v.status != "parsing":
        # версию уже удалили (вместе с компанией) или отменили новой загрузкой, пока задача ждала в очереди
        return v or PriceVersion(id=version_id, status="missing")
    tenant_id = v.tenant_id
    tenant = await db.get(Tenant, tenant_id)
    try:
        with open(os.path.join(UPLOAD_DIR, v.storage_key), "rb") as f:
            data = f.read()
        # разбор и сопоставление — в отдельном потоке: воркер в это время рассылает уведомления о заказах
        book = await asyncio.to_thread(parser.read_workbook, data)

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
            if not await _still_parsing(db, v):
                await db.rollback()
                return await db.get(PriceVersion, version_id)
            v.status = "mapping"
            v.stats = {"structures": [_structure_out(s, book[s.sheet]) for s in structures]}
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
        matches = await asyncio.to_thread(match_all, [(it.code, pr) for it, pr in zip(items, parsed)], refs, memory)
        st_auto = int(tenant.settings.get("match_auto_threshold", 95))
        st_rev = int(tenant.settings.get("match_review_threshold", 80))

        await db.execute(delete(PriceRow).where(PriceRow.version_id == v.id))
        for it, pr, m in zip(items, parsed, matches):
            db.add(PriceRow(
                version_id=v.id, sheet=it.sheet, row_index=it.row_index, raw=_jsonable(it.raw),
                supplier_code=it.code, raw_name=it.name[:500], group_name=it.group, parsed=pr.dict(),
                match_product_id=m.product_id, confidence=m.confidence,
                match_reasons={**m.reasons, "alternatives": m.alternatives},
                # позиция без нормальной цены по умолчанию пропускается: иначе её можно было бы заказать за 0 ₽
                decision=("skip" if set(it.errors) & set(parser.BLOCKING)
                          else decide(m.confidence, m.product_id, st_auto, st_rev)), errors=it.errors,
            ))
        if not await _still_parsing(db, v):
            await db.rollback()
            return await db.get(PriceVersion, version_id)
        v.price_date = price_date
        v.status = "review"
        v.error = None
        await db.flush()
        v.stats = await preview_stats(db, v, tenant)
        await db.commit()
        return v
    except parser.PriceFileError as e:
        await db.rollback()
        v = await lock_version(db, tenant_id, version_id)
        if v is not None and v.status == "parsing":
            v.status, v.error = "failed", str(e)
        await db.commit()
        return v
    except Exception:  # noqa: BLE001
        log.exception("price import failed")
        await db.rollback()
        v = await lock_version(db, tenant_id, version_id)
        if v is not None and v.status == "parsing":
            # текст исключения не показываем: в нём бывают куски SQL и данных
            v.status, v.error = "failed", "Ошибка обработки файла — попробуйте ещё раз или укажите колонки вручную"
        await db.commit()
        return v


async def _still_parsing(db: AsyncSession, v: PriceVersion) -> bool:
    """Перед записью результата: версию не отменили, пока шёл разбор? (строка блокируется до коммита)."""
    st = (await db.execute(select(PriceVersion.status).where(PriceVersion.id == v.id).with_for_update())).scalar()
    return st == "parsing"


def _structure_out(s: parser.Structure, rows: list[list]) -> dict:
    """Шапка и первые строки листа для ручной разметки колонок. Строки выровнены по ширине:
    пустые хвосты строк при чтении отрезаются, а выбор колонки в админке строится по первой строке."""
    preview = [list(r) for r in rows[: (s.header_row or 0) + 12]]
    width = min(100, max([len(r) for r in preview] + [len(s.headers)] + [0]))
    preview = [(r + [None] * width)[:width] for r in preview]
    return {"sheet": s.sheet, "header_row": s.header_row, "headers": (s.headers + [""] * width)[:width],
            "column_map": s.column_map, "preview": _jsonable({"p": preview})["p"]}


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
        if r.decision != "skip" and not parser.price_ok(r.parsed.get("price_per_stem"), r.parsed.get("price_per_pack")):
            raise ImportError_(f"Строка {r.row_index + 1} «{r.raw_name[:60]}»: нет нормальной цены — исправьте файл или пропустите строку")
        if r.decision in ("auto", "confirmed"):
            if not r.match_product_id:
                raise ImportError_(f"Строка {r.row_index + 1}: не выбрана карточка")
            if r.match_product_id in used:
                raise ImportError_(f"Строки {used[r.match_product_id] + 1} и {r.row_index + 1} указывают на одну карточку")
            used[r.match_product_id] = r.row_index

    categories = (await db.execute(select(Category).where(Category.tenant_id == tenant.id))).scalars().all()
    # карточки обновляемых строк — одним запросом, а не по одной
    existing = {p.id: p for p in (await db.execute(select(Product).where(
        Product.tenant_id == tenant.id, Product.id.in_(list(used))))).scalars()} if used else {}
    missing = [i for i in used if i not in existing]
    if missing:
        raise ImportError_(f"Строка {used[missing[0]] + 1}: карточка удалена — выберите другую")
    ext = modules.first(tenant, "parse")
    memory: dict[str, int] = {}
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
                cat_ids, _ = guess_categories(p, r.group_name, r.raw_name, categories, ext)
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
            prod = existing[r.match_product_id]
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
                memory[key[:300]] = r.match_product_id  # при повторе ключа в файле — последняя строка, как раньше
        items[r.match_product_id] = dict(
            version_id=v.id, product_id=r.match_product_id, supplier_code=r.supplier_code, raw_name=r.raw_name[:500],
            pack_qty=p.pack_qty, price_unit=p.price_unit,
            price_per_stem=Decimal(str(p.price_per_stem)) if p.price_per_stem is not None else None,
            price_per_pack=Decimal(str(p.price_per_pack)) if p.price_per_pack is not None else None,
            is_new=is_new,
        )
    if not items:
        raise ImportError_("В прайсе нет позиций для публикации")
    if memory:
        ins = pg_insert(MatchMemory).values([
            {"tenant_id": tenant.id, "source_key": k, "product_id": pid, "created_by": staff_id} for k, pid in memory.items()])
        await db.execute(ins.on_conflict_do_update(index_elements=["tenant_id", "source_key"],
                                                   set_={"product_id": ins.excluded.product_id, "created_by": staff_id}))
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
