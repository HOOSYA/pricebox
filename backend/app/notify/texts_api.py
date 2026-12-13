"""Админка: тексты и кнопки ботов."""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm.attributes import flag_modified

from app.core import integrations
from app.core.audit import audit
from app.core.deps import DB, CurrentTenant, require_perm
from app.models import StaffUser
from app.notify import telegram as tg
from app.notify import texts

router = APIRouter(prefix="/api/admin/bot-texts", tags=["bot-texts"])
Staff = Annotated[StaffUser, Depends(require_perm("company"))]


def _samples(tenant) -> dict:
    g = texts.global_vars(tenant)
    g = {**g, "phone": g["phone"] or "+7 900 000-00-00", "site": g["site"] or "https://example.ru"}
    return {**g, "name": "Ирина", "manager": "Анна", "price": "Свежее поступление от <b>12 декабря</b>\n366 позиций · 12 новинок",
            "date": "12 декабря", "positions": "366 позиций · 12 новинок", "count": "366", "new": ", новинок — 12",
            "q": "пион", "number": "128", "total": "48 500 ₽"}


def _out(tenant) -> dict:
    ov = texts.overrides(tenant)
    items = {}
    for k, (g, label, kind, _, _) in texts.TEXTS.items():
        items[k] = {"key": k, "label": label, "kind": kind, "limit": texts.LIMITS[kind], "vars": texts.vars_of(k),
                    "default": texts.default_of(tenant, k), "value": ov.get(k) or None}
    return {
        "screens": texts.SCREENS, "texts": items,
        "vars": {n: {"label": lb, "hint": h} for n, (lb, h) in texts.VARS.items()},
        "samples": _samples(tenant),
        "layout": {"menu": texts.menu_layout(tenant)},
        "layout_default": {"menu": texts.MENU_DEFAULT}, "menu_required": list(texts.MENU_REQUIRED), "row_max": texts.ROW_MAX,
    }


@router.get("")
async def get_texts(tenant: CurrentTenant, staff: Staff):
    return _out(tenant)


class TextsIn(BaseModel):
    texts: dict[str, str | None] = {}
    layout: dict[str, list[list[str]] | None] = {}


@router.put("")
async def put_texts(body: TextsIn, db: DB, tenant: CurrentTenant, staff: Staff):
    ov = dict(texts.overrides(tenant))
    for k, v in body.texts.items():
        if k not in texts.TEXTS:
            raise HTTPException(422, f"Нет текста {k}")
        v = (v or "").replace("\r\n", "\n").strip()
        if not v or v == texts.default_of(tenant, k):
            ov.pop(k, None)
            continue
        err = texts.validate(k, v)
        if err:
            raise HTTPException(422, err)
        ov[k] = v
    s = dict(tenant.settings or {})
    s["bot_texts"] = ov
    layout = dict(s.get("bot_layout") or {})
    for k, rows in body.layout.items():
        if k != "menu":
            raise HTTPException(422, f"Нет клавиатуры {k}")
        rows = [r for r in (rows or []) if r]
        if not rows or rows == texts.MENU_DEFAULT:
            layout.pop(k, None)
            continue
        err = texts.check_layout(rows)
        if err:
            raise HTTPException(422, err)
        layout[k] = rows
    s["bot_layout"] = layout
    tenant.settings = s
    flag_modified(tenant, "settings")
    await audit(db, tenant.id, staff.id, "bot_texts.update", "tenant", tenant.id, {"keys": sorted(body.texts), "layout": sorted(body.layout)})
    await db.commit()
    texts.drop_cache()
    return _out(tenant)


@router.post("/apply")
async def apply_profile(tenant: CurrentTenant, staff: Staff):
    """Отправить в мессенджеры то, что хранится у них, а не у нас: в Telegram — описание, команды и кнопку меню,
    в MAX — команды (описание бота MAX задаётся в кабинете business.max.ru, API его не меняет)."""
    from app.notify import maxbot
    from app.notify.integrations_api import connect_bot

    cfg = await integrations.get()
    if not cfg.telegram and not cfg.max_token:
        raise HTTPException(422, "Боты не подключены")
    if cfg.telegram:
        try:
            await connect_bot("client")
            if cfg.staff_bot:
                await connect_bot("staff")
        except tg.TelegramError as e:
            raise HTTPException(502, f"Telegram: {e}")
    if cfg.max_token:
        await maxbot.set_commands(cfg.max_token)
    return {"ok": True, "telegram": cfg.telegram, "max": bool(cfg.max_token)}
