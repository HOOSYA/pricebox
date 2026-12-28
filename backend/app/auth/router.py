"""Вход и регистрация клиентов. Логика аккаунтов и защиты от дублей — в app.auth.service.

Ответ любого входа через провайдера (Telegram, VK, MAX, ссылка из письма):
  {"status": "ok", "token", "customer"}       — вошли в существующий аккаунт;
  {"status": "linked", "customer"}            — способ входа привязан к текущему аккаунту (link=true);
  {"status": "new", "ticket", …}              — способ входа новый: человек выбирает «создать» или «у меня есть аккаунт».
"""
import base64
import hashlib
import json
import logging
import secrets
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select

from app.auth import bot_guard
from app.notify import email_tpl
from app.auth.service import (
    PROVIDER_FIELD, attach, bearer, claim_email, complete, find_identity, identities_of, issue_session, new_customer,
    require_configured, revoke_all, revoke_sessions, take_ticket,
)
from app.core import integrations
from app.core.audit import audit
from app.core.config import settings
from app.core.deps import DB, CurrentCustomer, CurrentTenant, OptCustomer, clear_hits, get_redis, hit, hits, rate_limit
from app.core.security import (
    TelegramAuthError, expires_in, hash_password, new_token, token_hash, utcnow, verify_login_widget,
    verify_password, verify_webapp_init_data,
)
from app.models import AuthIdentity, Customer, EmailToken, Session

log = logging.getLogger("auth")
router = APIRouter(prefix="/api/auth", tags=["auth"])
me_router = APIRouter(prefix="/api/me", tags=["me"])


def customer_out(c: Customer, identities: list[AuthIdentity] | None = None) -> dict:
    d = {"id": c.id, "name": c.name, "phone": c.phone, "email": c.email, "company": c.company,
         "access": c.access or "approved",  # approved | pending | rejected — см. app.customers.access
         "contacts": [x for x in (c.contacts or []) if isinstance(x, dict)],
         "discount_pct": float(c.discount_pct or 0)}  # персональная скидка — видна в корзине и заказе
    if identities is not None:
        d["providers"] = sorted({i.provider for i in identities if i.verified_at or i.secret_hash})
    return d


async def _out(db, customer: Customer) -> dict:
    out = customer_out(customer, await identities_of(db, customer))
    out["staff_role"] = await _staff_role(db, customer)  # кнопка «Управление» видна сразу после входа
    from app.customers import orgs

    out.update(await orgs.me_brief(db, customer))  # ИП: организация, роль; скидка — общая скидка ИП
    return out


async def _finish(db: DB, request: Request, tenant, customer: Customer, alert: bool = False) -> dict:
    """Сессия этому устройству. alert — вход с нового для аккаунта устройства сообщается владельцу (бот или письмо,
    app.auth.bot_guard.notify_login); не нужен там, где человек сам доказал владение мессенджером (Mini App)."""
    token = await issue_session(db, request, tenant, "customer", customer.id)
    await db.commit()
    new = await bot_guard.remember("c", customer.id, request.headers.get("x-device"))  # знакомое устройство
    if new and alert:
        try:
            await bot_guard.notify_login(db, tenant, customer, request)
        except Exception as e:  # noqa: BLE001 — уведомление не должно ломать вход
            log.info("уведомление о входе: %s", type(e).__name__)
    return {"status": "ok", "token": token, "customer": await _out(db, customer)}


async def _result(db: DB, request: Request, tenant, provider: str, uid: str, profile: dict,
                  current: Customer | None, link: bool, verified: bool = True, alert: bool = False) -> dict:
    status, res = await complete(db, tenant, provider, uid, profile, current, link, verified)
    if status == "new":
        await db.commit()
        return res
    if status == "linked":
        await db.commit()
        return {"status": "linked", "customer": await _out(db, res)}
    return await _finish(db, request, tenant, res, alert)


@router.get("/providers")
async def providers(tenant: CurrentTenant):
    from app.customers import access

    cfg = await integrations.get()
    acc = access.settings_of(tenant)
    return {
        "email": cfg.auth_on("email"),
        "email_password": cfg.auth_on("email") and cfg.auth_on("email_password"),
        "email_magic": cfg.auth_on("email") and cfg.auth_on("email_magic") and cfg.email,
        "telegram": cfg.tg_login,                      # вход через бота (работает в любом браузере)
        "telegram_widget": cfg.tg_login and cfg.auth_on("telegram_widget"),
        "telegram_bot": (await integrations.client_username()) or None,
        "vk": cfg.vk,
        "max": cfg.max,
        "max_bot": cfg.max_username or None,
        # регистрация по email требует перейти по ссылке из письма (Настройки → Доступ у разработчика)
        "email_verification": cfg.email and acc["email_verify"],
        "approval": acc["approval"],
        "password_reset": cfg.email,
    }


# ---------- Билет первого входа ----------

class TicketIn(BaseModel):
    ticket: str = Field(max_length=100)


@router.post("/ticket/create", dependencies=[rate_limit("ticket", 20, 600)])
async def ticket_create(body: TicketIn, request: Request, db: DB, tenant: CurrentTenant):
    """«Создать аккаунт» на экране первого входа."""
    d = await take_ticket(tenant, body.ticket)
    if ident := await find_identity(db, tenant, d["p"], d["u"]):  # успели создать в другой вкладке
        return await _finish(db, request, tenant, await db.get(Customer, ident.customer_id))
    c = await new_customer(db, tenant, d["pr"].get("name") or "")
    c = await attach(db, tenant, c, d["p"], d["u"], d["pr"], d["v"])
    return await _finish(db, request, tenant, c)


@router.post("/ticket/attach")
async def ticket_attach(body: TicketIn, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    """«У меня уже есть аккаунт»: после входа старым способом новый привязывается к аккаунту."""
    d = await take_ticket(tenant, body.ticket)
    c = await attach(db, tenant, customer, d["p"], d["u"], d["pr"], d["v"])
    await db.commit()
    return {"status": "linked", "customer": await _out(db, c)}


# ---------- Telegram ----------

class WebAppIn(BaseModel):
    init_data: str = Field(max_length=8192)
    link: bool = False


def _tg_profile(u: dict) -> dict:
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
    return {"name": name, "username": u.get("username"), "photo_url": u.get("photo_url"),
            "language_code": u.get("language_code"), "allows_write_to_pm": u.get("allows_write_to_pm")}


@router.post("/telegram/webapp", dependencies=[rate_limit("tg", 30, 60)])
async def telegram_webapp(body: WebAppIn, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    """Вход из Telegram Mini App: initData проверяется на сервере."""
    cfg = await integrations.get()
    require_configured(cfg.telegram, "Telegram-бот")
    try:
        data = verify_webapp_init_data(body.init_data, cfg.tg_token, settings.telegram_initdata_max_age)
    except TelegramAuthError as e:
        raise HTTPException(401, f"Telegram: {e}")
    u = data["user"]
    return await _result(db, request, tenant, "telegram", str(u["id"]), _tg_profile(u), current, body.link)


@router.post("/telegram/widget", dependencies=[rate_limit("tg", 30, 60)])
async def telegram_widget(body: dict, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    """Вход через Telegram Login Widget (нужен /setdomain у @BotFather)."""
    cfg = await integrations.get()
    require_configured(cfg.tg_login and cfg.auth_on("telegram_widget"), "Вход через виджет Telegram")
    allowed = {"id", "first_name", "last_name", "username", "photo_url", "auth_date", "hash"}
    try:
        data = verify_login_widget({k: v for k, v in body.items() if k in allowed},
                                   cfg.tg_token, settings.telegram_initdata_max_age)
    except TelegramAuthError as e:
        raise HTTPException(401, f"Telegram: {e}")
    return await _result(db, request, tenant, "telegram", str(data["id"]), _tg_profile(data), current,
                         bool(body.get("link")), alert=True)


# ---------- Вход через бота (Telegram и MAX) ----------
# Сайт показывает ссылку на бота с одноразовым кодом → человек нажимает «Старт» и подтверждает вход кнопкой →
# страница (опрашивая /bot/poll) входит. Работает в любом браузере и на любом устройстве, домен боту не нужен.

BOT_TTL = bot_guard.TTL  # 3 минуты: подсунутая ссылка быстро сгорает


class BotStartIn(BaseModel):
    provider: str = Field(pattern="^(telegram|max)$")
    link: bool = False
    # Вход начат из Mini App Telegram: initData доказывает, кто держит телефон, — подтверждение тем же человеком
    # считается входом на том же устройстве
    init_data: str | None = Field(default=None, max_length=8192)


device_of = bot_guard.device_of  # «Chrome, Windows» — по User-Agent


@router.post("/bot/start", dependencies=[rate_limit("bot-login", 20, 300)])
async def bot_start(body: BotStartIn, request: Request, tenant: CurrentTenant, current: OptCustomer):
    import time

    cfg = await integrations.get()
    if body.provider == "telegram":
        tg_name = await integrations.client_username()
        require_configured(cfg.tg_login and tg_name, "Вход через Telegram")
    else:
        require_configured(cfg.max and cfg.max_username, "Вход через MAX")
    if body.link and not current:
        raise HTTPException(401, "Войдите в аккаунт, чтобы привязать способ входа")
    tgu = None
    if body.init_data and body.provider == "telegram":
        try:
            tgu = str(verify_webapp_init_data(body.init_data, cfg.tg_token, settings.telegram_initdata_max_age)["user"]["id"])
        except (TelegramAuthError, KeyError, TypeError):
            tgu = None
    code = secrets.token_urlsafe(18)
    pin = bot_guard.new_pin()
    await get_redis().set(f"auth:bot:{code}", json.dumps({
        "t": tenant.id, "p": body.provider, "s": "wait", "link": current.id if body.link and current else None,
        "name": (current.name or current.email or "") if body.link and current else "",
        "dev": device_of(request.headers.get("user-agent") or ""),
        "dev_id": bot_guard.device_ok(request.headers.get("x-device")), "pin": pin, "ts": time.time(), "tgu": tgu,
    }), ex=BOT_TTL)
    url = (f"https://t.me/{tg_name}?start=in_{code}" if body.provider == "telegram"
           else f"https://max.ru/{cfg.max_username}?start=in_{code}")
    # pin — код сверки: сайт показывает его, в боте нужно нажать такой же
    return {"code": code, "url": url, "expires_in": BOT_TTL, "pin": pin}


async def _ident_cid(db, tenant_id: int, provider: str, uid: str) -> int | None:
    return (await db.execute(select(AuthIdentity.customer_id).where(
        AuthIdentity.tenant_id == tenant_id, AuthIdentity.provider == provider,
        AuthIdentity.provider_uid == uid))).scalar_one_or_none()


async def _bot_login(db, request: Request, tenant, st: dict, current, link: bool) -> dict:
    """Вход/привязка по подтверждению из бота. Вход с нового для аккаунта устройства — сообщение в бот
    «Выполнен вход… Не вы? Завершить все сеансы»."""
    dev_id = request.headers.get("x-device")
    cid0 = await _ident_cid(db, tenant.id, st["p"], st["uid"])
    was = await bot_guard.is_known("c", cid0, dev_id)
    res = await _result(db, request, tenant, st["p"], st["uid"], st.get("profile") or {}, current, link)
    if res.get("status") == "ok" and not was:
        bot_guard.login_alert("max" if st["p"] == "max" else "client", st["uid"],
                              device_of(request.headers.get("user-agent") or ""), "c:outall")
    return res


@router.get("/bot/poll", dependencies=[rate_limit("bot-poll", 120, 60)])
async def bot_poll(code: str, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    r = get_redis()
    raw = await r.get(f"auth:bot:{code[:64]}")
    if not raw:
        return {"status": "expired"}
    st = json.loads(raw)
    if st["t"] != tenant.id:
        return {"status": "expired"}
    if st["s"] == "no":
        await r.delete(f"auth:bot:{code[:64]}")
        # reason: notme — в боте нажали «Это не я»; pin — нажали не тот код; no — отказ
        return {"status": "cancelled", "reason": st.get("why") or "no"}
    if st["s"] == "away":
        # Аккаунт сотрудника или объединение: вход выполнится по кнопке в боте — на устройстве владельца Telegram
        await r.delete(f"auth:bot:{code[:64]}")
        return {"status": "elsewhere"}
    if st["s"] != "ok":
        return {"status": "wait"}
    if not await r.delete(f"auth:bot:{code[:64]}"):  # два одновременных опроса — входит только один
        return {"status": "wait"}
    link = st.get("link")
    if link and (not current or current.id != link):
        raise HTTPException(403, "Привязка начата из другого аккаунта")
    return await _bot_login(db, request, tenant, st, current, bool(link))


class HandoffIn(BaseModel):
    token: str = Field(max_length=100)


@router.post("/bot/handoff", dependencies=[rate_limit("bot-handoff", 20, 300)])
async def bot_handoff(body: HandoffIn, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    """Кнопка «Войти на этом устройстве» из бота: вход там, где её нажали (у владельца Telegram/MAX)."""
    d = await bot_guard.handoff_take(body.token)
    if not d or d.get("t") != tenant.id or d.get("kind") != "customer":
        raise HTTPException(410, "Ссылка устарела или уже использована — начните вход заново")
    link = d.get("link")
    if link and (not current or current.id != link):
        raise HTTPException(403, f"Откройте ссылку в браузере, где вы вошли в аккаунт «{d.get('name') or 'на сайте'}», "
                                 "или начните привязку заново на этом устройстве")
    await audit(db, tenant.id, None, "auth.bot_handoff", "customer", link, {"provider": d["p"]}, request)
    return await _bot_login(db, request, tenant, d, current, bool(link))


async def _audit_bot(tenant_id: int, action: str, st: dict, uid: str) -> None:
    from app.core.db import SessionLocal

    async with SessionLocal() as db:
        await audit(db, tenant_id, None, action, "auth", None,
                    {"provider": st.get("p"), "device": st.get("dev"), "uid": uid, "link": st.get("link")})
        await db.commit()


async def bot_confirm(code: str, provider: str, uid: str, profile: dict, ok: bool, pin=None) -> dict:
    """Вызывает бот: нажали код (ok, pin) или «Это не я» (ok=False).
    → {"error": текст} | {"denied": True} | {"handoff": ссылка для кнопки «Войти на этом устройстве»} | {}."""
    from app.core.db import SessionLocal

    r = get_redis()
    key = f"auth:bot:{code[:64]}"
    if not await r.set(f"{key}:lock", 1, nx=True, ex=10):  # двойное нажатие — обрабатываем одно
        return {"error": "Подождите…"}
    try:
        raw = await r.get(key)
        if not raw:
            return {"error": "Ссылка устарела — обновите страницу входа на сайте."}
        st = json.loads(raw)
        if st["p"] != provider or st["s"] != "wait":
            return {"error": "Ссылка уже использована."}
        if not ok:
            st.update({"s": "no", "why": "notme", "uid": uid})
            await r.set(key, json.dumps(st), xx=True, keepttl=True)
            await _audit_bot(st["t"], "auth.bot_login_denied", st, uid)
            return {"denied": True}
        if not bot_guard.pin_ok(st, pin):
            st.update({"s": "no", "why": "pin", "uid": uid})
            await r.set(key, json.dumps(st), xx=True, keepttl=True)
            await _audit_bot(st["t"], "auth.bot_login_bad_pin", st, uid)
            return {"error": "Код не совпал — вход отменён. Если входили вы, начните вход на сайте заново "
                             "и нажмите код, который показан на экране."}
        async with SessionLocal() as db:
            away = await bot_guard.needs_handoff(db, st, uid)
        if away:
            tok = await bot_guard.handoff_create({"kind": "customer", "t": st["t"], "p": provider, "uid": uid,
                                                  "profile": profile, "link": st.get("link"), "name": st.get("name")})
            st.update({"s": "away", "uid": uid})
            await r.set(key, json.dumps(st), xx=True, keepttl=True)
            return {"handoff": bot_guard.site(f"/login?bh={tok}")}
        st.update({"s": "ok", "uid": uid, "profile": profile})
        await r.set(key, json.dumps(st), xx=True, keepttl=True)
        return {}
    finally:
        await r.delete(f"{key}:lock")


async def bot_describe(code: str, provider: str) -> dict | None:
    """Что подтверждает человек в боте: вход или привязку (и к какому аккаунту), где и когда начат вход, код сверки."""
    raw = await get_redis().get(f"auth:bot:{code[:64]}")
    if not raw:
        return None
    st = json.loads(raw)
    if st["p"] != provider or st["s"] != "wait":
        return None
    return {"link": bool(st.get("link")), "name": st.get("name") or "", "device": st.get("dev") or "",
            "pin": st.get("pin"), "ts": st.get("ts")}


# ---------- VK ID (OAuth 2.1 + PKCE) ----------
# Адрес возврата — серверный (/api/auth/vk/callback): VK ID требует, чтобы на странице обмена кода не было скриптов.
# Сервер обменивает код, кладёт результат под одноразовый код и отправляет браузер на /auth/done.

VK_ID = "https://id.vk.ru"
DONE_TTL = 300


def vk_redirect() -> str:
    return f"{settings.public_url.rstrip('/')}/api/auth/vk/callback"


VK_STATE_TTL = 600


@router.get("/vk/start", dependencies=[rate_limit("vk", 30, 60)])
async def vk_start(request: Request, tenant: CurrentTenant, current: OptCustomer, link: bool = False, next: str = "/"):
    """state одноразовый (10 минут) и привязан к браузеру, начавшему вход (метка X-Device): обратный вызов VK,
    подсунутый в чужой браузер, там не войдёт (login CSRF) и не привяжет чужой VK."""
    cfg = await integrations.get()
    require_configured(cfg.vk, "VK ID")
    if link and not current:
        raise HTTPException(401, "Войдите в аккаунт, чтобы привязать VK")
    dh = bot_guard.dev_hash(request.headers.get("x-device"))
    if not dh:
        raise HTTPException(400, "Браузер не сохраняет данные сайта — разрешите их или войдите другим способом")
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(32)
    await get_redis().set(f"vk:state:{state}", json.dumps({
        "v": verifier, "t": tenant.id, "link": current.id if link and current else None, "dh": dh,
        "next": next if next.startswith("/") and not next.startswith(("//", "/\\")) and "\\" not in next else "/",
    }), ex=VK_STATE_TTL)
    scope = " ".join(["vkid.personal_info"] + [s for s in ("email", "phone") if cfg.auth_on(f"vk_{s}")])
    params = {"response_type": "code", "client_id": cfg.vk_client_id, "redirect_uri": vk_redirect(), "state": state,
              "code_challenge": challenge, "code_challenge_method": "S256", "scope": scope}
    return {"url": f"{VK_ID}/authorize?{urlencode(params)}"}


async def _done(payload: dict) -> str:
    c = secrets.token_urlsafe(24)
    await get_redis().set(f"auth:done:{c}", json.dumps(payload), ex=DONE_TTL)
    return c


@router.get("/vk/callback", include_in_schema=False)
async def vk_callback(request: Request, code: str = "", state: str = "", device_id: str = "", error: str = ""):
    base = settings.public_url.rstrip("/")
    fail = lambda m: RedirectResponse(f"{base}/auth/done?{urlencode({'error': m})}", 302)  # noqa: E731
    st_raw = await get_redis().getdel(f"vk:state:{state[:100]}") if state else None
    if error or not code:
        return fail("Вход через VK отменён")
    if not st_raw:
        return fail("Сессия входа VK устарела — попробуйте ещё раз")
    st = json.loads(st_raw)
    cfg = await integrations.get()
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            tj = (await http.post(f"{VK_ID}/oauth2/auth", data={
                "grant_type": "authorization_code", "code": code, "code_verifier": st["v"],
                "client_id": cfg.vk_client_id, "device_id": device_id, "redirect_uri": vk_redirect(), "state": state,
            })).json()
            if "access_token" not in tj:
                log.warning("VK token: %s", tj.get("error"))
                return fail(f"VK: {tj.get('error_description') or tj.get('error') or 'ошибка входа'}")
            info = (await http.post(f"{VK_ID}/oauth2/user_info", data={
                "client_id": cfg.vk_client_id, "access_token": tj["access_token"]})).json()
    except httpx.HTTPError:
        return fail("VK ID временно недоступен — попробуйте позже")
    u = info.get("user") or {}
    uid = str(u.get("user_id") or tj.get("user_id") or "")
    if not uid:
        return fail("VK: не удалось получить профиль")
    profile = {"name": " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x),
               "email": u.get("email"), "phone": u.get("phone"), "avatar": u.get("avatar")}
    c = await _done({"t": st["t"], "p": "vk", "u": uid, "pr": profile, "link": st.get("link"), "dh": st.get("dh")})
    return RedirectResponse(f"{base}/auth/done?{urlencode({'c': c, 'next': st.get('next') or '/'})}", 302)


class DoneIn(BaseModel):
    c: str = Field(max_length=100)


@router.post("/done", dependencies=[rate_limit("done", 30, 60)])
async def auth_done(body: DoneIn, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    raw = await get_redis().getdel(f"auth:done:{body.c}")
    d = json.loads(raw) if raw else None
    if not d or d["t"] != tenant.id:
        raise HTTPException(400, "Ссылка входа устарела — попробуйте ещё раз")
    if not bot_guard.same_origin(d, request):
        # Вход начат в другом браузере: подсунутая ссылка возврата из VK (вход в чужой аккаунт / привязка чужого VK)
        await audit(db, tenant.id, None, "auth.vk_other_browser", "auth", None, {"link": d.get("link")}, request)
        await db.commit()
        raise HTTPException(403, {"code": "other_browser", "message": "Вход через VK начат в другом браузере. "
                                  "Если входите вы — начните вход заново на этой странице."})
    if d.get("link") and (not current or current.id != d["link"]):
        raise HTTPException(403, "Привязка начата из другого аккаунта")
    return await _result(db, request, tenant, d["p"], d["u"], d["pr"], current, bool(d.get("link")), alert=True)


# ---------- MAX: мини-приложение ----------

@router.post("/max/webapp", dependencies=[rate_limit("max", 30, 60)])
async def max_webapp(body: WebAppIn, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    """Вход из мини-приложения MAX по window.WebApp.initData. Подпись — HMAC-SHA256 с ключом
    HMAC_SHA256("WebAppData", токен бота), как описано в dev.max.ru/docs/webapps/validation."""
    cfg = await integrations.get()
    require_configured(cfg.max, "MAX")
    try:
        data = verify_webapp_init_data(body.init_data, cfg.max_token, settings.telegram_initdata_max_age)
    except TelegramAuthError as e:
        raise HTTPException(401, f"MAX: {e}")
    u = data["user"]
    profile = {"name": " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x),
               "username": u.get("username"), "photo_url": u.get("photo_url")}
    return await _result(db, request, tenant, "max", str(u["id"]), profile, current, body.link)


# ---------- Почта ----------

class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class TokenIn(BaseModel):
    token: str = Field(max_length=200)


class ResetIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=128)


class EmailIn(BaseModel):
    email: EmailStr


async def _email_token(db: DB, tenant, email: str, purpose: str, hours: float, customer_id: int | None = None,
                       request: Request | None = None, extra: dict | None = None) -> str:
    """Одноразовая ссылка из письма. request — запомнить, откуда её запросили (браузер, устройство, время):
    по этому сайт отличает «открыл там же, где запросил» от «открыл на другом устройстве» (app.auth.bot_guard)."""
    token = new_token()
    db.add(EmailToken(tenant_id=tenant.id, email=email, purpose=purpose, token_hash=token_hash(token),
                      expires_at=expires_in(hours=hours), customer_id=customer_id))
    if request is not None:
        await get_redis().set(f"auth:mreq:{token_hash(token)}", json.dumps({**bot_guard.origin(request), **(extra or {})}),
                              ex=int(hours * 3600))
    return token


async def _origin_of(token: str) -> dict | None:
    raw = await get_redis().get(f"auth:mreq:{token_hash(token)}") if token else None
    return json.loads(raw) if raw else None


async def _peek(db: DB, tenant, token: str, purpose: str) -> EmailToken:
    t = (await db.execute(select(EmailToken).where(EmailToken.token_hash == token_hash(token)))).scalar_one_or_none()
    if not t or t.tenant_id != tenant.id or t.purpose != purpose or t.used_at or t.expires_at < utcnow():
        raise HTTPException(400, "Ссылка недействительна или устарела")
    return t


async def _consume(db: DB, tenant, token: str, purpose: str) -> EmailToken:
    t = await _peek(db, tenant, token, purpose)
    t.used_at = utcnow()
    return t


async def _email_ident(db: DB, tenant, email: str) -> AuthIdentity | None:
    return await find_identity(db, tenant, "email", email)


MAIL_PER_ADDRESS = (5, 3600)  # писем со ссылками на один адрес в час — чтобы через сайт нельзя было засыпать чужой ящик
LOGIN_FAILS = (20, 900)       # неудачных паролей к одной почте за 15 минут — с любых IP


async def _mail_quota(tenant, email: str) -> None:
    await hit(f"mail:{tenant.id}:{email}", *MAIL_PER_ADDRESS,
              message="На этот адрес уже отправлено несколько писем — проверьте почту (и «Спам») или попробуйте через час")


async def _email_on(what: str = "email_password"):
    cfg = await integrations.get()
    if not (cfg.auth_on("email") and cfg.auth_on(what)):
        raise HTTPException(403, "Этот способ входа отключён")
    return cfg


@router.post("/email/register", dependencies=[rate_limit("email", 10, 600)])
async def email_register(body: RegisterIn, request: Request, db: DB, tenant: CurrentTenant):
    """Регистрация по почте и паролю — всегда новый аккаунт. Если включено подтверждение почты — сессия выдаётся
    после перехода по ссылке из письма."""
    from app.customers import access

    cfg = await _email_on()
    must_verify = cfg.email and access.settings_of(tenant)["email_verify"]
    email = body.email.lower()
    ident = await _email_ident(db, tenant, email)
    if ident and ident.secret_hash:
        # Не перезаписываем пароль существующего аккаунта (даже неподтверждённого) — иначе его можно перехватить
        raise HTTPException(409, "Этот email уже зарегистрирован — войдите" + (" или восстановите пароль" if cfg.email else ""))
    if ident:  # почта уже привязана (вход по ссылке / привязка из профиля) — пароль задаётся в профиле или сбросом
        raise HTTPException(409, "Этот email уже привязан к аккаунту — войдите по ссылке из письма или восстановите пароль")
    customer = await new_customer(db, tenant, body.name)
    customer.email = email
    db.add(AuthIdentity(tenant_id=tenant.id, customer_id=customer.id, provider="email", provider_uid=email,
                        secret_hash=hash_password(body.password), data={}))
    await db.flush()
    ident = await _email_ident(db, tenant, email)
    verify_token = await _email_token(db, tenant, email, "verify", 72, request=request) if cfg.email and (
        must_verify or settings.email_verification) else None
    if must_verify:
        await db.commit()
        await _send_verify(email, verify_token, tenant)
        return {"ok": True, "verify": True, "email": email}
    out = await _finish(db, request, tenant, customer)
    if verify_token:
        await _send_verify(email, verify_token, tenant)
    return {"ok": True, **out}


def _brand(tenant) -> str:
    return tenant.name or tenant.title


async def _send_verify(email: str, token: str, tenant) -> None:
    await _mail_later(email, *email_tpl.verify_email(tenant, f"{settings.public_url}/auth/email/verify?token={token}"))


@router.post("/email/resend", dependencies=[rate_limit("email", 10, 600)])
async def email_resend(body: EmailIn, request: Request, db: DB, tenant: CurrentTenant):
    """Повторное письмо подтверждения. Ответ всегда одинаковый — не раскрываем, есть ли такой email."""
    cfg = await integrations.get()
    email = body.email.lower()
    ident = await _email_ident(db, tenant, email)
    await _mail_quota(tenant, email)
    if cfg.email and ident and ident.secret_hash and not ident.verified_at:
        token = await _email_token(db, tenant, email, "verify", 72, request=request)
        await db.commit()
        await _send_verify(email, token, tenant)
    return {"ok": True}


async def _mail_later(to: str, subject: str, text: str, html: str | None = None) -> None:
    """Письмо уходит фоном (воркер повторит при временной ошибке) — запрос не ждёт почтовый сервер."""
    from app.core.queue import enqueue

    try:
        await enqueue("send_email", to, subject, text, html)
    except Exception:  # noqa: BLE001
        log.exception("не удалось поставить письмо в очередь")


class VerifyIn(BaseModel):
    token: str = Field(max_length=200)
    confirm: bool = False  # «Да, это я» — ссылку открыли не там, где регистрировались
    deny: bool = False     # «Я не регистрировался» — регистрация чужой почты отменяется


async def _cancel_registration(db: DB, tenant, email: str) -> None:
    """Владелец почты не регистрировался: неподтверждённый вход по почте (с чужим паролем) удаляется,
    пустой аккаунт — тоже, сеансы зарегистрировавшего закрываются."""
    from app.auth.service import _orders_count

    ident = await _email_ident(db, tenant, email)
    if not ident or ident.verified_at:
        return
    c = await db.get(Customer, ident.customer_id)
    await db.delete(ident)
    await db.flush()
    if not c:
        return
    await revoke_sessions(db, c.id)
    if not await identities_of(db, c) and not await _orders_count(db, c.id):
        await db.delete(c)
    elif (c.email or "").lower() == email:
        c.email = None


@router.post("/email/verify")
async def email_verify(body: VerifyIn, request: Request, db: DB, tenant: CurrentTenant):
    """Подтверждение почты. Открыли не там, где регистрировались, — сначала вопрос «это вы регистрировались
    с такого-то устройства?»: иначе чужую почту можно зарегистрировать со своим паролем и попросить владельца
    «подтвердить» (аккаунт с его почтой и паролем злоумышленника)."""
    t = await _peek(db, tenant, body.token, "verify")
    o = await _origin_of(body.token)
    if body.deny:
        t.used_at = utcnow()
        await _cancel_registration(db, tenant, t.email)
        await audit(db, tenant.id, None, "auth.verify_denied", "auth", None, {"device": (o or {}).get("dev")}, request)
        await db.commit()
        return {"status": "denied"}
    if o and not body.confirm and not bot_guard.same_origin(o, request):
        return {"status": "confirm", "email": t.email, "device": o.get("dev") or "", "when": bot_guard.when(o.get("ts"))}
    t.used_at = utcnow()
    ident = await _email_ident(db, tenant, t.email)
    if not ident:
        raise HTTPException(400, "Аккаунт не найден")
    ident.verified_at = ident.verified_at or utcnow()
    customer = await db.get(Customer, ident.customer_id)
    if not customer.email:
        customer.email = t.email
    return await _finish(db, request, tenant, customer)


@router.post("/email/login", dependencies=[rate_limit("email-login", 10, 300)])
async def email_login(body: LoginIn, request: Request, db: DB, tenant: CurrentTenant):
    await _email_on()
    email = body.email.lower()
    fails = f"login-fail:{tenant.id}:{email}"
    if await hits(fails) >= LOGIN_FAILS[0]:
        raise HTTPException(429, "Слишком много неверных паролей к этой почте — подождите 15 минут или восстановите пароль")
    ident = await _email_ident(db, tenant, email)
    if not ident or not ident.secret_hash or not verify_password(ident.secret_hash, body.password):
        await hit(fails, LOGIN_FAILS[0] + 1, LOGIN_FAILS[1])
        raise HTTPException(401, "Неверный email или пароль")
    await clear_hits(fails)
    if not ident.verified_at and await _verify_required(tenant, ident):
        raise HTTPException(403, {"code": "email_unverified", "email": ident.provider_uid,
                                  "message": "Подтвердите email: откройте ссылку из письма. Письма нет — отправим ещё раз."})
    customer = await db.get(Customer, ident.customer_id)
    customer.last_seen_at = utcnow()
    return await _finish(db, request, tenant, customer, alert=True)


async def _verify_required(tenant, ident: AuthIdentity) -> bool:
    """Подтверждение обязательно, если оно включено, почта работает и аккаунт создан после включения
    (старые аккаунты не блокируем — иначе люди без писем потеряли бы вход)."""
    from datetime import datetime

    from app.customers import access

    a = access.settings_of(tenant)
    if not a["email_verify"] or not (await integrations.get()).email:
        return False
    since = a.get("email_verify_since")
    return not since or (ident.created_at and ident.created_at >= datetime.fromisoformat(since))


@router.post("/email/forgot", dependencies=[rate_limit("email", 10, 600)])
async def email_forgot(body: EmailIn, request: Request, db: DB, tenant: CurrentTenant):
    cfg = await integrations.get()
    if not cfg.email:
        raise HTTPException(503, "Восстановление пароля по почте пока недоступно — напишите менеджеру")
    email = body.email.lower()
    await _mail_quota(tenant, email)
    if await _email_ident(db, tenant, email):
        token = await _email_token(db, tenant, email, "reset", 2, request=request)
        await db.commit()
        await _mail_later(email, *email_tpl.reset_password(tenant, f"{settings.public_url}/auth/email/reset?token={token}"))
    return {"ok": True}  # одинаковый ответ — не раскрываем, есть ли такой email


@router.post("/email/reset")
async def email_reset(body: ResetIn, request: Request, db: DB, tenant: CurrentTenant):
    t = await _consume(db, tenant, body.token, "reset")
    ident = await _email_ident(db, tenant, t.email)
    if not ident:
        raise HTTPException(400, "Аккаунт не найден")
    ident.secret_hash = hash_password(body.password)
    ident.verified_at = ident.verified_at or utcnow()
    customer = await db.get(Customer, ident.customer_id)
    await revoke_sessions(db, customer.id)  # новый пароль — выходим на всех устройствах (кроме этого входа)
    await clear_hits(f"login-fail:{tenant.id}:{t.email}")
    return await _finish(db, request, tenant, customer, alert=True)


# Вход по ссылке из письма — без пароля. Для нового адреса — тот же выбор «создать / у меня есть аккаунт».

MAGIC_TTL_H = 0.5
# Сессию по ссылке получает устройство, ГДЕ ССЫЛКУ ОТКРЫЛИ. Запросившее устройство (оно ждёт, опрашивая
# /email/magic/poll) входит само, только если ссылку открыли в том же браузере (метка X-Device). Открыли на другом —
# там предлагают «войти и на том устройстве»: нажать код сверки, который показан на запросившем экране (как в боте).
# Злоумышленник, запросивший вход на чужую почту, без кода и согласия владельца не войдёт; аккаунт сотрудника —
# только там, где открыли.


def _mwait(rid: str) -> str:
    return f"auth:mwait:{rid[:64]}"


@router.post("/email/magic", dependencies=[rate_limit("email", 10, 600)])
async def email_magic(body: EmailIn, request: Request, db: DB, tenant: CurrentTenant):
    cfg = await _email_on("email_magic")
    if not cfg.email:
        raise HTTPException(503, "Почта не настроена")
    email = body.email.lower()
    await _mail_quota(tenant, email)
    rid, pin, ttl = secrets.token_urlsafe(18), bot_guard.new_pin(), int(MAGIC_TTL_H * 3600)
    token = await _email_token(db, tenant, email, "magic", MAGIC_TTL_H, request=request, extra={"rid": rid})
    await get_redis().set(_mwait(rid), json.dumps({"t": tenant.id, "s": "wait", "pin": pin, **bot_guard.origin(request)}),
                          ex=ttl)
    await db.commit()
    await _mail_later(email, *email_tpl.magic_link(tenant, f"{settings.public_url}/auth/email/magic?token={token}"))
    # rid — ожидание на этом устройстве, pin — код сверки на случай, если письмо откроют на другом
    return {"ok": True, "rid": rid, "pin": pin, "expires_in": ttl}


async def _magic_opened(db: DB, request: Request, o: dict | None, res: dict) -> dict:
    """Ссылку открыли: сообщить ждущему устройству. Другое устройство и обычный аккаунт — открывшему предлагается
    «войти и там» по коду сверки (res["other"])."""
    from app.auth.staff_link import staff_for_customer

    if not o or not o.get("rid"):
        return res
    r = get_redis()
    raw = await r.get(_mwait(o["rid"]))
    st = json.loads(raw) if raw else None
    if not st or st.get("s") != "wait":
        return res
    if bot_guard.same_origin(o, request):
        st["s"] = "here"  # тот же браузер: сессия уже в его хранилище, ждущая вкладка просто подхватит её
    else:
        st["s"] = "elsewhere"
        cid = (res.get("customer") or {}).get("id") if res.get("status") == "ok" else None
        c = await db.get(Customer, cid) if cid else None
        if c and not await staff_for_customer(db, c, link=False):
            st["cid"] = c.id
            res = {**res, "other": {"k": o["rid"], "device": st.get("dev") or "", "when": bot_guard.when(st.get("ts")),
                                    "choices": bot_guard.pin_choices(int(st["pin"]))}}
    await r.set(_mwait(o["rid"]), json.dumps(st), xx=True, keepttl=True)
    return res


@router.get("/email/magic/poll", dependencies=[rate_limit("magic-poll", 90, 60)])
async def email_magic_poll(rid: str, request: Request, db: DB, tenant: CurrentTenant):
    """Запросившее устройство ждёт: wait — письмо не открыто; here — открыли в этом же браузере (сессия уже здесь);
    elsewhere — открыли на другом устройстве (там можно разрешить вход и сюда); ok — разрешили (сессия);
    cancelled — отказались или нажали не тот код; expired."""
    r = get_redis()
    raw = await r.get(_mwait(rid))
    st = json.loads(raw) if raw else None
    if not st or st.get("t") != tenant.id or not bot_guard.same_origin(st, request):
        return {"status": "expired"}
    s = st.get("s")
    if s in ("wait", "elsewhere"):
        return {"status": s}
    if not await r.delete(_mwait(rid)):  # два опроса — входит один
        return {"status": "wait"}
    if s == "here":
        return {"status": "here"}
    if s != "ok":
        return {"status": "cancelled", "reason": st.get("why") or "no"}
    c = await db.get(Customer, int(st.get("cid") or 0))
    if not c or c.tenant_id != tenant.id:
        return {"status": "expired"}
    await audit(db, tenant.id, None, "auth.magic_second_device", "customer", c.id, {"device": st.get("dev")}, request)
    return await _finish(db, request, tenant, c, alert=True)


class MagicApproveIn(BaseModel):
    k: str = Field(max_length=64)
    pin: int | None = None
    no: bool = False


@router.post("/email/magic/approve", dependencies=[rate_limit("magic-approve", 20, 600)])
async def email_magic_approve(body: MagicApproveIn, request: Request, db: DB, tenant: CurrentTenant,
                              customer: CurrentCustomer):
    """На устройстве, где открыли ссылку: «войти и на том устройстве» (верный код сверки) или «не нужно»."""
    r = get_redis()
    key = _mwait(body.k)
    if not await r.set(f"{key}:lock", 1, nx=True, ex=10):
        raise HTTPException(409, "Подождите…")
    try:
        raw = await r.get(key)
        st = json.loads(raw) if raw else None
        if not st or st.get("t") != tenant.id or st.get("s") != "elsewhere" or st.get("cid") != customer.id:
            raise HTTPException(410, "Запрос входа устарел — на том устройстве можно запросить ссылку заново")
        if body.no:
            st.update({"s": "no", "why": "no"})
            await r.set(key, json.dumps(st), xx=True, keepttl=True)
            return {"ok": True, "status": "declined"}
        if not bot_guard.pin_ok(st, body.pin):
            st.update({"s": "no", "why": "pin"})
            await r.set(key, json.dumps(st), xx=True, keepttl=True)
            await audit(db, tenant.id, None, "auth.magic_bad_pin", "customer", customer.id, {"device": st.get("dev")}, request)
            await db.commit()
            raise HTTPException(400, "Код не совпал — вход на том устройстве отменён. Если входили вы, запросите ссылку "
                                     "там заново и нажмите код, который показан на его экране.")
        st["s"] = "ok"
        await r.set(key, json.dumps(st), xx=True, keepttl=True)
        return {"ok": True, "status": "approved"}
    finally:
        await r.delete(f"{key}:lock")


async def customer_by_email(db, tenant, email: str) -> Customer | None:
    """Аккаунт, у которого эта почта основная или дополнительная (например, заведён менеджером или из рассылки)."""
    rows = (await db.execute(select(Customer).where(
        Customer.tenant_id == tenant.id,
        or_(func.lower(Customer.email) == email,
            Customer.contacts.contains([{"kind": "email", "value": email}])),
    ).order_by(Customer.id).limit(2))).scalars().all()
    return rows[0] if len(rows) == 1 else None  # несколько аккаунтов — не угадываем, человек выберет сам


async def login_customer_by_email(db, tenant, email: str) -> Customer | None:
    """Аккаунт, в который можно войти, доказав владение почтой (ссылка из письма), хотя входа по почте у него нет.

    Почту в карточке клиента может вписать менеджер. Поэтому входим, только если почте можно верить:
      • у аккаунта ещё нет ни одного способа входа (заведён в CRM или из рассылки) — входить в него больше некому;
      • или почту подтвердил сам провайдер входа этого аккаунта (VK отдаёт почту в профиле).
    Иначе — обычный выбор «создать / у меня уже есть аккаунт»."""
    c = await customer_by_email(db, tenant, email)
    if not c:
        return None
    from app.auth.staff_link import staff_for_customer

    ids = await identities_of(db, c)
    if any(str((i.data or {}).get("email") or "").lower() == email for i in ids):
        return c
    if not ids and not await staff_for_customer(db, c, link=False):  # аккаунт сотрудника так не открываем
        return c
    return None


@router.post("/email/magic/consume")
async def email_magic_consume(body: TokenIn, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    """Вход по ссылке — на ЭТОМ устройстве (где открыли). Ждущее запросившее устройство — см. _magic_opened."""
    t = await _consume(db, tenant, body.token, "magic")
    o = await _origin_of(body.token)
    email = t.email
    ident = await _email_ident(db, tenant, email)
    if ident:
        await claim_email(db, ident)
        res = await _finish(db, request, tenant, await db.get(Customer, ident.customer_id), alert=True)
    elif c := await login_customer_by_email(db, tenant, email):  # владение почтой доказано — привязываем к её аккаунту
        c = await attach(db, tenant, c, "email", email, {"email": email})
        res = await _finish(db, request, tenant, c, alert=True)
    else:
        res = await _result(db, request, tenant, "email", email, {"email": email}, current, False, alert=True)
    return await _magic_opened(db, request, o, res)


# Привязка почты к аккаунту из профиля: письмо со ссылкой, по клику почта становится способом входа

@me_router.post("/email", dependencies=[rate_limit("email", 10, 600)])
async def bind_email_start(body: EmailIn, request: Request, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    cfg = await integrations.get()
    if not cfg.email:
        raise HTTPException(503, "Почта не настроена — привязать адрес пока нельзя")
    email = body.email.lower()
    ident = await _email_ident(db, tenant, email)
    if ident and ident.customer_id == customer.id:
        raise HTTPException(409, "Эта почта уже привязана")
    await _mail_quota(tenant, email)
    token = await _email_token(db, tenant, email, "bind", 24, customer.id, request=request)
    await db.commit()
    await _mail_later(email, *email_tpl.bind_email(tenant, f"{settings.public_url}/auth/email/bind?token={token}"))
    return {"ok": True, "email": email}


@router.post("/email/bind")
async def bind_email_finish(body: TokenIn, request: Request, db: DB, tenant: CurrentTenant, current: OptCustomer):
    """Привязка почты — только в браузере, где вошли в аккаунт, начавший привязку. Иначе подсунутое письмо
    («подтвердите почту») привязало бы почту жертвы к чужому аккаунту (и объединило бы с её аккаунтом),
    а жертва оказалась бы в чужом аккаунте. Ссылка при этом не сгорает: можно войти и открыть её снова."""
    t = await _peek(db, tenant, body.token, "bind")
    c = await db.get(Customer, t.customer_id) if t.customer_id else None
    if not c:
        raise HTTPException(400, "Аккаунт не найден")
    if not current or current.id != c.id:
        o = await _origin_of(body.token) or {}
        where = f" (запрос был с устройства: {o['dev']}, {bot_guard.when(o.get('ts'))})" if o.get("dev") else ""
        raise HTTPException(409, {"code": "bind_elsewhere", "name": c.name or "",
                                  "message": f"Откройте ссылку там, где вы вошли в аккаунт «{c.name or 'на сайте'}»{where}, "
                                             "или войдите в этот аккаунт здесь и откройте ссылку ещё раз. "
                                             "Если вы не привязывали почту — просто закройте страницу."})
    t.used_at = utcnow()
    c = await attach(db, tenant, c, "email", t.email, {"email": t.email})
    return await _finish(db, request, tenant, c)


class RevokeIn(BaseModel):
    token: str = Field(max_length=100)


@router.post("/revoke-all", dependencies=[rate_limit("revoke-all", 10, 600)])
async def revoke_all_by_mail(body: RevokeIn, request: Request, db: DB, tenant: CurrentTenant):
    """Кнопка «Это не я — завершить все сеансы» из письма о входе: закрывает сеансы аккаунта и связанного сотрудника."""
    from app.auth.staff_link import staff_for_customer

    d = await bot_guard.revoke_take(body.token)
    c = await db.get(Customer, int(d.get("c") or 0)) if d and d.get("t") == tenant.id else None
    if not c or c.tenant_id != tenant.id:
        raise HTTPException(410, "Ссылка устарела или уже использована")
    staff = await staff_for_customer(db, c, link=False)
    n = await bot_guard.revoke_everything(db, c, staff)
    await audit(db, tenant.id, staff.id if staff else None, "auth.revoke_all_mail", "customer", c.id, {"sessions": n}, request)
    await db.commit()
    return {"ok": True, "sessions": n}


@router.post("/logout")
async def logout(request: Request, db: DB):
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        s = (await db.execute(select(Session).where(Session.token_hash == token_hash(auth[7:].strip())))).scalar_one_or_none()
        if s:
            await db.delete(s)
            await db.commit()
    return {"ok": True}


# ---------- Профиль ----------

class ProfileIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    phone: str | None = Field(default=None, max_length=32)
    company: str | None = Field(default=None, max_length=200)


async def _staff_role(db, customer: Customer) -> str | None:
    from app.auth.staff_link import staff_for_customer

    u = await staff_for_customer(db, customer)
    if u:
        await db.commit()  # фиксирует автопривязку по Telegram, если она только что произошла
    return u.role if u else None


@me_router.get("")
async def me(customer: CurrentCustomer, db: DB):
    return await _out(db, customer)


@me_router.patch("")
async def update_me(body: ProfileIn, customer: CurrentCustomer, db: DB):
    from app.customers.phone import normalize_phone

    if body.name is not None:
        customer.name = body.name.strip()
    if body.phone is not None:
        customer.phone = normalize_phone(body.phone)
    if body.company is not None:
        customer.company = body.company.strip() or None
    await db.commit()
    return await _out(db, customer)


def identity_label(i: AuthIdentity) -> str:
    d = i.data or {}
    if i.provider == "email":
        return i.provider_uid
    if d.get("username"):
        return "@" + d["username"]
    return d.get("name") or f"ID {i.provider_uid}"


@me_router.get("/identities")
async def my_identities(customer: CurrentCustomer, db: DB):
    ids = await identities_of(db, customer)
    return {
        "items": [{"id": i.id, "provider": i.provider, "provider_label": PROVIDER_FIELD.get(i.provider, i.provider),
                   "label": identity_label(i), "verified": bool(i.verified_at), "password": bool(i.secret_hash),
                   "created_at": i.created_at} for i in ids],
        "contacts": customer_out(customer)["contacts"],
    }


@me_router.delete("/identities/{iid}")
async def unlink_identity(iid: int, customer: CurrentCustomer, db: DB):
    ids = await identities_of(db, customer)
    ident = next((i for i in ids if i.id == iid), None)
    if not ident:
        raise HTTPException(404, "Способ входа не найден")
    if len(ids) < 2:
        raise HTTPException(409, "Это единственный способ входа — сначала привяжите другой")
    await db.delete(ident)
    await db.commit()
    return await my_identities(customer, db)


class NotifyIn(BaseModel):
    provider: str = Field(pattern="^(telegram|max)$")
    event: str = Field(pattern="^(orders|chat|price)$")
    on: bool


async def _my_notify(customer, db) -> dict:
    """Уведомления клиента по мессенджерам: Telegram и MAX (что подключено у магазина и у клиента)."""
    from app.core import integrations
    from app.notify.service import CLIENT_EVENTS

    cfg = await integrations.get()
    ids = {i.provider: i for i in await identities_of(db, customer) if i.provider in ("telegram", "max")}
    channels = []
    for prov, label, on in (("telegram", "Telegram", cfg.telegram), ("max", "MAX", bool(cfg.max_token))):
        if not on:
            continue
        i = ids.get(prov)
        d = (i.data or {}) if i else {}
        channels.append({"provider": prov, "label": label, "connected": bool(i),
                         "events": {k: (d.get("subscribed", False) if k == "price" else (d.get("notify") or {}).get(k, True))
                                    for k in CLIENT_EVENTS} if i else {}})
    return {"events": CLIENT_EVENTS, "channels": channels}


@me_router.get("/notify")
async def my_notify(customer: CurrentCustomer, db: DB):
    return await _my_notify(customer, db)


@me_router.put("/notify")
async def set_my_notify(body: NotifyIn, customer: CurrentCustomer, db: DB):
    i = next((x for x in await identities_of(db, customer) if x.provider == body.provider), None)
    if not i:
        raise HTTPException(404, "Сначала подключите этот мессенджер в «Способах входа»")
    d = dict(i.data or {})
    if body.event == "price":
        d["subscribed"] = body.on
    else:
        d["notify"] = {**(d.get("notify") or {}), body.event: body.on}
    i.data = d
    await db.commit()
    return await _my_notify(customer, db)


class PasswordIn(BaseModel):
    password: str = Field(min_length=8, max_length=128)
    current_password: str | None = Field(default=None, max_length=128)


@me_router.post("/password", dependencies=[rate_limit("email-login", 10, 300)])
async def set_password(body: PasswordIn, request: Request, customer: CurrentCustomer, db: DB):
    """Пароль для входа по почте: на подтверждённую почту аккаунта. Сменить — нужен текущий пароль.
    После смены пароля остальные устройства выходят из аккаунта (текущее остаётся)."""
    ident = next((i for i in await identities_of(db, customer) if i.provider == "email" and i.verified_at), None)
    if not ident:
        raise HTTPException(409, "Сначала привяжите и подтвердите почту")
    if ident.secret_hash and not (body.current_password and verify_password(ident.secret_hash, body.current_password)):
        raise HTTPException(403, "Неверный текущий пароль")
    changed = bool(ident.secret_hash)
    ident.secret_hash = hash_password(body.password)
    if changed:
        await revoke_all(db, customer.tenant_id, "customer", customer.id, keep_token=bearer(request))
    await db.commit()
    return {"ok": True}
