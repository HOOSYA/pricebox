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
"""
import asyncio
import hashlib
import json
import logging
import re
import secrets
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

def device_ok(device: str | None) -> str | None:
    return device if device and _DEVICE.fullmatch(device) else None


def _dkey(kind: str, sid: int) -> str:
    return f"auth:dev:{kind}:{sid}"


def _dh(device: str) -> str:
    return hashlib.sha256(f"dev:{settings.secrets_key}:{device}".encode()).hexdigest()[:32]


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
