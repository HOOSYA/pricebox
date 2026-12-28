"""Обратная связь по заказу: фото в чате, претензия после получения, оценка заказа и рейтинг менеджеров.

Претензия — после завершения (или сборки) заказа, 14 дней: причина, описание и фото уходят в чат заказа и
менеджерам; у заказа появляется отметка «Претензия», пока менеджер не нажмёт «Решено».
Оценка — 1–5 звёзд и комментарий после завершения. Рейтинг менеджера — среднее оценок заказов, где он назначен.
"""
import io
import os
import re
import secrets
from datetime import timedelta

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.catalog.public import media_url
from app.core.audit import audit
from app.core.deps import DB, CurrentCustomer, CurrentStaff, CurrentTenant, SalesStaff, rate_limit
from app.core.security import utcnow
from app.models import Order, OrderStatusHistory, StaffUser
from app.orders import events, items, team

from app.modules import require_module  # noqa: E402

router = APIRouter(prefix="/api", tags=["feedback"])

MEDIA_DIR = "/data/media"
MAX_PHOTO_MB = 15
MAX_PHOTOS = 6
CLAIM_DAYS = 14
RATING_EDIT_DAYS = 7
CLAIM_REASONS = {
    "quality": "Плохое качество",
    "damaged": "Повреждено при доставке",
    "short": "Недовложение",
    "missort": "Пересорт",
    "other": "Другое",
}
Image.MAX_IMAGE_PIXELS = 40_000_000


# ---------------- Фото ----------------

def _save_photo(data: bytes, tenant_id: int, folder: str) -> dict:
    """folder: o<заказ> — фото к заказу, c<клиент> — фото в общем чате клиента."""
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in ("JPEG", "PNG", "WEBP", "MPO", "HEIF", "AVIF", "GIF"):
            raise HTTPException(415, "Нужна фотография JPEG, PNG или WebP")
        im.load()
    except HTTPException:
        raise
    except Image.DecompressionBombError:
        raise HTTPException(413, "Слишком большое изображение") from None
    except Exception:  # noqa: BLE001
        raise HTTPException(415, "Файл не похож на изображение") from None
    im = ImageOps.exif_transpose(im).convert("RGB")
    rel = f"t{tenant_id}/{folder}"
    os.makedirs(os.path.join(MEDIA_DIR, rel), exist_ok=True)
    name = secrets.token_hex(12)  # имя не угадать: фото претензий не должны находиться перебором
    out = {}
    for variant, side in (("full", 1600), ("thumb", 480)):
        x = im.copy()
        x.thumbnail((side, side))
        buf = io.BytesIO()
        x.save(buf, "WEBP", quality=82, method=4)
        key = f"uploads/{rel}/{name}-{variant}.webp"
        with open(os.path.join(MEDIA_DIR, key[len("uploads/"):]), "wb") as fh:
            fh.write(buf.getvalue())
        out[variant] = media_url(key)
    return {"url": out["full"], "thumb": out["thumb"], "w": im.width, "h": im.height}


async def _photo(file: UploadFile, tenant_id: int, folder: str) -> dict:
    data = await file.read(MAX_PHOTO_MB * 1024 * 1024 + 1)
    if len(data) > MAX_PHOTO_MB * 1024 * 1024:
        raise HTTPException(413, f"Фото больше {MAX_PHOTO_MB} МБ")
    return _save_photo(data, tenant_id, folder)


def _dim(v) -> int:
    """Размер фото из запроса клиента: мусор («abc», 1e99) — 0, а не ошибка 500"""
    try:
        return max(0, min(int(v or 0), 20000))
    except (TypeError, ValueError, OverflowError):
        return 0


def clean_attachments(raw: list[dict] | None, o: Order | None = None, *, tenant_id: int = 0, folder: str = "") -> list[dict]:
    """Только фото, загруженные к этому заказу (или в чат этого клиента): строго наш адрес и наше имя файла."""
    base = media_url(f"uploads/t{o.tenant_id}/o{o.id}/") if o else media_url(f"uploads/t{tenant_id}/{folder}/")
    pat = re.compile(re.escape(base) + r"[0-9a-f]{24}-(full|thumb)\.webp")
    out = []
    for a in (raw or [])[:MAX_PHOTOS]:
        url, thumb = str(a.get("url") or ""), str(a.get("thumb") or "")
        if not pat.fullmatch(url) or not pat.fullmatch(thumb):
            raise HTTPException(422, "Фото не относится к этому заказу")
        out.append({"url": url, "thumb": thumb, "w": _dim(a.get("w")), "h": _dim(a.get("h"))})
    return out


async def _mine(db, customer, oid: int) -> Order:
    o = await db.get(Order, oid)
    if not o or o.customer_id != customer.id:
        raise HTTPException(404, "Заказ не найден")
    return o


@router.post("/orders/{oid}/photos", dependencies=[rate_limit("photo", 30, 600)])
async def upload_photo(oid: int, db: DB, customer: CurrentCustomer, file: UploadFile = File(...)):
    from app.customers import orgs

    o, _ = await orgs.visible_order(db, customer, oid)  # фото в ветку заказа ИП может прислать и владелец
    return await _photo(file, o.tenant_id, f"o{o.id}")


@router.post("/admin/orders/{oid}/photos", dependencies=[rate_limit("photo", 60, 600)])
async def upload_photo_staff(oid: int, db: DB, tenant: CurrentTenant, staff: SalesStaff, file: UploadFile = File(...)):
    from app.orders.admin import _order

    o = await _order(db, tenant, oid, staff=staff)
    return await _photo(file, o.tenant_id, f"o{o.id}")


# ---------------- Претензия ----------------

async def _done_at(db, o: Order):
    return (await db.execute(select(func.max(OrderStatusHistory.created_at)).where(
        OrderStatusHistory.order_id == o.id, OrderStatusHistory.to_status.in_(("done", "assembled"))))).scalar()


async def claim_window(db, o: Order) -> bool:
    """Претензию можно оставить по собранному или завершённому заказу в течение 14 дней."""
    if o.status not in ("assembled", "done"):
        return False
    at = await _done_at(db, o)
    return not at or utcnow() - at <= timedelta(days=CLAIM_DAYS)


class ClaimIn(BaseModel):
    reason: str = Field(pattern="^(" + "|".join(CLAIM_REASONS) + ")$")
    text: str = Field(default="", max_length=2000)
    attachments: list[dict] = Field(default_factory=list, max_length=MAX_PHOTOS)


@router.post("/orders/{oid}/claim", status_code=201, dependencies=[rate_limit("claim", 10, 600), require_module("feedback")])
async def create_claim(oid: int, body: ClaimIn, db: DB, customer: CurrentCustomer):
    from app.orders.router import notify

    o = await _mine(db, customer, oid)
    if not await claim_window(db, o):
        raise HTTPException(409, f"Претензию можно оставить в течение {CLAIM_DAYS} дней после получения заказа — "
                                 "напишите менеджеру в чат")
    if not body.text.strip() and not body.attachments:
        raise HTTPException(422, "Опишите проблему или приложите фото")
    text = f"⚠️ Претензия: {CLAIM_REASONS[body.reason]}" + (f"\n{body.text.strip()}" if body.text.strip() else "")
    # Повтор той же претензии (обрыв связи после того, как сервер её принял, двойное нажатие) — не дублируем
    # сообщение и уведомления менеджерам, возвращаем уже созданную
    if o.claim_status == "open":
        from app.models import OrderMessage
        dup = (await db.execute(select(OrderMessage).where(
            OrderMessage.order_id == o.id, OrderMessage.kind == "claim", OrderMessage.author == "customer",
            OrderMessage.text == text, OrderMessage.created_at > utcnow() - timedelta(minutes=15),
        ).order_by(OrderMessage.id.desc()).limit(1))).scalar_one_or_none()
        if dup:
            return items.message_out(dup)
    m = items.add_message(db, o, "customer", text, attachments=clean_attachments(body.attachments, o), kind="claim")
    o.claim_status, o.claim_at = "open", utcnow()
    await items.mark_read(db, o.id, "customer")
    await db.flush()
    out = items.message_out(m)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "message")
    await notify(o.id, f"claim:{out['id']}")
    return out


class ResolveIn(BaseModel):
    comment: str = Field(default="", max_length=500)


@router.post("/admin/orders/{oid}/claim/resolve")
async def resolve_claim(oid: int, body: ResolveIn, request: Request, db: DB, tenant: CurrentTenant, staff: SalesStaff):
    from app.orders.admin import _order
    from app.orders.work_api import _detail

    o = await _order(db, tenant, oid, staff=staff)
    if o.claim_status != "open":
        raise HTTPException(409, "Открытой претензии нет")
    o.claim_status = "resolved"
    items.system_message(db, o, "Претензия решена" + (f": {body.comment.strip()}" if body.comment.strip() else ""), staff)
    await audit(db, tenant.id, staff.id, "order.claim_resolved", "order", o.id, {"comment": body.comment}, request)
    await db.commit()
    await events.publish(o.tenant_id, o.customer_id, o.id, "message")
    from app.orders.router import notify
    await notify(o.id, f"claimres:{int(utcnow().timestamp())}")  # клиенту: претензия рассмотрена
    return await _detail(db, tenant, o, staff)


# ---------------- Оценка ----------------

class RatingIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=1000)


async def set_rating(db, o: Order, rating: int, comment: str | None) -> bool:
    """Оценка завершённого заказа. Изменить можно в течение 7 дней. True — оценка новая (уведомить менеджеров)."""
    if o.status != "done":
        raise HTTPException(409, "Оценить можно завершённый заказ")
    if o.rated_at and utcnow() - o.rated_at > timedelta(days=RATING_EDIT_DAYS):
        raise HTTPException(409, "Оценку можно изменить в течение 7 дней")
    first = o.rating is None
    o.rating = rating
    if comment is not None:
        o.rating_comment = comment.strip() or None
    o.rated_at = o.rated_at or utcnow()
    stars = "★" * rating + "☆" * (5 - rating)
    items.system_message(db, o, f"Клиент оценил заказ: {stars}" + (f" — «{o.rating_comment}»" if o.rating_comment else ""))
    return first


@router.post("/orders/{oid}/rating", dependencies=[rate_limit("rating", 20, 600), require_module("feedback")])
async def rate_order(oid: int, body: RatingIn, db: DB, customer: CurrentCustomer):
    from app.orders import service
    from app.orders.router import notify

    o = await _mine(db, customer, oid)
    await set_rating(db, o, body.rating, body.comment)
    await db.commit()
    await db.refresh(o)
    await events.publish(o.tenant_id, o.customer_id, o.id, "message")
    await notify(o.id, f"rating:{o.rating}:{int(utcnow().timestamp())}")
    from app.models import Tenant

    return service.client_view(service.order_out(o), await db.get(Tenant, o.tenant_id))


# ---------------- Рейтинг менеджеров ----------------

@router.get("/admin/ratings", dependencies=[require_module("feedback")])
async def ratings(db: DB, tenant: CurrentTenant, staff: CurrentStaff, days: int = Query(0, ge=0, le=3650)):
    """Рейтинг менеджеров по оценкам клиентов. Видящие всех клиентов — всех менеджеров; остальные — только себя."""
    see_all = team.has(staff, "all_clients")
    conds = [Order.tenant_id == tenant.id, Order.rating.is_not(None), Order.manager_id.is_not(None)]
    if days:
        conds.append(Order.rated_at >= utcnow() - timedelta(days=days))
    if not see_all:
        conds.append(Order.manager_id == staff.id)
    rows = (await db.execute(select(Order.manager_id, Order.rating, func.count()).where(*conds)
                             .group_by(Order.manager_id, Order.rating))).all()
    people = {s.id: s for s in (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars()}
    by: dict[int, dict] = {}
    for mid, r, n in rows:
        d = by.setdefault(mid, {"dist": [0, 0, 0, 0, 0]})
        d["dist"][r - 1] += n
    recent = (await db.execute(select(Order).where(*conds, Order.rating_comment.is_not(None))
                               .order_by(Order.rated_at.desc()).limit(40))).scalars().all()
    out = []
    for mid, d in by.items():
        n = sum(d["dist"])
        s = people.get(mid)
        out.append({
            "staff_id": mid, "name": (s.name or s.email) if s else f"#{mid}", "active": bool(s and s.is_active),
            "count": n, "avg": round(sum((i + 1) * c for i, c in enumerate(d["dist"])) / n, 2), "dist": d["dist"],
            "recent": [{"order_id": o.id, "number": o.number, "rating": o.rating, "comment": o.rating_comment,
                        "customer": (o.contact or {}).get("name"), "at": o.rated_at} for o in recent if o.manager_id == mid][:5],
        })
    out.sort(key=lambda x: (-x["avg"], -x["count"]))
    return {"items": out, "see_all": see_all}
