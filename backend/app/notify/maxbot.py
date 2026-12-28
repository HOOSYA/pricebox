"""Бот MAX (платформа для партнёров business.max.ru).

Что умеет: вход и привязка MAX на сайте (ссылка https://max.ru/<бот>?start=in_<код> → кнопка «Да, это я»);
всё остальное — как клиентский бот Telegram (та же логика через app.notify.maxbridge): меню, поиск по прайсу,
новинки, мои заказы, переписка с менеджером, подписка на поступления, телефон, оценка заказа. События приходят вебхуком POST /api/max/webhook; подлинность — по заголовку
X-Max-Bot-Api-Secret. Подписка создаётся кнопкой «Подключить» в админке (Настройки → Вход).
API: settings.max_api_url (platform-api.max.ru), заголовок Authorization: <токен> (dev.max.ru/docs-api).
"""
import hashlib
import hmac
import logging

import httpx
from fastapi import APIRouter, HTTPException, Request

from app.core import integrations
from app.core.config import settings

log = logging.getLogger("maxbot")
router = APIRouter(prefix="/api/max", tags=["max"])
UPDATE_TYPES = ["bot_started", "message_created", "message_callback"]


class MaxError(RuntimeError):
    pass


async def call(method: str, path: str, token: str | None = None, **kw) -> dict:
    token = token or (await integrations.get()).max_token
    if not token:
        raise MaxError("Токен бота MAX не задан")
    try:
        async with httpx.AsyncClient(base_url=settings.max_api_url, timeout=15) as http:
            r = await http.request(method, path, headers={"Authorization": token}, **kw)
    except httpx.ConnectError as e:
        why = "сертификат сервера MAX не прошёл проверку" if "CERTIFICATE" in str(e) else "нет соединения с сервером MAX"
        raise MaxError(f"{why} ({settings.max_api_url})") from e
    except httpx.HTTPError as e:
        raise MaxError(f"сервер MAX не ответил: {e.__class__.__name__}") from e
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        raise MaxError(data.get("message") or data.get("code") or f"HTTP {r.status_code}")
    return data


def tg_error():
    from app.notify.telegram import TelegramError

    return TelegramError


def webhook_secret(token: str) -> str:
    """Секрет подписки выводится из токена — хранить отдельно не нужно (символы a-z0-9, длина 40)."""
    return hashlib.sha256(f"max-webhook:{settings.secrets_key}:{token}".encode()).hexdigest()[:40]


def webhook_url() -> str:
    return f"{settings.public_url.rstrip('/')}/api/max/webhook"


async def bot_info(token: str) -> dict:
    """GET /me: проверка токена и имя бота (username — для ссылок max.ru/<username>)."""
    me = await call("GET", "/me", token)
    return {"user_id": me.get("user_id"), "name": me.get("first_name") or me.get("name") or "",
            "username": me.get("username") or ""}


async def subscribe(token: str) -> None:
    """Подписка на события вебхуком (одна на бота; старые адреса этого бота снимаем)."""
    url = webhook_url()
    if not url.startswith("https://"):
        raise MaxError("Вебхук MAX работает только по HTTPS — задайте PUBLIC_URL с https://")
    try:
        subs = (await call("GET", "/subscriptions", token)).get("subscriptions") or []
        for s in subs:
            if s.get("url") and s["url"] != url:
                await call("DELETE", "/subscriptions", token, params={"url": s["url"]})
    except MaxError:
        pass
    res = await call("POST", "/subscriptions", token, json={"url": url, "update_types": UPDATE_TYPES,
                                                            "secret": webhook_secret(token)})
    if res.get("success") is False:
        raise MaxError(res.get("message") or "MAX отклонил подписку")
    await set_commands(token)


async def set_commands(token: str) -> None:
    """Подсказки команд при вводе «/» — те же, что у клиентского бота Telegram."""
    from app.core.db import SessionLocal
    from app.notify.bot import client_commands, default_tenant

    try:
        async with SessionLocal() as db:
            t = await default_tenant(db)
        await call("PATCH", "/me/commands", token, json={"commands": [
            {"name": c["command"], "description": c["description"]} for c in client_commands(t)]})
    except MaxError as e:
        log.info("MAX: команды не установлены: %s", e)


async def unsubscribe(token: str) -> None:
    try:
        await call("DELETE", "/subscriptions", token, params={"url": webhook_url()})
    except MaxError:
        pass


async def send(user_id: int, text: str, buttons: list | None = None) -> None:
    body: dict = {"text": text, "format": "html"}
    if buttons:
        body["attachments"] = [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]
    await call("POST", "/messages", params={"user_id": user_id}, json=body)


async def answer(callback_id: str, text: str, buttons: list | None = None) -> None:
    msg: dict = {"text": text, "format": "html"}
    msg["attachments"] = [{"type": "inline_keyboard", "payload": {"buttons": buttons}}] if buttons else []
    await call("POST", "/answers", params={"callback_id": callback_id}, json={"message": msg})


def _site(path: str = "/") -> str:
    return settings.public_url.rstrip("/") + path


def _profile(u: dict) -> dict:
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x) or u.get("name") or ""
    return {"name": name, "username": u.get("username")}


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _login_prompt(user_id: int, code: str) -> None:
    from app.auth.router import bot_describe

    d = await bot_describe(code, "max")
    if not d:
        return await send(user_id, "Ссылка устарела — обновите страницу входа на сайте.")
    if d["link"]:
        text = (f"🔗 Привязать этот MAX к аккаунту <b>{_esc(d['name'] or 'на сайте')}</b>?\n\n"
                "После привязки вход через MAX откроет этот аккаунт, заказы и корзина будут общими.")
    else:
        text = "🔐 Войти на сайт через этот аккаунт MAX?"
    if d.get("device"):  # где начат вход: чужое устройство — повод нажать «Нет» (защита от подсунутой ссылки)
        text += f"\n\nВход начат на устройстве: <b>{_esc(d['device'])}</b>"
    text += "\n\n<i>Подтверждайте, только если это вы сейчас на сайте. Никому не пересылайте эту ссылку.</i>"
    await send(user_id, text, [[{"type": "callback", "text": "✅ Да, это я", "payload": f"in:{code}"},
                                {"type": "callback", "text": "Нет", "payload": f"inno:{code}"}]])


async def handle(update: dict, token: str = "") -> None:
    """Вход на сайт через MAX — здесь; всё остальное (меню, заказы, поиск, новинки, переписка с менеджером,
    подписка, телефон, оценка заказа) — общей логикой клиентского бота Telegram через app.notify.maxbridge."""
    from app.auth.router import bot_confirm
    from app.core.deps import get_redis
    from app.notify import bot, maxbridge
    from app.notify import telegram as tg

    kind = update.get("update_type")
    if kind == "bot_started":
        user = update.get("user") or {}
        payload = (update.get("payload") or "").strip()
        if user.get("user_id") and payload.startswith("in_"):
            return await _login_prompt(user["user_id"], payload[3:])
    if kind == "message_callback":
        cb = update.get("callback") or {}
        user = cb.get("user") or {}
        payload = cb.get("payload") or ""
        if payload.startswith(("in:", "inno:")) and user.get("user_id"):
            ok = payload.startswith("in:")
            err = await bot_confirm(payload.split(":", 1)[1], "max", str(user["user_id"]), _profile(user), ok)
            text = err or ("✅ Готово — вернитесь на сайт, вход выполнится сам." if ok else "Отменено.")
            buttons = [[{"type": "link", "text": "Вернуться на сайт", "url": _site("/profile")}]] if ok and not err else None
            return await answer(cb.get("callback_id"), text, buttons)
    upd = maxbridge.to_tg_update(update, token)
    if not upd:
        return
    # MAX повторяет доставку, если ответ задержался: одно событие обрабатываем один раз
    uid = (update.get("callback") or {}).get("callback_id") or ((update.get("message") or {}).get("body") or {}).get("mid") \
        or f"start:{(update.get('user') or {}).get('user_id')}:{update.get('timestamp')}"
    if not await get_redis().set(f"mx:upd:{uid}", 1, nx=True, ex=86400):
        return
    tok = tg.current_bot.set("max")
    try:
        await bot.handle(upd)
    finally:
        tg.current_bot.reset(tok)


@router.post("/webhook", include_in_schema=False)
async def webhook(request: Request):
    cfg = await integrations.get()
    if not cfg.max_token:
        raise HTTPException(404)
    got = request.headers.get("x-max-bot-api-secret") or ""
    if not hmac.compare_digest(got, webhook_secret(cfg.max_token)):
        raise HTTPException(403)
    try:
        await handle(await request.json(), cfg.max_token)
    except (MaxError, tg_error()) as e:
        log.warning("MAX: %s", e)
    except Exception:  # noqa: BLE001 — MAX повторяет доставку при не-200; ошибку логируем, но событие подтверждаем
        log.exception("MAX update failed")
    return {"ok": True}
