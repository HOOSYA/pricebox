"""Мост MAX ⇄ логика Telegram-бота.

Клиентский бот написан на Bot API Telegram (app.notify.bot). Чтобы бот MAX умел то же самое и не расходился
с ним, логика не дублируется: события MAX переводятся в «телеграмный» вид (to_tg_update), а исходящие вызовы
tg.call(..., bot="max") — в запросы MAX API (call). Поддержано то, что использует клиентская часть бота:
сообщения, редактирование, клавиатуры, ответы на нажатия, команды, фото.
"""
import hashlib
import hmac
import logging
import re

import httpx

from app.notify import maxbot

log = logging.getLogger("maxbridge")


# ---------------- Клавиатуры ----------------

def _button(b: dict) -> dict | None:
    text = str(b.get("text") or "")[:128]
    if b.get("callback_data"):
        return {"type": "callback", "text": text, "payload": b["callback_data"][:1024]}
    if b.get("url"):
        return {"type": "link", "text": text, "url": b["url"]}
    if b.get("web_app"):  # Mini App Telegram → ссылка на ту же страницу сайта
        return {"type": "link", "text": text, "url": (b["web_app"] or {}).get("url") or maxbot._site("/")}
    if b.get("request_contact"):
        return {"type": "request_contact", "text": text}
    return None


def keyboard(markup: dict | None) -> list | None:
    """reply_markup Telegram → вложения MAX. None — не менять, [] — убрать клавиатуру."""
    if markup is None:
        return None
    rows = markup.get("inline_keyboard") or markup.get("keyboard")
    if not rows:
        return []
    out = []
    for row in rows:
        btns = [x for x in (_button(b) for b in row) if x]
        if not btns:
            continue
        # В MAX в ряду со ссылкой или запросом контакта — не больше 3 кнопок, иначе до 7
        lim = 3 if any(x["type"] in ("link", "request_contact") for x in btns) else 7
        out += [btns[i:i + lim] for i in range(0, len(btns), lim)]
    return [{"type": "inline_keyboard", "payload": {"buttons": out}}] if out else []


def tg_markup(attachments: list | None) -> dict | None:
    """Клавиатура из сообщения MAX → reply_markup Telegram (нужно, чтобы бот мог переписать подпись кнопки)."""
    for a in attachments or []:
        if a.get("type") == "inline_keyboard":
            rows = []
            for row in (a.get("payload") or {}).get("buttons") or []:
                r = []
                for b in row:
                    if b.get("type") == "callback":
                        r.append({"text": b.get("text"), "callback_data": b.get("payload")})
                    elif b.get("type") == "link":
                        r.append({"text": b.get("text"), "url": b.get("url")})
                if r:
                    rows.append(r)
            return {"inline_keyboard": rows}
    return None


# ---------------- Исходящие вызовы ----------------

def _err(e: Exception):
    from app.notify.telegram import TelegramError

    msg = str(e)
    blocked = any(w in msg.lower() for w in ("forbidden", "blocked", "not found", "403", "chat.denied"))
    return TelegramError(f"MAX: {msg}", retry=not blocked and ("ответил" in msg or "соединения" in msg), blocked=blocked)


def _body(params: dict) -> dict:
    body: dict = {"text": str(params.get("text") or "")[:4000]}
    if params.get("parse_mode"):
        body["format"] = "html"
    att = keyboard(params.get("reply_markup"))
    if att is not None:
        body["attachments"] = att
    if params.get("reply_to_message_id"):
        body["link"] = {"type": "reply", "mid": str(params["reply_to_message_id"])}
    if params.get("disable_notification"):
        body["notify"] = False
    return body


async def call(method: str, **p) -> dict:
    """Подмножество Bot API поверх MAX. Неизвестные методы — без действия (возвращают {})."""
    try:
        if method == "sendMessage":
            if (p.get("reply_markup") or {}).get("remove_keyboard") and p.get("text") == "…":
                return {}  # служебное «убрать старую клавиатуру» — в MAX такой клавиатуры нет
            res = await maxbot.call("POST", "/messages", params={"user_id": int(p["chat_id"])}, json=_body(p))
            return {"message_id": ((res.get("message") or {}).get("body") or {}).get("mid")}
        if method in ("editMessageText", "editMessageReplyMarkup"):
            body = _body(p) if method == "editMessageText" else {"attachments": keyboard(p.get("reply_markup")) or []}
            if method == "editMessageText" and "attachments" not in body:
                body["attachments"] = []  # как в Telegram: правка текста без клавиатуры её убирает
            await maxbot.call("PUT", "/messages", params={"message_id": str(p["message_id"])}, json=body)
            return {}
        if method == "deleteMessage":
            await maxbot.call("DELETE", "/messages", params={"message_id": str(p["message_id"])})
            return {}
        if method == "answerCallbackQuery":
            if p.get("text"):
                await maxbot.call("POST", "/answers", params={"callback_id": p["callback_query_id"]},
                                  json={"notification": p["text"]})
            return {}
        if method == "setMyCommands":
            if p.get("scope"):  # у MAX нет команд «для одного чата»
                return {}
            await maxbot.call("PATCH", "/me/commands", json={"commands": [
                {"name": c["command"], "description": c.get("description") or c["command"]} for c in p.get("commands") or []]})
            return {}
    except maxbot.MaxError as e:
        raise _err(e) from None
    log.debug("MAX: метод %s не поддержан — пропущен", method)
    return {}


async def download(url: str) -> bytes:
    """Фото из MAX приходят ссылкой (поле file_id в переведённом сообщении)."""
    from app.notify.telegram import TelegramError

    if not url.startswith("https://"):
        raise TelegramError("MAX: неожиданная ссылка на файл")
    from app.notify.telegram import MAX_FILE, get_limited

    try:  # потоком и с лимитом: большой файл не займёт память воркера целиком
        return await get_limited(url, limit=MAX_FILE, follow_redirects=True)
    except httpx.HTTPError as e:
        raise TelegramError(f"MAX: не удалось скачать файл ({type(e).__name__})", retry=True) from None
    except ValueError:
        raise TelegramError("MAX: файл больше 20 МБ") from None


async def upload(method: str, data: bytes, filename: str, **p) -> dict:
    """Файлы клиенту в MAX: фото загружается через /uploads, прочее — пометкой со ссылкой на чат на сайте."""
    from app.notify.telegram import TelegramError

    caption = p.get("caption") or ""
    try:
        if method == "sendPhoto":
            up = await maxbot.call("POST", "/uploads", params={"type": "image"})
            async with httpx.AsyncClient(timeout=120) as http:
                r = await http.post(up["url"], files={"data": (filename or "photo.jpg", data)})
                r.raise_for_status()
                info = r.json()
            body = {"text": caption[:4000], "attachments": [{"type": "image", "payload": info}]}
            att = keyboard(p.get("reply_markup"))
            if att:
                body["attachments"] += att
            res = await maxbot.call("POST", "/messages", params={"user_id": int(p["chat_id"])}, json=body)
            return {"message_id": ((res.get("message") or {}).get("body") or {}).get("mid")}
    except (maxbot.MaxError, httpx.HTTPError, ValueError, KeyError) as e:
        log.info("MAX: фото не отправлено (%s) — отправим пометку", type(e).__name__)
    except TelegramError:
        raise
    return await call("sendMessage", chat_id=p["chat_id"], reply_markup=p.get("reply_markup"),
                      text=("[вложение — откройте чат на сайте]" + (f"\n{caption}" if caption else "")))


# ---------------- Входящие события ----------------

def _user(u: dict) -> dict:
    name = (u.get("name") or "").split(" ", 1)
    return {"id": u.get("user_id"), "first_name": u.get("first_name") or name[0],
            "last_name": u.get("last_name") or (name[1] if len(name) > 1 else ""), "username": u.get("username"),
            "is_bot": bool(u.get("is_bot"))}


def _phone_from_vcf(vcf: str) -> str:
    m = re.search(r"^TEL[^:]*:(.+)$", vcf or "", re.M)
    return m.group(1).strip() if m else ""


def contact_ok(payload: dict, token: str) -> bool:
    """Подлинность контакта: hash = HMAC-SHA256(токен бота, vcf_info) (так MAX подтверждает, что номер — того,
    кто нажал кнопку). Без hash номер не принимаем."""
    got, vcf = payload.get("hash") or "", payload.get("vcf_info") or ""
    if not got or not vcf:
        return False
    calc = hmac.new(token.encode(), vcf.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(calc, got)


def _message(msg: dict, token: str) -> dict:
    body = msg.get("body") or {}
    sender = msg.get("sender") or {}
    uid = sender.get("user_id")
    m: dict = {"message_id": body.get("mid"), "chat": {"id": uid, "type": "private"}, "from": _user(sender),
               "text": body.get("text") or ""}
    photos = [a for a in body.get("attachments") or [] if a.get("type") == "image" and (a.get("payload") or {}).get("url")]
    if photos:
        m["photo"] = [{"file_id": a["payload"]["url"], "file_size": 0} for a in photos[-1:]]
        m["caption"], m["text"] = m["text"], ""
    other = [a for a in body.get("attachments") or [] if a.get("type") not in ("image", "inline_keyboard", "contact")]
    if other and not photos:
        m["document"] = {"file_id": "", "file_size": 1 << 30}  # видео/файлы: пометка «вложение» в чате
        m["caption"], m["text"] = m["text"], ""
    for a in body.get("attachments") or []:
        if a.get("type") == "contact":
            pl = a.get("payload") or {}
            owner = (pl.get("max_info") or {}).get("user_id")
            m["contact"] = {"phone_number": _phone_from_vcf(pl.get("vcf_info")) if contact_ok(pl, token) else "",
                            "user_id": owner if owner is not None else (uid if contact_ok(pl, token) else None)}
    link = msg.get("link") or {}
    if link.get("type") == "reply" and (link.get("message") or {}).get("mid"):
        m["reply_to_message"] = {"message_id": link["message"]["mid"]}
    return m


def to_tg_update(update: dict, token: str) -> dict | None:
    """Событие MAX → update в формате Telegram (только личные диалоги с ботом)."""
    kind = update.get("update_type")
    if kind == "bot_started":
        u = update.get("user") or {}
        if not u.get("user_id") or u.get("is_bot"):
            return None
        payload = (update.get("payload") or "").strip()
        return {"message": {"message_id": None, "chat": {"id": u["user_id"], "type": "private"}, "from": _user(u),
                            "text": "/start" + (f" {payload}" if payload else "")}}
    if kind == "message_created":
        msg = update.get("message") or {}
        rcp = msg.get("recipient") or {}
        sender = msg.get("sender") or {}
        if not sender.get("user_id") or sender.get("is_bot") or rcp.get("chat_type") not in (None, "dialog"):
            return None
        return {"message": _message(msg, token)}
    if kind == "message_callback":
        cb = update.get("callback") or {}
        u = cb.get("user") or {}
        if not u.get("user_id"):
            return None
        msg = update.get("message") or {}
        body = msg.get("body") or {}
        return {"callback_query": {"id": cb.get("callback_id"), "from": _user(u), "data": cb.get("payload") or "",
                                   "message": {"message_id": body.get("mid"), "chat": {"id": u["user_id"]},
                                               "reply_markup": tg_markup(body.get("attachments"))}}}
    return None
