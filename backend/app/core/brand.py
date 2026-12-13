"""Компания и оформление: название, слоган, логотип, фирменный цвет, контакты.

Хранится в tenants.settings["brand"]; название и заголовок прайса — в колонках tenants.name / tenants.title.
"""
import io
import os
import re
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from PIL import Image, ImageOps
from pydantic import BaseModel, Field
from sqlalchemy.orm.attributes import flag_modified

from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, require_perm
from app.models import StaffUser, Tenant

MEDIA_DIR = "/data/media"
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULTS = {
    "short": "",          # подпись в шапке, по умолчанию — название компании
    "tagline": "",        # строка под названием на главной: «оптовые цветы», «стройматериалы оптом»
    "about": "",          # описание для поисковиков и ссылок в мессенджерах
    "search_hint": "Название или артикул",
    "order_note": "Заказ — это заявка менеджеру. Наличие и условия менеджер подтвердит после оформления.",
    "accent": "#7A1230",
    "logo": None,
    "phone": "",
    "email": "",
    "address": "",
}


def brand_of(tenant: Tenant) -> dict:
    b = {**DEFAULTS, **((tenant.settings or {}).get("brand") or {})}
    return {**b, "name": tenant.name, "title": tenant.title, "short": b["short"] or tenant.name}


router = APIRouter(prefix="/api/admin/company", tags=["company"])
Staff = Annotated[StaffUser, Depends(require_perm("company"))]


class BrandIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    short: str = Field("", max_length=60)
    tagline: str = Field("", max_length=120)
    about: str = Field("", max_length=300)
    search_hint: str = Field("", max_length=80)
    order_note: str = Field("", max_length=300)
    accent: str = "#7A1230"
    phone: str = Field("", max_length=40)
    email: str = Field("", max_length=254)
    address: str = Field("", max_length=300)


def _store(tenant: Tenant, patch: dict) -> None:
    s = dict(tenant.settings or {})
    s["brand"] = {**(s.get("brand") or {}), **patch}
    tenant.settings = s
    flag_modified(tenant, "settings")


@router.get("")
async def get_brand(tenant: CurrentTenant, staff: Staff):
    return brand_of(tenant)


@router.put("")
async def put_brand(body: BrandIn, db: DB, tenant: CurrentTenant, staff: Staff):
    if not HEX.match(body.accent):
        raise HTTPException(422, "Цвет — в формате #RRGGBB")
    d = {k: v.strip() for k, v in body.model_dump().items()}
    tenant.name, tenant.title = d.pop("name"), d.pop("title")
    if not d["search_hint"]:
        d["search_hint"] = DEFAULTS["search_hint"]
    _store(tenant, d)
    await audit(db, tenant.id, staff.id, "company.update", "tenant", tenant.id, {})
    await db.commit()
    return brand_of(tenant)


@router.post("/logo")
async def put_logo(db: DB, tenant: CurrentTenant, staff: Staff, file: UploadFile = File(...)):
    data = await file.read(5 * 1024 * 1024 + 1)
    if len(data) > 5 * 1024 * 1024:
        raise HTTPException(413, "Логотип больше 5 МБ")
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception:  # noqa: BLE001
        raise HTTPException(415, "Нужна картинка PNG, JPEG или WebP") from None
    im = ImageOps.exif_transpose(im).convert("RGBA")
    im.thumbnail((512, 512))
    rel = f"t{tenant.id}/brand"
    os.makedirs(os.path.join(MEDIA_DIR, rel), exist_ok=True)
    name = f"logo-{secrets.token_hex(6)}.png"
    im.save(os.path.join(MEDIA_DIR, rel, name), "PNG", optimize=True)
    old = brand_of(tenant).get("logo")
    _store(tenant, {"logo": f"/media/uploads/{rel}/{name}"})
    await audit(db, tenant.id, staff.id, "company.logo", "tenant", tenant.id, {})
    await db.commit()
    _drop(old)
    return brand_of(tenant)


@router.delete("/logo")
async def del_logo(db: DB, tenant: CurrentTenant, staff: Staff):
    old = brand_of(tenant).get("logo")
    _store(tenant, {"logo": None})
    await db.commit()
    _drop(old)
    return brand_of(tenant)


def _drop(url: str | None) -> None:
    if url and url.startswith("/media/uploads/"):
        try:
            os.remove(os.path.join(MEDIA_DIR, url[len("/media/uploads/"):]))
        except OSError:
            pass
