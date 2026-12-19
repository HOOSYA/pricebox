"""Админка → Настройки → «Подключения» (только роль «Разработчик»): Telegram-боты (клиентский и сотрудников) и почта + проверочные отправки.

Токены ботов вводят в админке: хранятся в БД зашифрованными и наружу не отдаются.
Прокси и почтовые реквизиты — только на сервере (.env).
"""
import json
import logging
import os
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.audit import audit

from app.auth.mailer import send_mail
from app.core import integrations
from app.core.config import settings
from app.core.deps import DB, CurrentTenant, DevStaff, rate_limit
from app.notify import telegram as tg

log = logging.getLogger("integrations")
router = APIRouter(prefix="/api/admin/integrations", tags=["admin-integrations"])
DKIM_DIR = "/srv/dkim"


def hook_url(bot: str = "client") -> str:
    return f"{settings.public_url.rstrip('/')}/api/telegram/webhook" + ("/staff" if bot == "staff" else "")


async def connect_bot(bot: str = "client") -> None:
    """Webhook/polling + кнопка меню + команды + описание. Идемпотентно; вызывается при старте воркера и поллера.
    client — кнопка «Каталог» (Mini App прайса); staff — кнопка «Админка» (вход сотрудника по Telegram)."""
    cfg = await integrations.get()
    if bot == "staff" and not cfg.staff_bot:
        return
    base = settings.public_url.rstrip("/")
    if settings.telegram_mode == "webhook":
        await tg.call("setWebhook", bot=bot, url=hook_url(bot), secret_token=cfg.tg_webhook_secret,
                      allowed_updates=["message", "callback_query", "inline_query"])
    else:
        await tg.call("deleteWebhook", bot=bot)  # сообщения забирает сервис bot (app/notify/poller.py)
    from app.core.db import SessionLocal
    from app.notify.bot import COMMANDS_STAFF, client_commands, default_tenant
    from app.notify.texts import render

    async with SessionLocal() as db:
        t = await default_tenant(db)
    cv = {"company": (t.name if t else "")}

    if bot == "staff":
        await tg.call("setChatMenuButton", bot=bot,
                      menu_button={"type": "web_app", "text": "Админка", "web_app": {"url": base + "/admin/login?tg=1"}})
        await tg.call("setMyCommands", bot=bot, commands=COMMANDS_STAFF)
        desc, short = render(t, "bot.staff_about", **cv), render(t, "bot.staff_short", **cv)
    else:
        await tg.call("setChatMenuButton", bot=bot, menu_button={"type": "web_app", "text": render(t, "bot.menu_button"), "web_app": {"url": base + "/"}})
        await tg.call("setMyCommands", bot=bot, commands=client_commands(t))
        desc, short = render(t, "bot.about", **cv), render(t, "bot.short", **cv)
    try:  # текст на экране бота до нажатия «Старт» и в профиле бота
        await tg.call("setMyDescription", bot=bot, description=desc)
        await tg.call("setMyShortDescription", bot=bot, short_description=short)
    except tg.TelegramError:
        pass


async def _tg_status(cfg: integrations.Integrations, bot: str = "client", stored: dict | None = None) -> dict:
    on = cfg.telegram if bot == "client" else cfg.staff_bot
    out = {"configured": on, "username": cfg.username(bot) or None if on else None, "reachable": None, "error": None,
           "webhook": None, "source": ("admin" if (stored or {}).get(bot, {}).get("token") else "env") if on else None}
    if on:
        try:
            me = await tg.call("getMe", bot=bot)
            out["reachable"], out["username"] = True, me.get("username")
            # Поиск «@бот роза» в любом чате работает, только если в @BotFather включён inline-режим (/setinline)
            out["inline"] = bool(me.get("supports_inline_queries")) if bot == "client" else None
            info = await tg.call("getWebhookInfo", bot=bot)
            polling = settings.telegram_mode != "webhook"
            out["webhook"] = {"ok": (not info.get("url")) if polling else info.get("url") == hook_url(bot),
                              "pending": info.get("pending_update_count"), "last_error": info.get("last_error_message"),
                              "mode": "polling" if polling else "webhook"}
        except tg.TelegramError as e:
            out["reachable"], out["error"] = False, str(e)
    return out


def _dkim_record() -> str | None:
    """DNS-запись DKIM, сгенерированная встроенным почтовым сервером (в одну строку)."""
    try:
        files = [f for f in os.listdir(DKIM_DIR) if f.endswith(".txt")]
    except OSError:
        return None
    if not files:
        return None
    raw = open(os.path.join(DKIM_DIR, files[0]), encoding="utf-8").read()
    parts = "".join(p for p in raw.split('"')[1::2])
    return parts or None


@router.get("")
async def status(staff: DevStaff):
    cfg = await integrations.get()
    domain = os.environ.get("MAIL_DOMAIN", "")
    builtin = cfg.smtp_host == "mail"
    stored = await integrations.stored_bots()
    return {
        "telegram": await _tg_status(cfg, "client", stored),
        "telegram_staff": await _tg_status(cfg, "staff", stored),
        "can_store_tokens": bool(settings.secrets_key),
        "fcm": await _fcm_status(),
        "apns": await _apns_status(),
        "smtp": {
            "configured": cfg.email, "builtin": builtin, "from": cfg.smtp_from,
            "relay": os.environ.get("MAIL_RELAYHOST") or None,
            "dns": {
                "domain": domain,
                "spf": f"v=spf1 ip4:{os.environ.get('MAIL_PUBLIC_IP') or 'IP_ВАШЕГО_СЕРВЕРА'} ~all",
                "dkim_name": f"mail._domainkey.{domain}", "dkim": _dkim_record(),
                "dmarc_name": f"_dmarc.{domain}", "dmarc": "v=DMARC1; p=none",
            } if builtin and domain else None,
        },
    }


@router.post("/telegram/connect")
async def reconnect(staff: DevStaff, bot: str = "client"):
    cfg = await integrations.get()
    if not (cfg.telegram if bot == "client" else cfg.staff_bot):
        raise HTTPException(422, "Бот не подключён")
    try:
        await connect_bot(bot)
    except tg.TelegramError as e:
        raise HTTPException(502, str(e))
    return await status(staff)


class BotIn(BaseModel):
    token: str = Field(min_length=20, max_length=100, pattern=r"^\d{5,15}:[A-Za-z0-9_-]{20,80}$")


def _bot_id(token: str) -> str:
    return token.split(":", 1)[0]


@router.put("/bots/{bot}", dependencies=[rate_limit("bot-token", 10, 300)])
async def set_bot(bot: Literal["client", "staff"], body: BotIn, request: Request, db: DB, tenant: CurrentTenant,
                  staff: DevStaff):
    """Сохранить токен бота из @BotFather. Токен проверяется (getMe) и хранится зашифрованным; обратно не отдаётся."""
    if not settings.secrets_key:
        raise HTTPException(422, "На сервере не задан SECRETS_KEY — токен сохранить нельзя")
    cfg = await integrations.get()
    other = cfg.token("client") if bot == "staff" else cfg.staff_token
    if other and _bot_id(other) == _bot_id(body.token):
        raise HTTPException(422, "Это тот же бот, что и " + ("клиентский" if bot == "staff" else "бот сотрудников")
                            + " — для сотрудников нужен отдельный бот из @BotFather")
    try:
        me = await tg.call("getMe", _token=body.token)
    except tg.TelegramError as e:
        raise HTTPException(422, "Telegram не принял токен: " + str(e).removeprefix("Telegram: "))
    if tenant.slug != settings.default_tenant:  # боты общие на сервер и читаются из основного магазина
        raise HTTPException(422, "Боты настраиваются в основном магазине")
    bots = dict((tenant.settings or {}).get("bots") or {})
    bots[bot] = {"token": integrations.encrypt(body.token), "username": me.get("username") or ""}
    tenant.settings = {**(tenant.settings or {}), "bots": bots}
    await audit(db, tenant.id, staff.id, "settings.bot", "tenant", tenant.id, {"bot": bot, "username": me.get("username")},
                request)
    await db.commit()
    integrations.invalidate()
    try:
        await connect_bot(bot)  # поллер подхватит новый токен сам (≤ 15 с + текущий long poll)
    except tg.TelegramError as e:
        log.warning("бот %s сохранён, но не настроен: %s", bot, e)
    return await status(staff)


@router.delete("/bots/{bot}")
async def delete_bot(bot: Literal["client", "staff"], request: Request, db: DB, tenant: CurrentTenant, staff: DevStaff):
    """Убрать токен из админки. Клиентский бот вернётся к токену из .env (если он там есть)."""
    bots = dict((tenant.settings or {}).get("bots") or {})
    if bots.pop(bot, None) is not None:
        tenant.settings = {**(tenant.settings or {}), "bots": bots}
        await audit(db, tenant.id, staff.id, "settings.bot_removed", "tenant", tenant.id, {"bot": bot}, request)
        await db.commit()
        integrations.invalidate()
    return await status(staff)


async def _fcm_status() -> dict:
    from app.notify import fcm

    acc = await fcm.account()
    return {"configured": bool(acc), "project_id": acc["project_id"] if acc else None,
            "client_email": acc["client_email"] if acc else None}


class FcmIn(BaseModel):
    key: str = Field(min_length=100, max_length=20000)


@router.put("/fcm", dependencies=[rate_limit("fcm-key", 10, 300)])
async def set_fcm(body: FcmIn, request: Request, db: DB, tenant: CurrentTenant, staff: DevStaff):
    """Ключ сервисного аккаунта Firebase для push в приложение Android. Хранится зашифрованным, обратно не отдаётся."""
    from app.notify import fcm

    if not settings.secrets_key:
        raise HTTPException(422, "На сервере не задан SECRETS_KEY — ключ сохранить нельзя")
    if tenant.slug != settings.default_tenant:
        raise HTTPException(422, "Уведомления в приложении настраиваются в основном магазине")
    try:
        acc = fcm.parse_account(body.key)
    except ValueError as e:
        raise HTTPException(422, str(e))
    tenant.settings = {**(tenant.settings or {}), "fcm": {"key": integrations.encrypt(json.dumps(acc)),
                                                          "project_id": acc["project_id"]}}
    await audit(db, tenant.id, staff.id, "settings.fcm", "tenant", tenant.id, {"project_id": acc["project_id"]}, request)
    await db.commit()
    integrations.invalidate()
    return await status(staff)


@router.delete("/fcm")
async def delete_fcm(request: Request, db: DB, tenant: CurrentTenant, staff: DevStaff):
    st = dict(tenant.settings or {})
    if st.pop("fcm", None) is not None:
        tenant.settings = st
        await audit(db, tenant.id, staff.id, "settings.fcm_removed", "tenant", tenant.id, {}, request)
        await db.commit()
        integrations.invalidate()
    return await status(staff)


async def _apns_status() -> dict:
    from app.notify import apns

    acc = await apns.account()
    return {"configured": bool(acc), "key_id": acc["key_id"] if acc else None, "team_id": acc["team_id"] if acc else None,
            "bundle_id": acc["bundle_id"] if acc else apns.BUNDLE_ID}


class ApnsIn(BaseModel):
    key: str = Field(min_length=100, max_length=5000)
    key_id: str = Field(min_length=10, max_length=20)
    team_id: str = Field(min_length=10, max_length=20)


@router.put("/apns", dependencies=[rate_limit("apns-key", 10, 300)])
async def set_apns(body: ApnsIn, request: Request, db: DB, tenant: CurrentTenant, staff: DevStaff):
    """Ключ APNs (.p8) для push в приложение iPhone. Хранится зашифрованным, обратно не отдаётся."""
    from app.notify import apns

    if not settings.secrets_key:
        raise HTTPException(422, "На сервере не задан SECRETS_KEY — ключ сохранить нельзя")
    if tenant.slug != settings.default_tenant:
        raise HTTPException(422, "Уведомления в приложении настраиваются в основном магазине")
    try:
        acc = apns.parse_key(body.key, body.key_id, body.team_id)
    except ValueError as e:
        raise HTTPException(422, str(e))
    tenant.settings = {**(tenant.settings or {}), "apns": {"key": integrations.encrypt(json.dumps(acc)),
                                                           "key_id": acc["key_id"], "team_id": acc["team_id"]}}
    await audit(db, tenant.id, staff.id, "settings.apns", "tenant", tenant.id, {"key_id": acc["key_id"]}, request)
    await db.commit()
    integrations.invalidate()
    return await status(staff)


@router.delete("/apns")
async def delete_apns(request: Request, db: DB, tenant: CurrentTenant, staff: DevStaff):
    st = dict(tenant.settings or {})
    if st.pop("apns", None) is not None:
        tenant.settings = st
        await audit(db, tenant.id, staff.id, "settings.apns_removed", "tenant", tenant.id, {}, request)
        await db.commit()
        integrations.invalidate()
    return await status(staff)


@router.post("/smtp/test")
async def smtp_test(staff: DevStaff):
    """Тестовое письмо себе: проверяет, что почтовый сервер принимает письма."""
    try:
        await send_mail(staff.email, "Проверка почты",
                        "Это тестовое письмо. Если оно пришло — письма клиентам (подтверждение email, "
                        "восстановление пароля) тоже доходят.")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Почтовый сервер не принял письмо: {type(e).__name__}: {str(e)[:200]}")
    return {"ok": True, "to": staff.email}
