"""Webhook Telegram-бота: inline-кнопки заказов и /start."""
import hmac
import logging

from fastapi import APIRouter, Header, HTTPException, Request
from sqlalchemy import select

from app.core import integrations
from app.core.audit import audit
from app.core.deps import get_redis
from app.models import StaffUser, Tenant
from app.notify import bot
from app.notify import service as ns
from app.notify import telegram as tg

log = logging.getLogger("telegram.webhook")
router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.post("/webhook")
@router.post("/webhook/{which}")
async def webhook(request: Request, which: str = "client",
                  x_telegram_bot_api_secret_token: str | None = Header(default=None)):
    cfg = await integrations.get()
    secret = cfg.tg_webhook_secret
    on = cfg.telegram if which == "client" else cfg.staff_bot if which == "staff" else False
    if not secret or not on or not x_telegram_bot_api_secret_token or \
            not hmac.compare_digest(secret, x_telegram_bot_api_secret_token):
        raise HTTPException(403, "forbidden")
    upd = await request.json()
    # Telegram повторяет update, если не получил 200 — защищаемся от двойной обработки по update_id
    uid = upd.get("update_id")
    if uid is not None and not await get_redis().set(bot.update_key(which, uid), 1, nx=True, ex=3600):
        return {"ok": True}
    tg.current_bot.set(which)
    try:
        await bot.handle(upd)
    except Exception:  # noqa: BLE001 — Telegram повторяет запрос при ошибке, отвечаем 200 и пишем в лог
        log.exception("ошибка обработки update %s", upd.get("update_id"))
    return {"ok": True}


# ---------------- Настройки уведомлений (админка) ----------------
from pydantic import BaseModel, Field  # noqa: E402

from app.core.deps import DB, NotifyAdmin, CurrentStaff, CurrentTenant  # noqa: E402

admin_router = APIRouter(prefix="/api/admin/telegram", tags=["admin-telegram"])


class Recipient(BaseModel):
    chat_id: str = Field(pattern=r"^-?\d{3,20}$")
    name: str = Field(default="", max_length=100)


class RecipientsIn(BaseModel):
    recipients: list[Recipient] = Field(max_length=20)


def _recips(tenant: Tenant) -> list[dict]:
    out = []
    for r in (tenant.settings or {}).get("telegram_recipients") or []:
        out.append({"chat_id": str(r.get("chat_id")), "name": r.get("name") or ""} if isinstance(r, dict)
                   else {"chat_id": str(r), "name": ""})
    return out


@admin_router.get("")
async def tg_settings(db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    bot = None
    error = None
    if await tg.enabled():
        try:
            me = await tg.call("getMe", bot="staff")  # уведомления сотрудникам шлёт бот сотрудников (если подключён)
            bot = {"username": me.get("username"), "name": me.get("first_name")}
        except tg.TelegramError as e:
            error = str(e)
    staff_tg = [{"name": s.name or s.email, "telegram_id": str(s.telegram_id)} for s in (await db.execute(
        select(StaffUser).where(StaffUser.tenant_id == tenant.id, StaffUser.telegram_id.is_not(None),
                                StaffUser.is_active))).scalars()]
    return {"configured": await tg.enabled(), "bot": bot, "error": error, "recipients": _recips(tenant), "staff": staff_tg,
            "username": (await integrations.get()).username("staff") or None,
            "staff_bot": await tg.staff_enabled()}


@admin_router.put("")
async def tg_set_recipients(body: RecipientsIn, request: Request, db: DB, tenant: CurrentTenant, staff: NotifyAdmin):
    seen, out = set(), []
    for r in body.recipients:
        if r.chat_id not in seen:
            seen.add(r.chat_id)
            out.append({"chat_id": r.chat_id, "name": r.name.strip()})
    tenant.settings = {**(tenant.settings or {}), "telegram_recipients": out}
    await audit(db, tenant.id, staff.id, "settings.telegram", "tenant", tenant.id, {"recipients": out}, request)
    await db.commit()
    return await tg_settings(db, tenant, staff)


@admin_router.post("/test")
async def tg_test(db: DB, tenant: CurrentTenant, staff: NotifyAdmin):
    staff_all = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars())
    res = []
    for chat in ns.recipients(tenant, staff_all):
        try:
            await tg.call("sendMessage", bot="staff", chat_id=chat, text=f"✅ Проверка: уведомления «{tenant.title}» приходят сюда.")
            res.append({"chat_id": chat, "ok": True})
        except tg.TelegramError as e:
            res.append({"chat_id": chat, "ok": False, "error": str(e)})
    if not res:
        raise HTTPException(422, "Добавьте хотя бы одного получателя")
    return {"results": res}
