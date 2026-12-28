"""Вход через бота (Telegram, MAX) — защита от подсунутой ссылки.

Вход через бота устроен как вход по QR-коду: сайт начинает вход, человек подтверждает его в боте, а сессию получает
устройство, которое начало вход. Злоумышленник может начать вход у себя и подсунуть ссылку на бота жертве
(«подтвердите, чтобы получить скидку») — жертва нажмёт «Да», и он окажется в её аккаунте. Защита в несколько слоёв:

1. Сверка кода: сайт показывает двузначный код, бот — три кнопки с разными кодами. Подтверждает только верная,
   неверная сжигает вход. «Вслепую» по чужой просьбе подтвердить нельзя: код видит только тот, кто у экрана.
2. В сообщении бота — устройство и время начала входа, предупреждение и кнопка «Это не я» (вход сгорает, пишется
   в журнал).
3. Короткий срок жизни (3 минуты) и одноразовость.
4. Аккаунт сотрудника (и объединение аккаунтов): на незнакомое устройство сессия автоматически не выдаётся —
   бот присылает кнопку-ссылку с одноразовым токеном, и вход происходит там, где её нажали, то есть у владельца
   Telegram. Знакомое устройство (здесь уже входили в этот аккаунт) и Mini App того же человека — обычный вход.
5. Вход с нового устройства — сообщение в бот «Выполнен вход… Не вы? Завершить все сеансы».

Тот же принцип для ссылок из писем и VK («подтвердил один — вошёл другой» недопустимо):
— ссылка из письма даёт сессию устройству, где её ОТКРЫЛИ; запросившее устройство входит само, только если это
  тот же браузер (метка X-Device), иначе — по коду сверки, который человек нажимает на открывшем устройстве
  (для аккаунтов сотрудников — никогда), см. origin_* и app.auth.router (вход по ссылке);
— VK: state входа привязан к браузеру, начавшему вход (метка X-Device), — чужой обратный вызов не войдёт;
— вход с нового устройства любым способом — сообщение в бот или (если есть только почта) письмо, не чаще раза
  в 10 минут, со ссылкой «Завершить все сеансы» (notify_login).
"""
import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_redis
from app.core.security import token_hash
from app.models import AuthIdentity, Customer, Session, StaffUser

log = logging.getLogger("auth")
TTL = 180  # вход через бота живёт 3 минуты
HANDOFF_TTL = 300  # кнопка «Войти на этом устройстве» в боте — 5 минут, один раз
KNOWN_TTL = 180 * 86400
TZ = ZoneInfo("Europe/Moscow")
_DEVICE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_tasks: set = set()


# ---------------- Сверка кода ----------------

def new_pin() -> int:
    return 10 + secrets.randbelow(90)


def pin_choices(pin: int) -> list[int]:
    """Три разных двузначных кода (среди них верный) в случайном порядке."""
    out = {pin}
    while len(out) < 3:
        out.add(10 + secrets.randbelow(90))
    res = list(out)
    secrets.SystemRandom().shuffle(res)
    return res


def pin_ok(st: dict, got) -> bool:
    try:
        return int(got) == int(st.get("pin"))
    except (TypeError, ValueError):
        return False


def when(ts: float | None) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m в %H:%M") + " (МСК)"


def prompt_lines(device: str, ts: float | None) -> list[str]:
    """Где и когда начат вход + предупреждение — одинаково для клиентов и сотрудников, Telegram и MAX."""
    from app.notify.telegram import esc

    out = []
    if device:
        out.append(f"Устройство: <b>{esc(device)}</b>")
    if ts:
        out.append(f"Время: {when(ts)}")
    out += ["", "Нажмите код, который показан на сайте.",
            "⚠️ Если вы не нажимали «Войти» на сайте только что — нажмите <b>«Это не я»</b>. "
            "Никому не пересылайте ссылку и не называйте код."]
    return out


def pin_keyboard(prefix: str, code: str, pin: int, notme: str) -> dict:
    """prefix — начало callback_data верной/неверной кнопки («c:in» → «c:in:<код>:<цифры>»)."""
    return {"inline_keyboard": [
        [{"text": str(n), "callback_data": f"{prefix}:{code}:{n}"} for n in pin_choices(pin)],
        [{"text": "🚫 Это не я", "callback_data": f"{notme}:{code}"}]]}


# ---------------- Знакомые устройства ----------------

def device_of(ua: str) -> str:
    """«Chrome, Windows» — по User-Agent: где начат вход (показывается в боте, в письме и на странице входа)."""
    ua = ua or ""
    browser = next((n for k, n in (("YaBrowser", "Яндекс Браузер"), ("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"),
                                   ("Chrome/", "Chrome"), ("Safari/", "Safari")) if k in ua), "")
    osn = next((n for k, n in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                               ("Mac OS X", "macOS"), ("Linux", "Linux")) if k in ua), "")
    return ", ".join(x for x in (browser, osn) if x)


def device_ok(device: str | None) -> str | None:
    return device if device and _DEVICE.fullmatch(device) else None


def _dkey(kind: str, sid: int) -> str:
    return f"auth:dev:{kind}:{sid}"


def _dh(device: str) -> str:
    return hashlib.sha256(f"dev:{settings.secrets_key}:{device}".encode()).hexdigest()[:32]


def dev_hash(device: str | None) -> str | None:
    device = device_ok(device)
    return _dh(device) if device else None


def origin(request) -> dict:
    """Откуда начато действие (запрос письма, вход VK): хэш метки браузера, устройство, время."""
    return {"dh": dev_hash(request.headers.get("x-device")),
            "dev": device_of(request.headers.get("user-agent") or ""), "ts": time.time()}


def same_origin(o: dict | None, request) -> bool:
    """Тот же браузер, что начал действие: совпала метка X-Device (без метки — не тот же)."""
    dh = dev_hash(request.headers.get("x-device"))
    return bool(o and o.get("dh") and dh and secrets.compare_digest(o["dh"], dh))


async def is_known(kind: str, sid: int | None, device: str | None) -> bool:
    """kind: c — аккаунт сайта, s — сотрудник. Знакомое = в этом браузере уже входили в этот аккаунт."""
    device = device_ok(device)
    if not sid or not device:
        return False
    return bool(await get_redis().sismember(_dkey(kind, sid), _dh(device)))


async def remember(kind: str, sid: int | None, device: str | None) -> bool:
    """Запомнить устройство. True — устройство новое для аккаунта."""
    device = device_ok(device)
    if not sid or not device:
        return True
    r = get_redis()
    added = await r.sadd(_dkey(kind, sid), _dh(device))
    await r.expire(_dkey(kind, sid), KNOWN_TTL)
    return bool(added)


async def forget(kind: str, sid: int | None) -> None:
    if sid:
        await get_redis().delete(_dkey(kind, sid))


# ---------------- Кому нужна защита посильнее ----------------

async def staff_of(db: AsyncSession, tenant_id: int, provider: str, uid: str) -> StaffUser | None:
    """Сотрудник, к которому ведёт этот способ входа: через связанный аккаунт сайта или Telegram ID сотрудника
    (аккаунт сайта с таким Telegram автоматически связывается с сотрудником — app.auth.staff_link)."""
    ident = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.tenant_id == tenant_id, AuthIdentity.provider == provider,
        AuthIdentity.provider_uid == uid))).scalar_one_or_none()
    if ident:
        s = (await db.execute(select(StaffUser).where(
            StaffUser.customer_id == ident.customer_id, StaffUser.is_active))).scalars().first()
        if s:
            return s
    if provider == "telegram" and uid.isdigit():
        return (await db.execute(select(StaffUser).where(
            StaffUser.tenant_id == tenant_id, StaffUser.telegram_id == int(uid), StaffUser.is_active))).scalars().first()
    return None


async def needs_handoff(db: AsyncSession, st: dict, uid: str) -> bool:
    """Вход по сайту нельзя отдать устройству, начавшему вход, без доп. проверки:
    — аккаунт сотрудника, а устройство для него незнакомое;
    — привязка, которая объединит аккаунты или свяжет с сотрудником (знакомость устройства тут не доказательство:
      начавший привязку — владелец своего аккаунта, а не того, что присоединяется).
    Mini App того же человека — то же устройство."""
    if st.get("tgu") and str(st["tgu"]) == uid:
        return False
    p, t = st["p"], st["t"]
    staff = await staff_of(db, t, p, uid)
    if st.get("link"):
        ident = (await db.execute(select(AuthIdentity.customer_id).where(
            AuthIdentity.tenant_id == t, AuthIdentity.provider == p, AuthIdentity.provider_uid == uid))).scalar_one_or_none()
        if ident is not None:  # уже чей-то способ входа: свой — ничего не меняется, чужой — объединение
            return ident != st["link"]
        return bool(staff) and staff.customer_id != st["link"]  # свяжет аккаунт с сотрудником
    if not staff:
        return False
    cid = (await db.execute(select(AuthIdentity.customer_id).where(
        AuthIdentity.tenant_id == t, AuthIdentity.provider == p, AuthIdentity.provider_uid == uid))).scalar_one_or_none()
    return not (await is_known("c", cid, st.get("dev_id")) or await is_known("s", staff.id, st.get("dev_id")))


# ---------------- Вход по кнопке в боте ----------------

async def handoff_create(data: dict) -> str:
    tok = secrets.token_urlsafe(24)
    await get_redis().set(f"auth:handoff:{token_hash(tok)}", json.dumps(data), ex=HANDOFF_TTL)
    return tok


async def handoff_take(tok: str) -> dict | None:
    if not tok or len(tok) > 64:
        return None
    raw = await get_redis().getdel(f"auth:handoff:{token_hash(tok)}")
    return json.loads(raw) if raw else None


def site(path: str) -> str:
    return settings.public_url.rstrip("/") + path


# ---------------- После входа ----------------

def _later(coro) -> None:
    """Сообщение в бот — фоном: вход не ждёт Telegram (и не падает, если он недоступен)."""
    async def run():
        try:
            await coro
        except Exception as e:  # noqa: BLE001
            log.info("уведомление о входе не отправлено: %s", type(e).__name__)
    t = asyncio.get_running_loop().create_task(run())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def alert_text(device: str, what: str = "на сайт") -> str:
    from app.notify.telegram import esc

    return (f"🔔 Выполнен вход {what}: <b>{esc(device or 'неизвестное устройство')}</b>, "
            f"{when(datetime.now(TZ).timestamp())}.\n\nНе вы? Завершите все сеансы — на всех устройствах "
            "понадобится войти заново.")


def login_alert(bot: str, chat_id: str, device: str, callback: str, what: str = "на сайт") -> None:
    """bot: client | staff | max. callback — данные кнопки «Завершить все сеансы» (c:outall | s:outall)."""
    from app.notify import telegram as tg

    if not chat_id:
        return
    _later(tg.call("sendMessage", bot=bot, chat_id=chat_id, text=alert_text(device, what), parse_mode="HTML",
                   reply_markup={"inline_keyboard": [[{"text": "Завершить все сеансы", "callback_data": callback}]]},
                   _timeout=8))


async def after_login(kind: str, sid: int, device: str | None, bot: str, chat_id: str, device_label: str,
                      callback: str, what: str = "на сайт") -> None:
    """Запомнить устройство; если оно новое для аккаунта — сообщение в бот с кнопкой «Завершить все сеансы»."""
    if await remember(kind, sid, device):
        login_alert(bot, chat_id, device_label, callback, what)


async def revoke_everything(db: AsyncSession, customer: Customer | None, staff: StaffUser | None) -> int:
    """«Завершить все сеансы» из бота: аккаунт сайта и связанный сотрудник. → сколько сеансов закрыто."""
    from sqlalchemy import func

    from app.auth.service import revoke_all

    n = 0
    for subj, obj in (("customer", customer), ("staff", staff)):
        if not obj:
            continue
        n += (await db.execute(select(func.count()).select_from(Session).where(
            Session.tenant_id == obj.tenant_id, Session.subject_type == subj, Session.subject_id == obj.id))).scalar() or 0
        await revoke_all(db, obj.tenant_id, subj, obj.id)
        await forget("c" if subj == "customer" else "s", obj.id)
    return n


# ---------------- Вход с нового устройства: бот или письмо ----------------

ALERT_MAIL_GAP = 600  # письмо «Выполнен вход» — не чаще раза в 10 минут на аккаунт
REVOKE_TTL = 7 * 86400  # ссылка «Завершить все сеансы» из письма
FRESH_ACCOUNT = 900  # аккаунт моложе 15 минут (только что зарегистрирован) — без уведомления


async def revoke_link(tenant_id: int, customer_id: int) -> str:
    tok = secrets.token_urlsafe(24)
    await get_redis().set(f"auth:revoke:{token_hash(tok)}", json.dumps({"t": tenant_id, "c": customer_id}), ex=REVOKE_TTL)
    return site(f"/auth/done?revoke={tok}")


async def revoke_take(tok: str) -> dict | None:
    if not tok or len(tok) > 64:
        return None
    raw = await get_redis().getdel(f"auth:revoke:{token_hash(tok)}")
    return json.loads(raw) if raw else None


async def notify_login(db: AsyncSession, tenant, customer: Customer, request, what: str = "на сайт") -> str | None:
    """Вход в аккаунт сайта с нового устройства (remember уже вернул True): сообщение во все подключённые
    Telegram/MAX аккаунта с кнопкой «Завершить все сеансы»; если мессенджеров нет — письмо на подтверждённую почту
    (не чаще раза в 10 минут). → "bot" | "mail" | None."""
    from app.auth.service import identities_of

    created = (await db.execute(select(Customer.created_at).where(Customer.id == customer.id))).scalar()
    if created and (datetime.now(created.tzinfo) - created).total_seconds() < FRESH_ACCOUNT:
        return None  # только что зарегистрировался — сообщать некому и не о чем
    device = device_of(request.headers.get("user-agent") or "")
    ids = await identities_of(db, customer)
    sent = None
    for i in ids:
        if i.provider in ("telegram", "max") and i.provider_uid:
            login_alert("max" if i.provider == "max" else "client", i.provider_uid, device, "c:outall", what)
            sent = "bot"
    if sent:
        return sent
    mail = next((i.provider_uid for i in ids if i.provider == "email" and i.verified_at), None)
    if not mail or not await get_redis().set(f"auth:alert:mail:{customer.id}", 1, nx=True, ex=ALERT_MAIL_GAP):
        return None
    from app.core.queue import enqueue
    from app.notify import email_tpl

    url = await revoke_link(tenant.id, customer.id)
    subject, text, html = email_tpl.new_login(tenant, device or "неизвестное устройство",
                                              when(datetime.now(TZ).timestamp()), url)
    try:
        await enqueue("send_email", mail, subject, text, html)
    except Exception:  # noqa: BLE001
        log.info("письмо о входе не поставлено в очередь")
        return None
    return "mail"
