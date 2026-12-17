from typing import Literal

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from app.catalog import images
from app.catalog.public import media_url
from app.catalog.text import norm
from app.core.audit import audit
from app.core.config import settings
from app.core.queue import enqueue
from app.core.deps import DB, CatalogAdmin, CurrentStaff, CurrentTenant
from app.models import PriceItem, PriceRow, PriceVersion, Product, StaffUser
from app.pricing import parser, service

router = APIRouter(prefix="/api/admin/prices", tags=["admin-prices"])
products_router = APIRouter(prefix="/api/admin", tags=["admin-catalog"])



def version_out(v: PriceVersion, current_id: int | None, staff: dict[int, str] | None = None) -> dict:
    return {
        "id": v.id, "status": v.status, "file_name": v.file_name, "uploaded_at": v.uploaded_at,
        "published_at": v.published_at, "price_date": v.price_date, "stats": v.stats or {}, "error": v.error,
        "is_current": v.id == current_id, "uploaded_by": (staff or {}).get(v.uploaded_by),
    }


async def _version(db, tenant, vid: int) -> PriceVersion:
    v = await db.get(PriceVersion, vid)
    if not v or v.tenant_id != tenant.id:
        raise HTTPException(404, "Версия прайса не найдена")
    return v


@router.post("/upload")
async def upload(request: Request, db: DB, tenant: CurrentTenant, user: CatalogAdmin, file: UploadFile = File(...)):
    data = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413, f"Файл больше {settings.max_upload_mb} МБ")
    if not (file.filename or "").lower().endswith((".xls", ".xlsx")):
        raise HTTPException(415, "Загрузите файл .xls или .xlsx")
    try:
        sha, key = service.store_upload(data, file.filename or "price")
    except parser.PriceFileError as e:
        raise HTTPException(415, str(e))
    # Незавершённые черновики заменяются новой загрузкой
    for old in (await db.execute(select(PriceVersion).where(
            PriceVersion.tenant_id == tenant.id, PriceVersion.status.in_(("parsing", "review", "mapping"))))).scalars():
        old.status = "discarded"
    v = PriceVersion(tenant_id=tenant.id, status="parsing", file_name=(file.filename or "price")[:300],
                     file_sha256=sha, storage_key=key, uploaded_by=user.id)
    db.add(v)
    await db.flush()
    await audit(db, tenant.id, user.id, "price.upload", "price_version", v.id, {"file": v.file_name, "sha": sha}, request)
    await db.commit()
    await enqueue("process_price", v.id, None)
    return version_out(v, tenant.current_price_version_id)


@router.get("")
async def versions(db: DB, tenant: CurrentTenant, _: CurrentStaff, limit: int = Query(30, le=100)):
    vs = (await db.execute(select(PriceVersion).where(PriceVersion.tenant_id == tenant.id)
                           .order_by(PriceVersion.id.desc()).limit(limit))).scalars().all()
    staff = dict((await db.execute(select(StaffUser.id, StaffUser.name).where(StaffUser.tenant_id == tenant.id))).all())
    active = await service.count_active(db, tenant)
    return {"current_id": tenant.current_price_version_id, "active_products": active,
            "settings": {k: tenant.settings.get(k) for k in ("match_auto_threshold", "match_review_threshold")},
            "items": [version_out(v, tenant.current_price_version_id, staff) for v in vs]}


@router.get("/{vid}")
async def version(vid: int, db: DB, tenant: CurrentTenant, _: CurrentStaff):
    v = await _version(db, tenant, vid)
    return version_out(v, tenant.current_price_version_id)


RowFilter = Literal["all", "pending", "new", "auto", "confirmed", "skip", "price_changed", "pack_changed", "errors"]


@router.get("/{vid}/rows")
async def rows(vid: int, db: DB, tenant: CurrentTenant, _: CurrentStaff, filter: RowFilter = "all",
               q: str | None = Query(None, max_length=100), limit: int = Query(50, le=200), offset: int = 0):
    v = await _version(db, tenant, vid)
    cur_vid = await service.base_version_id(db, v, tenant)
    base = select(PriceRow, PriceItem).outerjoin(
        PriceItem, (PriceItem.product_id == PriceRow.match_product_id) & (PriceItem.version_id == (cur_vid or -1))
    ).where(PriceRow.version_id == v.id)
    if filter in ("pending", "new", "auto", "confirmed", "skip"):
        base = base.where(PriceRow.decision == filter)
    elif filter == "price_changed":
        base = base.where(PriceRow.decision.in_(("auto", "confirmed")), PriceItem.price_per_stem.is_not(None),
                          func.abs(PriceItem.price_per_stem - PriceRow.parsed["price_per_stem"].as_float()) > 0.004)
    elif filter == "pack_changed":
        base = base.where(PriceRow.decision.in_(("auto", "confirmed")), PriceItem.product_id.is_not(None),
                          PriceItem.pack_qty.is_distinct_from(PriceRow.parsed["pack_qty"].as_integer()))
    elif filter == "errors":
        base = base.where(func.cardinality(PriceRow.errors) > 0)
    if q:
        base = base.where(PriceRow.raw_name.ilike(f"%{q.strip()}%"))
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar()
    res = (await db.execute(base.order_by(PriceRow.confidence.asc() if filter == "pending" else PriceRow.row_index)
                            .limit(limit).offset(offset))).all()
    pids = {r.match_product_id for r, _ in res if r.match_product_id}
    pids |= {a[0] for r, _ in res for a in (r.match_reasons or {}).get("alternatives", [])}
    prods = {p.id: p for p in (await db.execute(select(Product).where(Product.id.in_(pids)))).scalars()} if pids else {}
    return {"total": total, "items": [row_out(r, pi, prods) for r, pi in res]}


def product_brief(p: Product | None) -> dict | None:
    if not p:
        return None
    img = p.images[0] if p.images else None
    return {"id": p.id, "title": p.title, "variety": p.variety, "stem_length_cm": p.stem_length_cm,
            "pack_qty": p.pack_qty, "is_active": p.is_active, "aliases": (p.aliases or [])[-3:],
            "image": media_url(images.variant(img.variants, img.storage_key, "thumb")) if img else None, "image_placeholder": bool(img and img.is_placeholder)}


def row_out(r: PriceRow, pi: PriceItem | None, prods: dict[int, Product]) -> dict:
    alts = [{"product": product_brief(prods.get(pid)), "score": sc}
            for pid, sc in (r.match_reasons or {}).get("alternatives", []) if pid in prods and pid != r.match_product_id]
    return {
        "id": r.id, "row": r.row_index + 1, "sheet": r.sheet, "code": r.supplier_code, "name": r.raw_name,
        "group": r.group_name, "parsed": r.parsed, "decision": r.decision, "confidence": r.confidence,
        "reasons": {k: v for k, v in (r.match_reasons or {}).items() if k != "alternatives"},
        "remember": r.remember, "errors": r.errors,
        "product": product_brief(prods.get(r.match_product_id)) if r.match_product_id else None,
        "current_price": {"price_per_stem": float(pi.price_per_stem) if pi and pi.price_per_stem is not None else None,
                          "price_per_pack": float(pi.price_per_pack) if pi and pi.price_per_pack is not None else None,
                          "pack_qty": pi.pack_qty if pi else None} if pi else None,
        "alternatives": alts[:4],
    }


class DecisionIn(BaseModel):
    decision: Literal["confirmed", "new", "skip", "pending"]
    product_id: int | None = None
    remember: bool = True


@router.patch("/{vid}/rows/{rid}")
async def decide_row(vid: int, rid: int, body: DecisionIn, request: Request, db: DB, tenant: CurrentTenant,
                     user: CatalogAdmin):
    v = await _version(db, tenant, vid)
    if v.status != "review":
        raise HTTPException(409, "Версия уже не редактируется")
    r = await db.get(PriceRow, rid)
    if not r or r.version_id != v.id:
        raise HTTPException(404, "Строка не найдена")
    if body.decision == "confirmed":
        pid = body.product_id or r.match_product_id
        p = await db.get(Product, pid) if pid else None
        if not p or p.tenant_id != tenant.id:
            raise HTTPException(422, "Выберите карточку каталога")
        clash = (await db.execute(select(PriceRow.row_index).where(
            PriceRow.version_id == v.id, PriceRow.id != r.id, PriceRow.match_product_id == pid,
            PriceRow.decision.in_(("auto", "confirmed"))))).scalar()
        if clash is not None:
            raise HTTPException(409, f"Эта карточка уже сопоставлена со строкой {clash + 1}")
        r.match_product_id = pid
    r.decision = body.decision
    r.remember = body.remember
    r.decided_by = user.id
    await audit(db, tenant.id, user.id, "price.row_decision", "price_row", r.id,
                {"decision": body.decision, "product_id": r.match_product_id}, request)
    await db.flush()
    v.stats = {**(v.stats or {}), **await service.preview_stats(db, v, tenant)}
    await db.commit()
    prods = {r.match_product_id: await db.get(Product, r.match_product_id)} if r.match_product_id else {}
    return {"row": row_out(r, None, prods), "stats": v.stats}


class BulkIn(BaseModel):
    ids: list[int] = Field(max_length=1000)
    decision: Literal["confirmed", "new", "skip"]


@router.post("/{vid}/rows/bulk")
async def bulk(vid: int, body: BulkIn, request: Request, db: DB, tenant: CurrentTenant, user: CatalogAdmin):
    """Массовое решение: «подтвердить предложенные», «все — новые карточки», «пропустить»."""
    v = await _version(db, tenant, vid)
    if v.status != "review":
        raise HTTPException(409, "Версия уже не редактируется")
    rs = (await db.execute(select(PriceRow).where(PriceRow.version_id == v.id, PriceRow.id.in_(body.ids)))).scalars().all()
    taken = set((await db.execute(select(PriceRow.match_product_id).where(
        PriceRow.version_id == v.id, PriceRow.decision.in_(("auto", "confirmed")),
        PriceRow.id.not_in(body.ids)))).scalars())
    n = 0
    for r in rs:
        if body.decision == "confirmed":
            if not r.match_product_id or r.match_product_id in taken:
                continue
            taken.add(r.match_product_id)
        r.decision, r.decided_by, r.remember = body.decision, user.id, True
        n += 1
    await audit(db, tenant.id, user.id, "price.bulk_decision", "price_version", v.id, {"decision": body.decision, "n": n}, request)
    await db.flush()
    v.stats = {**(v.stats or {}), **await service.preview_stats(db, v, tenant)}
    await db.commit()
    return {"changed": n, "stats": v.stats}


@router.get("/{vid}/hidden")
async def hidden(vid: int, db: DB, tenant: CurrentTenant, _: CurrentStaff):
    v = await _version(db, tenant, vid)
    return [product_brief(p) for p in await service.hidden_products(db, v, tenant)]


class MappingIn(BaseModel):
    column_map: dict  # {лист: {"header_row": n, "map": {поле: колонка}}}
    save_profile: bool = True
    profile_name: str = Field(default="Профиль прайса", max_length=120)


@router.post("/{vid}/mapping")
async def mapping(vid: int, body: MappingIn, request: Request, db: DB, tenant: CurrentTenant, user: CatalogAdmin):
    from app.models import ImportProfile

    v = await _version(db, tenant, vid)
    for sheet, m in body.column_map.items():
        if not set((m.get("map") or {})) <= set(parser.FIELDS):
            raise HTTPException(422, "Неизвестное поле в карте колонок")
        if "name" not in m.get("map", {}) or not ({"price_stem", "price_pack"} & set(m["map"])):
            raise HTTPException(422, "Нужны колонки «Название» и хотя бы одна цена")
    v.status = "parsing"
    await db.commit()
    await enqueue("process_price", v.id, body.column_map)
    if body.save_profile:
        await enqueue("save_profile", v.id, body.column_map, body.profile_name)
    await audit(db, tenant.id, user.id, "price.mapping", "price_version", v.id, body.column_map, request)
    await db.commit()
    return {"ok": True}


@router.post("/{vid}/publish")
async def publish(vid: int, request: Request, db: DB, tenant: CurrentTenant, user: CatalogAdmin):
    await _version(db, tenant, vid)
    try:
        v = await service.publish(db, vid, user.id)
    except service.ImportError_ as e:
        await db.rollback()
        raise HTTPException(409, str(e))
    await audit(db, tenant.id, user.id, "price.publish", "price_version", v.id, v.stats, request)
    await db.commit()
    try:
        await enqueue("broadcast_price", v.id)
    except Exception:  # noqa: BLE001 — рассылка не должна мешать публикации
        pass
    return version_out(v, v.id)


@router.post("/{vid}/discard")
async def discard(vid: int, request: Request, db: DB, tenant: CurrentTenant, user: CatalogAdmin):
    v = await _version(db, tenant, vid)
    if v.status in ("published", "archived"):
        raise HTTPException(409, "Опубликованную версию нельзя отменить")
    v.status = "discarded"
    await audit(db, tenant.id, user.id, "price.discard", "price_version", v.id, None, request)
    await db.commit()
    return {"ok": True}


class ThresholdsIn(BaseModel):
    match_auto_threshold: int = Field(ge=80, le=100)
    match_review_threshold: int = Field(ge=50, le=99)


@router.put("/settings/matching")
async def set_thresholds(body: ThresholdsIn, request: Request, db: DB, tenant: CurrentTenant, user: CatalogAdmin):
    if body.match_review_threshold >= body.match_auto_threshold:
        raise HTTPException(422, "Порог проверки должен быть ниже порога автосопоставления")
    tenant.settings = {**tenant.settings, **body.model_dump()}
    await audit(db, tenant.id, user.id, "settings.matching", "tenant", tenant.id, body.model_dump(), request)
    await db.commit()
    return body


@products_router.get("/products/search")
async def search_products(db: DB, tenant: CurrentTenant, _: CurrentStaff, q: str = Query(..., min_length=1, max_length=100)):
    """Поиск карточки для ручного сопоставления — среди всех, включая скрытые."""
    conds = [Product.tenant_id == tenant.id]
    for w in norm(q).split()[:6]:
        conds.append(or_(Product.search_text.ilike(f"%{w}%"), Product.title.ilike(f"%{w}%")))
    ps = (await db.execute(select(Product).where(*conds).order_by(Product.is_active.desc(), Product.title).limit(20))).scalars()
    return [product_brief(p) for p in ps]
