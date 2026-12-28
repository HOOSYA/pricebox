"""Telegram-бот: клиенты и менеджеры.

Клиент:  /start — прайс (Mini App), дата поступления, подписка и меню-клавиатура;
         любое слово — поиск по прайсу с ценами («роза 60»); ✨ Новинки — новое в поступлении;
         📋 Мои заказы — состав, статус, отмена нового заказа; 💬 Менеджер — переписка с менеджером через бота
         (менеджер отвечает реплаем, диалог сохраняется в CRM); 📱 телефон одной кнопкой; /subscribe — рассылка;
         инлайн-поиск «@бот роза 60» в любом чате.
Менеджер (получатель уведомлений): /new — новые заказы, /work — в работе, /today — сводка за день;
         кнопки в карточке заказа ведут заказ по статусам прямо из Telegram.

Ботов два (app.core.integrations). Если подключён отдельный бот сотрудников, всё «менеджерское»
(уведомления, сообщения клиентов, ответы реплаем, вход в админку) живёт в нём — handle_staff;
клиентский бот остаётся для клиентов. Без него всё работает через один бот, как раньше.
"""
import json
import logging
import secrets
from urllib.parse import quote as urlquote
from datetime import datetime, time
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import modules
from app.auth.service import login_with_identity
from app.catalog import showcase
from app.catalog.public import media_url
from app.catalog.text import norm
from app.core.audit import audit
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.deps import get_redis
from app.customers.phone import normalize_phone
from app.core.queue import try_enqueue
from app.core.security import utcnow
from app.customers import orgs
from app.models import (
    AuthIdentity, Customer, CustomerOrg, CustomerPoint, Order, OrderMessage, PriceItem, PriceVersion, Product, StaffUser,
    Tenant,
)
from app.models.orders import ORDER_STATUSES
from app.notify import service as ns
from app.notify import telegram as tg
from app.notify.telegram import esc
from app.notify import texts as bot_texts
from app.notify.texts import T
from app.notify.texts import render as RT
from app.orders import events
from app.orders import service as orders
from app.orders import team

log = logging.getLogger("bot")
TZ = ZoneInfo("Europe/Moscow")
MONTHS = ns.MONTHS

CLIENT_COMMANDS = ("start", "novinki", "orders", "manager", "subscribe")


def client_commands(tenant) -> list[dict]:
    return [{"command": c, "description": RT(tenant, f"cmd.{c}")} for c in CLIENT_COMMANDS]


COMMANDS_CLIENT = client_commands(None)
B_PRICE, B_NEW, B_ORDERS, B_MGR, B_PHONE, B_SUB = (
    "🌷 Прайс", "✨ Новинки", "📋 Мои заказы", "💬 Менеджер", "📱 Отправить телефон", "🔔 Подписка")
B_CANCEL = "Отмена"
PHONE_KB = {"keyboard": [[{"text": B_PHONE, "request_contact": True}], [{"text": B_CANCEL}]],
            "resize_keyboard": True, "one_time_keyboard": True}
NO_KB = {"remove_keyboard": True}
TALK_TTL = 1800          # окно «переписки с менеджером» после последнего сообщения
REPLY_TTL = 30 * 86400   # сколько менеджер может ответить на пересланное сообщение
COMMANDS_STAFF = [
    {"command": "start", "description": "Меню"},
    {"command": "new", "description": "Новые заказы"},
    {"command": "work", "description": "Заказы в работе"},
    {"command": "today", "description": "Сводка за сегодня"},
]
LINK_TTL = 900  # ссылка привязки Telegram / входа в админку живёт 15 минут
COMMANDS_MANAGER = COMMANDS_CLIENT + [
    {"command": "new", "description": "Новые заказы"},
    {"command": "work", "description": "Заказы в работе"},
    {"command": "today", "description": "Сводка за сегодня"},
]
STATUS_EMOJI = {"new": "🆕", "accepted": "✅", "processing": "⚙️", "awaiting": "⏳", "assembled": "📦", "done": "🏁",
                "cancelled": "✖️"}


def _prov() -> str:
    """Через какой мессенджер пришёл клиент: бот MAX работает этой же логикой (app.notify.maxbridge)."""
    return "max" if tg.current_bot.get() == "max" else "telegram"


def talk_key(chat_id, prov: str | None = None) -> str:
    """Режим «переписка с менеджером»; у MAX и Telegram номера пользователей — разные пространства."""
    return f"{'mx' if (prov or _prov()) == 'max' else 'tg'}:talk:{chat_id}"


def client_ref(chat_id, prov: str | None = None) -> str:
    """Адрес клиента для ответа менеджера реплаем: «max:<id>» для MAX, просто id — для Telegram."""
    return f"max:{chat_id}" if (prov or _prov()) == "max" else str(chat_id)


def update_key(which: str, update_id: int) -> str:
    """Защита от повторной обработки. У каждого бота своя нумерация update_id."""
    return f"tg:upd:{update_id}" if which == "client" else f"tg:upd:{which}:{update_id}"


def reply_key(which: str, chat, message_id) -> str:
    """Связка «сообщение у менеджера → чат клиента». Номера сообщений у разных ботов пересекаются."""
    return f"tg:reply:{chat}:{message_id}" if which == "client" else f"tg:reply:{which}:{chat}:{message_id}"


# ---------------- Ветки чатов ИП в боте ----------------
# У ИП переписка разложена по веткам: общий чат организации и ветка каждого заказа (app.customers.orgs).
# Ветка в Redis кодируется строкой: «o<id заказа>» — ветка заказа, «c» — общий чат.
THREAD_TTL = 1800    # выбранная человеком ИП ветка: следующие сообщения — туда же без вопроса
PENDING_TTL = 600    # сообщение ждёт ответа на «Куда отправить?»
PENDING_MAX = 20     # сколько сообщений (альбом фото) ждут одного выбора
THREAD_ORDERS = 5    # активных заказов в вопросе «Куда отправить?»


def _pfx(prov: str | None = None) -> str:
    return "mx" if (prov or _prov()) == "max" else "tg"


def thread_key(chat_id, message_id, prov: str | None = None) -> str:
    """Уведомление клиенту по заказу (или из общего чата) → ветка: ответ реплаем ложится туда же."""
    return f"{_pfx(prov)}:thr:{chat_id}:{message_id}"


def choice_key(chat_id, prov: str | None = None) -> str:
    return f"{_pfx(prov)}:thrsel:{chat_id}"


def split_ref(ref) -> tuple[str, str | None]:
    """Значение связки «уведомление менеджеру → клиент»: «<клиент>» или «<клиент>|<ветка>»."""
    ref, _, thr = str(ref).partition("|")
    return ref, thr or None


def thread_oid(thr) -> int | None:
    """«o17» → 17, «c» → 0 (общий чат), что-то другое → None."""
    thr = str(thr or "")
    if thr == "c":
        return 0
    return int(thr[1:]) if thr.startswith("o") and thr[1:].isdigit() else None


def thread_enc(o: Order | None) -> str:
    return f"o{o.id}" if o else "c"


def _short(s: str, n: int = 28) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


async def _point_names(db: AsyncSession, ids) -> dict[int, str]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    return {p.id: (p.title or p.address or "").strip() for p in
            (await db.execute(select(CustomerPoint).where(CustomerPoint.id.in_(ids)))).scalars()}


def _order_label(o: Order, pts: dict[int, str]) -> str:
    """«№17 · Мира» — заказ и адрес ИП, для которого он оформлен."""
    pt = pts.get(o.point_id) if o.point_id else None
    return f"№{o.number}" + (f" · {_short(pt)}" if pt else "")


async def thread_label(db: AsyncSession, org: CustomerOrg, o: Order | None) -> str:
    """«ИП Петров · №17 · Мира» или «ИП Петров · общий чат»."""
    if not o:
        return f"{org.name} · общий чат"
    return f"{org.name} · {_order_label(o, await _point_names(db, [o.point_id]))}"


async def _visible_active(db: AsyncSession, customer: Customer, ctx: orgs.Ctx, limit: int = THREAD_ORDERS) -> list[Order]:
    return list((await db.execute(select(Order).where(orgs.order_cond(customer.id, ctx), Order.status.in_(orders.ACTIVE))
                                  .order_by(Order.id.desc()).limit(limit))).scalars())


async def _org_target(db: AsyncSession, customer: Customer, ctx: orgs.Ctx, chat_id, order_id: int | None,
                      thr: str | None) -> tuple[str, object]:
    """Куда положить сообщение человека ИП: («o», заказ) | («c», None) | («ask», активные заказы).
    Порядок: ответ реплаем на уведомление → «Вопрос по заказу» → выбор за последние 30 минут → спросить
    (если видимых активных заказов нет — сразу общий чат). Видимость ветки проверяется каждый раз."""
    remembered = await get_redis().get(choice_key(chat_id))
    for cand in (thr, f"o{order_id}" if order_id else None, remembered):
        oid = thread_oid(cand)
        if oid is None:
            continue
        if oid == 0:
            return "c", None
        o = await db.get(Order, oid)
        if o and o.tenant_id == customer.tenant_id and orgs.can_see_order(customer.id, ctx, o):
            return "o", o
    act = await _visible_active(db, customer, ctx)
    return ("ask", act) if act else ("c", None)


async def _thread_kb(db: AsyncSession, org: CustomerOrg, rows: list[Order], nonce: str) -> dict:
    pts = await _point_names(db, [o.point_id for o in rows])
    kb = [[{"text": _short(f"💬 Общий чат · {org.name}", 40), "callback_data": f"c:thr:{nonce}:c"}]]
    kb += [[{"text": f"📦 {_order_label(o, pts)}", "callback_data": f"c:thr:{nonce}:o{o.id}"}] for o in rows]
    return {"inline_keyboard": kb}


async def _ask_thread(db: AsyncSession, chat_id, m: dict | None, org: CustomerOrg, rows: list[Order]) -> None:
    """«Куда отправить?» Сообщение ждёт выбора в Redis (не в callback_data — там 64 байта).
    Несколько сообщений подряд (альбом фото) ждут одного вопроса и уходят вместе."""
    r = get_redis()
    qk, nk = f"{_pfx()}:thrq:{chat_id}", f"{_pfx()}:thrn:{chat_id}"
    if m is not None:
        n = await r.rpush(qk, json.dumps(m, ensure_ascii=False))
        await r.ltrim(qk, -PENDING_MAX, -1)
        await r.expire(qk, PENDING_TTL)
        if n > 1 and await r.get(nk):  # вопрос уже задан — это сообщение уйдёт вместе с первым
            return
    nonce = secrets.token_hex(3)
    await r.set(nk, nonce, ex=PENDING_TTL)
    text = ("Куда отправить сообщение?" if m is not None else "Куда отправлять следующие сообщения?") + \
        "\n<i>Можно в общий чат ИП или в ветку заказа — её видят люди этого адреса.</i>"
    await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=text,
                  reply_markup=await _thread_kb(db, org, rows, nonce))


async def remember_choice(chat_id, enc: str, prov: str | None = None) -> None:
    """Запомнить ветку на 30 минут. Номер заказа из «Вопрос по заказу» в режиме переписки сбрасываем —
    иначе он перебил бы новый выбор (сам режим переписки остаётся, если был)."""
    r = get_redis()
    await r.set(choice_key(chat_id, prov), enc, ex=THREAD_TTL)
    await r.set(talk_key(chat_id, prov), 0, xx=True, keepttl=True)


SWITCH_KB = {"inline_keyboard": [[{"text": "🔀 Сменить ветку", "callback_data": "c:thrsw"}]]}


async def _thread_ack(chat_id, enc: str, label: str) -> None:
    """Куда ушло сообщение — не на каждое сообщение, а при смене ветки и не чаще раза в 5 минут."""
    r = get_redis()
    ak = f"{_pfx()}:thrack:{chat_id}"
    if await r.get(ak) == enc:
        return
    await r.set(ak, enc, ex=300)
    await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=f"✅ Отправлено · {esc(label)}",
                  reply_markup=SWITCH_KB)


async def thread_switch(chat_id: int, user: dict, msg: dict | None) -> str | None:
    """Кнопка «Сменить ветку»: показать выбор заново (следующие сообщения пойдут в выбранную ветку)."""
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        customer, _ = await _client(db, tenant, user)
        ctx = await orgs.ctx_of(db, customer.id)
        if not ctx:
            await db.commit()
            return "Вы не состоите в ИП"
        rows = await _visible_active(db, customer, ctx)
        await db.commit()
        if not rows:
            await remember_choice(chat_id, "c")
            return "Активных заказов нет — сообщения идут в общий чат ИП"
        await _ask_thread(db, chat_id, None, ctx.org, rows)
    return None


async def thread_pick(cq: dict, data: str) -> tuple[str, bool]:
    """c:thr:<nonce>:<ветка> — выбор ветки: отправить ждущие сообщения и запомнить выбор на 30 минут."""
    user = cq.get("from") or {}
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id") or user.get("id")
    parts = data.split(":")
    if len(parts) != 4:
        return "Неизвестное действие", True
    nonce, thr = parts[2], parts[3]
    oid = thread_oid(thr)
    r = get_redis()
    qk, nk = f"{_pfx()}:thrq:{chat_id}", f"{_pfx()}:thrn:{chat_id}"
    if oid is None or not nonce or await r.get(nk) != nonce:
        return "Кнопка устарела — отправьте сообщение ещё раз", True
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        customer, _ = await _client(db, tenant, user)
        ctx = await orgs.ctx_of(db, customer.id)
        o = await db.get(Order, oid) if oid else None
        if not ctx or (oid and not (o and o.tenant_id == tenant.id and orgs.can_see_order(customer.id, ctx, o))):
            await db.commit()
            return "Эта ветка вам недоступна", True
        async with r.pipeline(transaction=True) as p:  # забрать ждущие сообщения ровно один раз
            p.lrange(qk, 0, -1)
            p.delete(qk, nk)
            raw, _ = await p.execute()
        enc = thread_enc(o)
        await remember_choice(chat_id, enc)
        label = await thread_label(db, ctx.org, o)
        delivered = sent = 0
        for item in raw or []:
            try:
                m = json.loads(item)
            except ValueError:
                continue
            sent += 1
            delivered += bool(await _deliver(db, tenant, customer, ctx, m, user, o))
        await db.commit()
    await r.set(f"{_pfx()}:thrack:{chat_id}", enc, ex=300)
    text = (f"✅ Отправлено · {esc(label)}" if delivered else
            f"Сообщение сохранено в чате · {esc(label)}, но менеджеру в мессенджер не доставлено" if sent else
            f"Дальше сообщения — сюда: {esc(label)}")
    try:
        await tg.call("editMessageText", chat_id=chat_id, message_id=msg.get("message_id"), text=text, parse_mode="HTML",
                      reply_markup=SWITCH_KB)
    except tg.TelegramError:
        await tg.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=SWITCH_KB)
    return "", False


async def relay(src_bot: str, dst_bot: str, chat_id, m: dict, **extra) -> dict:
    """Переслать сообщение с вложением в чат другого бота. copyMessage работает только внутри одного бота,
    поэтому между ботами файл скачивается и отправляется заново (фото и документы до 20 МБ)."""
    if src_bot == dst_bot:
        return await tg.call("copyMessage", bot=dst_bot, chat_id=chat_id, from_chat_id=m["chat"]["id"],
                             message_id=m["message_id"], **extra)
    caption = m.get("caption")
    for kind in ("photo", "document", "video", "voice", "audio"):
        f = m.get(kind)
        if not f:
            continue
        f = f[-1] if kind == "photo" else f
        if (f.get("file_size") or 0) > 20 * 1024 * 1024:
            break
        data = await tg.download(src_bot, f["file_id"])
        method = {"photo": "sendPhoto", "document": "sendDocument", "video": "sendVideo", "voice": "sendVoice",
                  "audio": "sendAudio"}[kind]
        return await tg.upload(dst_bot, method, kind, data, f.get("file_name") or f"{kind}.bin",
                               chat_id=chat_id, caption=caption, **extra)
    return await tg.call("sendMessage", bot=dst_bot, chat_id=chat_id,
                         text="[вложение, которое бот не может переслать]" + (f"\n{caption}" if caption else ""), **extra)


def base_url() -> str:
    return settings.public_url.rstrip("/")


def webapp(path: str = "/") -> dict:
    return {"url": base_url() + path}


async def default_tenant(db: AsyncSession) -> Tenant | None:
    return (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one_or_none()


def _profile(u: dict) -> dict:
    name = " ".join(x for x in (u.get("first_name"), u.get("last_name")) if x)
    return {"name": name, "username": u.get("username"), "language_code": u.get("language_code"),
            "allows_write_to_pm": True}


async def _client(db: AsyncSession, tenant: Tenant, user: dict) -> tuple[Customer, AuthIdentity]:
    """Пользователь, написавший боту, сразу попадает в CRM (тот же профиль, что и при входе через Mini App)."""
    customer = await login_with_identity(db, tenant, _prov(), str(user["id"]), _profile(user), None)
    ident = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.tenant_id == tenant.id, AuthIdentity.provider == _prov(),
        AuthIdentity.provider_uid == str(user["id"])))).scalar_one()
    return customer, ident


async def _staff_ctx(db: AsyncSession, tenant: Tenant, user_id: str) -> tuple[bool, StaffUser | None]:
    if _prov() == "max":  # менеджерское меню и уведомления — только в Telegram
        return False, None
    staff_all = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars())
    staff = team.attach(tenant, next((s for s in staff_all if s.is_active and str(s.telegram_id or "") == user_id), None))
    groups = ns.recipients(tenant, [])  # общие чаты из настроек
    is_mgr = team.has(staff, "orders") or user_id in groups
    return is_mgr, staff


def _date(d) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}" if d else ""


# ---------------- Клиент ----------------

async def _client_vars(db: AsyncSession, customer: Customer | None, first_name: str = "") -> dict:
    """{name} и {manager} для текстов бота (HTML-экранированы): имя клиента и его закреплённого менеджера."""
    name = (first_name or (customer.name if customer else "") or "").strip().split(" ")[0]
    mgr = ""
    if customer and customer.manager_id:
        st = await db.get(StaffUser, customer.manager_id)
        mgr = (st.name or "").strip() if st and st.is_active else ""
    return {"name": esc(name), "manager": esc(mgr)}


MENU_ACTIONS = {"menu.catalog": {"web_app": None}, "menu.new": {"callback_data": "c:new"}, "menu.orders": {"callback_data": "c:orders"},
                "menu.talk": {"callback_data": "c:talk"}, "menu.sub": {"callback_data": "c:sub"}, "menu.phone": {"callback_data": "c:phone"}}


def menu_kb(tenant, sub: bool, is_mgr: bool = False) -> dict:
    """Главное меню клиента — по сетке, которую компания настроила в «Тексты ботов»."""
    kb = []
    for row in bot_texts.menu_layout(tenant):
        btns = []
        for key in row:
            act = MENU_ACTIONS.get(key)
            if act is None:
                continue
            text = RT(tenant, ("menu.sub_on" if sub else "menu.sub_off") if key == "menu.sub" else key)
            btns.append({"text": text, "web_app": webapp("/")} if "web_app" in act else {"text": text, **act})
        if btns:
            kb.append(btns)
    if is_mgr:
        kb += [[{"text": "🆕 Новые заказы", "callback_data": "m:list:new"}, {"text": "⚙️ В работе", "callback_data": "m:list:work"}],
               [{"text": "📊 Сводка за сегодня", "callback_data": "m:today"}]]
    return {"inline_keyboard": kb}


async def _drop_reply_keyboard(chat_id: int):
    """Убрать старую постоянную клавиатуру у тех, кто запускал бота раньше (сообщение сразу удаляется)."""
    try:
        res = await tg.call("sendMessage", chat_id=chat_id, text="…", reply_markup={"remove_keyboard": True},
                            disable_notification=True)
        if isinstance(res, dict) and res.get("message_id"):
            await tg.call("deleteMessage", chat_id=chat_id, message_id=res["message_id"])
    except tg.TelegramError:
        pass


async def cmd_start(chat_id: int, user: dict, payload: str):
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        if not tenant:
            return
        customer, ident = await _client(db, tenant, user)
        since = await db.scalar(select(AuthIdentity.created_at).where(AuthIdentity.id == ident.id))
        fresh = not since or (utcnow() - since).total_seconds() < 60  # впервые написал боту
        data = dict(ident.data or {})
        if "subscribed" not in data:  # пользователь сам пришёл за прайсом — подписка по умолчанию, отключается кнопкой
            data["subscribed"] = True
        old_kb = not data.get("kb_v2")
        data["kb_v2"] = True
        ident.data = data
        sub = data.get("subscribed")
        v = await db.get(PriceVersion, tenant.current_price_version_id) if tenant.current_price_version_id else None
        count = (await db.execute(select(func.count()).select_from(PriceItem).where(PriceItem.version_id == v.id))).scalar() if v else 0
        is_mgr, _ = await _staff_ctx(db, tenant, str(user["id"]))
        cv = await _client_vars(db, customer, user.get("first_name") or "")
        await db.commit()

    if old_kb:
        await _drop_reply_keyboard(chat_id)
    if payload.startswith("order_") and payload[6:].isdigit():
        return await client_order(chat_id, user, int(payload[6:]))

    if v:
        arrival = v.published_at.astimezone(TZ).date() if v.published_at else v.price_date
        new = (v.stats or {}).get("new")
        new = new if new and new < count else 0  # первый прайс целиком «новый» — не пишем «366 новинок»
        positions = (f"{count} {ns.plural(count, 'позиция', 'позиции', 'позиций')}"
                     + (f" · {new} {ns.plural(new, 'новинка', 'новинки', 'новинок')}" if new else ""))
        price = RT(tenant, "start.price", date=_date(arrival), positions=positions)
    else:
        price = RT(tenant, "start.no_price")
    lines = [RT(tenant, "start.message", price=price, **cv)]
    if fresh:
        lines += ["", RT(tenant, "start.link")]
    await tg.call("sendMessage", chat_id=chat_id, text="\n".join(lines), parse_mode="HTML",
                  reply_markup=menu_kb(tenant, sub, is_mgr))
    if is_mgr:
        try:
            await tg.call("setMyCommands", commands=client_commands(tenant) + COMMANDS_MANAGER[len(CLIENT_COMMANDS):],
                          scope={"type": "chat", "chat_id": chat_id})
        except tg.TelegramError:
            pass


async def cmd_orders(chat_id: int, user: dict):
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        customer, _ = await _client(db, tenant, user)
        ctx = await orgs.ctx_of(db, customer.id)  # человек ИП — заказы своих адресов (или всей ИП)
        rows = (await db.execute(select(Order).where(orgs.order_cond(customer.id, ctx))
                                 .order_by(Order.id.desc()).limit(8))).scalars().all()
        pts = await _point_names(db, [o.point_id for o in rows]) if ctx else {}
        await db.commit()
    if not rows:
        return await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=RT(tenant, "reply.no_orders"),
                             reply_markup={"inline_keyboard": [[{"text": RT(tenant, "menu.open_price"), "web_app": webapp("/")}]]})
    text = ["<b>Мои заказы</b>", ""] + [
        f"{STATUS_EMOJI.get(o.status, '')} №{o.number} · {o.created_at.astimezone(TZ):%d.%m} · {ns.money(o.total)} — {ORDER_STATUSES[o.status]}"
        + (f"\n      📍 {esc(_short(pts[o.point_id], 40))}" if o.point_id in pts else "")
        for o in rows]
    kb = [[{"text": f"№{o.number}", "callback_data": f"c:o:{o.id}"} for o in rows[i:i + 4]] for i in range(0, len(rows), 4)]
    await tg.call("sendMessage", chat_id=chat_id, text="\n".join(text), parse_mode="HTML", reply_markup={"inline_keyboard": kb})


def _client_order_kb(o: Order, tenant: Tenant | None = None, can_act: bool = True) -> dict:
    kb = [[{"text": "Открыть заказ" + (" · повторить" if o.status in orders.CLOSED else ""),
            "web_app": webapp(f"/orders/{o.id}")}]]
    if o.status == "new" and can_act:
        kb.append([{"text": RT(tenant, "order.btn_cancel"), "callback_data": f"c:oc?:{o.id}"}])
    kb.append([{"text": RT(tenant, "order.btn_question"), "callback_data": f"c:talk:{o.id}"}])
    return {"inline_keyboard": kb}


async def client_order(chat_id: int, user: dict, oid: int, msg: dict | None = None, action: str | None = None) -> str | None:
    """Карточка заказа для клиента; action=cancel? — подтверждение, cancel — отмена (только пока заказ новый)."""
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        customer, _ = await _client(db, tenant, user)
        o = (await db.execute(select(Order).where(Order.id == oid).with_for_update())).scalar_one_or_none()
        ctx = await orgs.ctx_of(db, customer.id)  # ИП: видны заказы своих адресов, отменяет автор или владелец
        if not o or o.tenant_id != tenant.id or not orgs.can_see_order(customer.id, ctx, o):
            await db.commit()
            return "Заказ не найден"
        can_act = orgs.can_act_on_order(customer.id, ctx, o)
        if action in ("cancel?", "cancel") and not can_act:
            await db.commit()
            return "Отменить может тот, кто оформил заказ, или владелец ИП"
        if action == "cancel?":
            if o.status != "new":
                return "Заказ уже у менеджера — напишите ему, чтобы отменить"
            await db.commit()
            await tg.call("editMessageReplyMarkup", chat_id=msg["chat"]["id"], message_id=msg["message_id"], reply_markup={
                "inline_keyboard": [[{"text": "Да, отменить", "callback_data": f"c:oc:{oid}"},
                                     {"text": "Нет", "callback_data": f"c:ob:{oid}"}]]})
            return None
        if action == "cancel":
            if o.status != "new":
                await db.commit()
                return "Заказ уже у менеджера — напишите ему, чтобы отменить"
            await orders.set_status(db, o, "cancelled", staff=None, source="customer", comment="Отменён клиентом в Telegram")
            await db.commit()
            await try_enqueue("notify_order", oid, "status")
        else:
            await db.commit()
        o, t, _, _ = await ns._context(db, oid)
        text = ns.order_text(o, None, v=modules.vocab(t), title="Заказ")
    if msg and action:
        await tg.call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"], text=text,
                      parse_mode="HTML", reply_markup=_client_order_kb(o, tenant, can_act))
        return "Заказ отменён" if action == "cancel" else None
    await tg.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", reply_markup=_client_order_kb(o, tenant, can_act))
    return None


# ---------------- Поиск и новинки ----------------

def price_desc(pi: PriceItem, v: dict) -> str:
    """«32 ₽ / стебель · 800 ₽ за банч (25 шт.)» — слова из словаря ядра и модулей (modules.vocab)."""
    pack = orders.pack_price(pi)
    unit = f"{ns.money(pi.price_per_stem)} / {v['per_unit']} · " if pi.price_per_stem is not None and (pi.pack_qty or 0) > 1 else ""
    return unit + (f"{ns.money(pack)} за {modules.pack_word(v, pi.price_unit, 'for')} ({pi.pack_qty} шт.)"
                   if pi.pack_qty and pi.pack_qty > 1 else f"{ns.money(pack)}")


async def search(db: AsyncSession, tenant: Tenant | None, q: str, limit: int, only_new: bool = False):
    vid = tenant.current_price_version_id if tenant else None
    if not vid:
        return [], 0
    conds = [Product.tenant_id == tenant.id, PriceItem.version_id == vid, Product.hidden.is_(False)]
    if only_new:
        conds.append(PriceItem.is_new.is_(True))
    for w in norm(q).split()[:5]:
        conds.append(Product.search_text.ilike(f"%{w}%"))
    base = select(Product, PriceItem).join(PriceItem, PriceItem.product_id == Product.id).where(*conds)
    total = (await db.execute(select(func.count()).select_from(base.subquery()))).scalar()
    if only_new and not q.strip():  # «Новинки»: витрина — виды по кругу, с фото вперёд
        r = showcase.rank(vid)
        rows = (await db.execute(base.join(r, r.c.pid == Product.id).order_by(*showcase.order(r)).limit(limit))).all()
    else:
        rows = (await db.execute(base.order_by(PriceItem.is_new.desc(), Product.title).limit(limit))).all()
    return rows, total


HIDDEN_PRICE = "цена — после одобрения аккаунта"


async def prices_open(db: AsyncSession, tenant: Tenant | None, tg_user_id) -> bool:
    """Видит ли этот пользователь Telegram цены (одобрение регистраций — см. app.customers.access)."""
    from app.customers import access

    if not tenant or not access.settings_of(tenant)["approval"]:
        return True
    ident = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.tenant_id == tenant.id, AuthIdentity.provider == _prov(),
        AuthIdentity.provider_uid == str(tg_user_id)))).scalar_one_or_none()
    return await access.is_open(db, tenant, await db.get(Customer, ident.customer_id) if ident else None)


def _list_text(tenant, head: str, rows, show_prices: bool = True) -> str:
    v = modules.vocab(tenant)
    out = [head, ""]
    for p, pi in rows:
        out.append(f"{'✨ ' if pi.is_new else '• '}<b>{esc(p.title)}</b>\n    {esc(price_desc(pi, v) if show_prices else HIDDEN_PRICE)}")
    if not show_prices:
        out += ["", RT(tenant, "reply.hidden_prices")]
    return "\n".join(out)


async def cmd_search(chat_id: int, q: str):
    q = q.strip()[:80]
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        rows, total = await search(db, tenant, q, 8)
        show = await prices_open(db, tenant, chat_id)
    if not rows:
        return await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML",
                             text=RT(tenant, "reply.not_found", q=esc(q)),
                             reply_markup={"inline_keyboard": [[{"text": RT(tenant, "menu.talk"), "callback_data": "c:talk"}],
                                                               [{"text": RT(tenant, "menu.open_price"), "web_app": webapp("/")}]]})
    kb = [[{"text": RT(tenant, "menu.open_price") + (f" — все {total}" if total > len(rows) else ""),
            "web_app": webapp(f"/catalog?q={urlquote(q)}")}]]
    await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", reply_markup={"inline_keyboard": kb},
                  text=_list_text(tenant, f"🔎 «{esc(q)}» — {total} {ns.plural(total, 'позиция', 'позиции', 'позиций')}", rows, show))


async def cmd_novinki(chat_id: int):
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        rows, total = await search(db, tenant, "", 15, only_new=True)
        show = await prices_open(db, tenant, chat_id)
    if not rows:
        return await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=RT(tenant, "reply.no_new"),
                             reply_markup={"inline_keyboard": [[{"text": RT(tenant, "menu.open_price"), "web_app": webapp("/")}]]})
    await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML",
                  text=_list_text(tenant, f"✨ <b>Новинки поступления: {total}</b>", rows, show),
                  reply_markup={"inline_keyboard": [[{"text": RT(tenant, "menu.all_new"), "web_app": webapp("/catalog?sort=new")}]]})


# ---------------- Переписка клиента с менеджером ----------------

async def _save_to_chat(db: AsyncSession, tenant: Tenant, customer_id: int, author: str, m: dict, body: str,
                        order_id: int | None = None, staff: StaffUser | None = None, bot: str | None = None,
                        org_id: int | None = None) -> OrderMessage:
    """Сообщение из Telegram — в общий чат клиента (фото сохраняются у нас, остальные вложения — пометкой).
    ИП: order_id — ветка заказа, без него — общий чат организации (org_id — по умолчанию организация автора)."""
    from app.chats import service as chat
    from app.orders.feedback import _save_photo

    bot = bot or tg.current_bot.get()
    src = "max" if bot == "max" else "telegram"
    atts = []
    if m.get("photo"):
        f = m["photo"][-1]
        if (f.get("file_size") or 0) <= 15 * 1024 * 1024:
            try:
                atts.append(_save_photo(await tg.download(bot, f["file_id"]), tenant.id, f"c{customer_id}"))
            except Exception:  # noqa: BLE001 — не скачалось: останется текстовая пометка
                log.info("фото из Telegram не сохранено в чат")
    if not atts and not m.get("text"):
        body = (f"[вложение из {'MAX' if src == 'max' else 'Telegram'}] " + body).strip()
    oid = order_id or await chat.default_order(db, customer_id)
    # человек ИП: без заказа — в общий чат организации
    return chat.add(db, tenant.id, customer_id, author, body, staff=staff, attachments=atts, order_id=oid, source=src,
                    org_id=org_id or await orgs.org_id_of(db, customer_id))


async def start_talk(chat_id: int, order_id: int | None = None):
    await get_redis().set(talk_key(chat_id), order_id or 0, ex=TALK_TTL)
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        cv = await _client_vars(db, await ns.customer_by_tg(db, tenant.id, str(chat_id), _prov()) if tenant else None)
        text = RT(tenant, "reply.talk", **cv)
        end = RT(tenant, "talk.btn_end")
    await tg.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
                  reply_markup={"inline_keyboard": [[{"text": end, "callback_data": "c:talkend"}]]})


async def _deliver(db: AsyncSession, tenant: Tenant, customer: Customer, ctx: orgs.Ctx | None, m: dict, user: dict,
                   o: Order | None) -> bool | None:
    """Сообщение клиента — в чат на сайте (у ИП — в ветку o или общий чат) и менеджерам в Telegram.
    Ответ менеджера реплаем уходит клиенту и ложится в ту же ветку.
    True — хоть одному менеджеру доставлено, False — не доставлено, None — получателей в Telegram нет."""
    chat_id = m["chat"]["id"]
    r = get_redis()
    staff_all = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars())
    chats = team.order_recipients(tenant, staff_all, await orders.active_manager_id(db, customer), "client_message")
    n_orders = (await db.execute(select(func.count()).select_from(Order).where(Order.customer_id == customer.id))).scalar()
    body = m.get("text") or m.get("caption") or ""
    # В общий чат на сайте: менеджер видит всю переписку в одном месте и может ответить оттуда
    await _save_to_chat(db, tenant, customer.id, "customer", m, body, order_id=o.id if o else None,
                        org_id=ctx.org.id if ctx else None)
    label = await thread_label(db, ctx.org, o) if ctx else None
    await db.commit()
    await events.publish(tenant.id, customer.id, o.id if o else 0, "message", cid=customer.id,
                         **({"org": ctx.org.id} if ctx else {}))
    cid, cname, cphone = customer.id, customer.name, customer.phone
    # у ИП ответ менеджера реплаем — в ту же ветку; у обычного клиента — как раньше
    ref = client_ref(chat_id) + (f"|{thread_enc(o)}" if ctx else "")
    if not chats:
        return None
    who = " · ".join(x for x in (esc(cname or "Без имени"), f"@{esc(user['username'])}" if user.get("username") else "",
                                 esc(cphone or "")) if x)
    head = (f"💬 <b>Сообщение от клиента</b>\n{who}"
            + (f"\n🏢 <b>{esc(label)}</b>" if label else "")
            + f"\nЗаказов: {n_orders}"
            + (f" · вопрос по заказу №{o.number}" if o and not ctx else "")
            + (f"\n\n{esc(body)}" if m.get("text") else "")
            + "\n\n<i>Ответьте на это сообщение (Reply) — ответ уйдёт клиенту"
            + (" в эту ветку" if ctx else "") + ".</i>")
    kb = {"inline_keyboard": [[{"text": "Карточка клиента", "url": base_url() + f"/admin/customers/{cid}"}]]}
    delivered = 0
    sb = "staff" if await tg.staff_enabled() else "client"  # менеджерам — через бота сотрудников
    for mgr in chats:
        try:
            res = await tg.call("sendMessage", bot=sb, chat_id=mgr, text=head, parse_mode="HTML", reply_markup=kb)
            await r.set(reply_key(sb, mgr, res["message_id"]), ref, ex=REPLY_TTL)
            if not m.get("text"):
                res = await relay(tg.current_bot.get(), sb, mgr, m)
                await r.set(reply_key(sb, mgr, res["message_id"]), ref, ex=REPLY_TTL)
            delivered += 1
        except tg.TelegramError as e:
            log.info("переписка: менеджеру %s не доставлено: %s", mgr, e)
    return bool(delivered)


async def client_to_manager(m: dict, user: dict, order_id: int | None, thread: str | None = None):
    """thread — ветка из ответа реплаем на уведомление («o<id>» | «c»). Человек ИП без явной ветки получает
    вопрос «Куда отправить?» (если у него есть активные заказы)."""
    chat_id = m["chat"]["id"]
    r = get_redis()
    enc = label = None
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        customer, _ = await _client(db, tenant, user)
        ctx = await orgs.ctx_of(db, customer.id)
        if ctx:
            kind, o = await _org_target(db, customer, ctx, chat_id, order_id, thread)
            if kind == "ask":
                await _ask_thread(db, chat_id, m, ctx.org, o)
                await db.commit()
                await r.expire(talk_key(chat_id), TALK_TTL)
                return
            enc = thread_enc(o)
            await remember_choice(chat_id, enc)
            label = await thread_label(db, ctx.org, o)
        else:
            oid = order_id or thread_oid(thread)
            o = await db.get(Order, oid) if oid else None
            o = o if o and o.customer_id == customer.id else None
        delivered = await _deliver(db, tenant, customer, ctx, m, user, o)
        await db.commit()
    if delivered is None:
        return await tg.call("sendMessage", chat_id=chat_id,
                             parse_mode="HTML", text=await T("reply.talk_fail"))
    await r.expire(talk_key(chat_id), TALK_TTL)
    if not delivered:
        return await tg.call("sendMessage", chat_id=chat_id, text="Не получилось передать сообщение, попробуйте позже.")
    if enc:
        return await _thread_ack(chat_id, enc, label)
    if await r.set(talk_key(chat_id).replace(":talk:", ":talkack:"), 1, nx=True, ex=300):
        await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=await T("reply.talk_sent"))


async def _staff_to_org(db: AsyncSession, tenant: Tenant, staff: StaffUser | None, ctx: orgs.Ctx, m: dict,
                        thr: str | None) -> tuple[str, str]:
    """Ответ менеджера реплаем клиенту ИП — в ветку (или общий чат), как ответ на сайте: сообщение сохраняется,
    непрочитанное в ветке гасится, уведомление уходит всем, кто видит ветку (владелец, «все адреса», люди адреса).
    → (ветка, подпись ветки)."""
    oid = thread_oid(thr) or 0
    o = await db.get(Order, oid) if oid else None
    if o and (o.tenant_id != tenant.id or o.org_id != ctx.org.id):
        o = None
    target = o.customer_id if o else ctx.org.owner_customer_id
    body = m.get("text") or m.get("caption") or ""
    msg = await _save_to_chat(db, tenant, target, "staff", m, body, order_id=o.id if o else None, staff=staff,
                              bot=tg.current_bot.get(), org_id=ctx.org.id)
    await db.flush()
    cond = (OrderMessage.order_id == o.id) if o else \
        orgs.common_cond(ctx.org.id, legacy_customer_ids=await orgs.member_ids(db, ctx.org.id))
    await db.execute(update(OrderMessage).where(cond, OrderMessage.author == "customer", OrderMessage.read_at.is_(None))
                     .values(read_at=utcnow()).execution_options(synchronize_session=False))
    label = await thread_label(db, ctx.org, o)
    mid = msg.id
    await db.commit()
    await events.publish(tenant.id, target, o.id if o else 0, "message", cid=target, org=ctx.org.id)
    if o:
        await try_enqueue("notify_order", o.id, f"chat:{mid}")
    else:
        await try_enqueue("notify_chat", mid)
    return thread_enc(o), label


async def manager_to_client(m: dict, user: dict, client_chat: str):
    client_chat, thr = split_ref(client_chat)
    prov, client_chat = ("max", client_chat[4:]) if str(client_chat).startswith("max:") else ("telegram", str(client_chat))
    cbot = "max" if prov == "max" else "client"  # клиенту — его мессенджером
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        is_mgr, staff = await _staff_ctx(db, tenant, str(user["id"]))
        if not is_mgr:
            return
        ident = (await db.execute(select(AuthIdentity).where(
            AuthIdentity.tenant_id == tenant.id, AuthIdentity.provider == prov,
            AuthIdentity.provider_uid == str(client_chat)))).scalar_one_or_none()
        ctx = await orgs.ctx_of(db, ident.customer_id) if ident else None
        if ctx:  # ИП: в ветку, а доставка — уведомлением всем, кто видит ветку
            enc, label = await _staff_to_org(db, tenant, staff, ctx, m, thr)
            r = get_redis()
            await r.set(talk_key(client_chat, prov), 0, ex=TALK_TTL)  # ответ клиента сразу уйдёт менеджеру
            await remember_choice(client_chat, enc, prov)  # …и в ту же ветку
            return await tg.call("sendMessage", chat_id=m["chat"]["id"], reply_to_message_id=m["message_id"],
                                 text=f"✅ Отправлено · {label}")
        body = m.get("text") or m.get("caption") or ""
        if ident:
            await _save_to_chat(db, tenant, ident.customer_id, "staff", m, body, staff=staff, bot=tg.current_bot.get())
            await db.commit()
            await events.publish(tenant.id, ident.customer_id, 0, "message", cid=ident.customer_id)
        name = (staff.name if staff and staff.name else None) or "Менеджер"
    kb = {"inline_keyboard": [[{"text": "↩️ Ответить", "callback_data": "c:talk"}]]}
    try:  # клиенту — всегда клиентским ботом, даже если менеджер ответил в боте сотрудников
        if m.get("text"):
            await tg.call("sendMessage", bot=cbot, chat_id=client_chat, text=f"💬 <b>{esc(name)}</b>:\n{esc(m['text'])}",
                          parse_mode="HTML", reply_markup=kb)
        else:
            await tg.call("sendMessage", bot=cbot, chat_id=client_chat, text=f"💬 <b>{esc(name)}</b>:", parse_mode="HTML")
            await relay(tg.current_bot.get(), cbot, client_chat, m, reply_markup=kb)
    except tg.TelegramError as e:
        return await tg.call("sendMessage", chat_id=m["chat"]["id"], reply_to_message_id=m["message_id"],
                             text=f"⚠️ Клиенту не доставлено: {'он остановил бота' if e.blocked else 'ошибка Telegram'}")
    await get_redis().set(talk_key(client_chat, prov), 0, ex=TALK_TTL)  # ответ клиента сразу уйдёт менеджеру
    await tg.call("sendMessage", chat_id=m["chat"]["id"], reply_to_message_id=m["message_id"], text="✅ Отправлено клиенту")


async def save_phone(chat_id: int, user: dict, contact: dict):
    if str(contact.get("user_id")) != str(user.get("id")):
        return await tg.call("sendMessage", chat_id=chat_id, text="Отправьте свой номер кнопкой «📱 Отправить телефон».")
    phone = normalize_phone(contact.get("phone_number") or "")
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        customer, _ = await _client(db, tenant, user)
        if phone:
            customer.phone = phone
        await db.commit()
    await tg.call("sendMessage", chat_id=chat_id, reply_markup=NO_KB,
                  text=f"✅ Номер {phone} сохранён — подставим его в заказ." if phone
                  else "Не удалось распознать номер.")


async def toggle_sub(chat_id: int, user: dict) -> bool:
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        _, ident = await _client(db, tenant, user)
        data = dict(ident.data or {})
        data["subscribed"] = not data.get("subscribed", False)
        ident.data = data
        await db.commit()
        return data["subscribed"]


# ---------------- Менеджер ----------------

async def _manager_list(chat_id: int, user: dict, statuses: list[str], title: str):
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        is_mgr, _ = await _staff_ctx(db, tenant, str(user["id"]))
        if not is_mgr:
            return await tg.call("sendMessage", chat_id=chat_id, text="Команда доступна менеджерам.")
        _, me = await _staff_ctx(db, tenant, str(user["id"]))
        scope = team.order_scope(me) if me else []
        rows = (await db.execute(select(Order).where(Order.tenant_id == tenant.id, Order.status.in_(statuses), *scope)
                                 .order_by(Order.id.desc()).limit(15))).scalars().all()
    if not rows:
        return await tg.call("sendMessage", chat_id=chat_id, text=f"{title}: нет")
    text = [f"<b>{title}: {len(rows)}</b>", ""] + [
        f"{STATUS_EMOJI.get(o.status, '')} №{o.number} · {esc((o.contact or {}).get('name') or '')} · {ns.money(o.total)}"
        + (f" · к {_date(o.desired_date)}" if o.desired_date else "") for o in rows]
    kb = [[{"text": f"№{o.number}", "callback_data": f"m:show:{o.id}"} for o in rows[i:i + 4]] for i in range(0, len(rows), 4)]
    await tg.call("sendMessage", chat_id=chat_id, text="\n".join(text), parse_mode="HTML", reply_markup={"inline_keyboard": kb})


async def cmd_today(chat_id: int, user: dict):
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        is_mgr, me = await _staff_ctx(db, tenant, str(user["id"]))
        if not is_mgr:
            return await tg.call("sendMessage", chat_id=chat_id, text="Команда доступна менеджерам.")
        start = datetime.combine(datetime.now(TZ).date(), time.min, tzinfo=TZ)
        t = and_(Order.tenant_id == tenant.id, *(team.order_scope(me) if me else []))
        n, s = (await db.execute(select(func.count(), func.coalesce(func.sum(Order.total), 0)).where(
            t, Order.created_at >= start, Order.status != "cancelled"))).one()
        by = dict((await db.execute(select(Order.status, func.count()).where(t).group_by(Order.status))).all())
        newc = (await db.execute(select(func.count()).select_from(Customer).where(
            Customer.tenant_id == tenant.id, Customer.created_at >= start))).scalar()
    text = (f"📊 <b>Сегодня, {_date(start.date())}</b>\n\nЗаказов: <b>{n}</b> на {ns.money(s)}\n"
            f"Новых клиентов: {newc}\n\n"
            f"🆕 Ждут менеджера: <b>{by.get('new', 0)}</b>\n"
            f"⚙️ В работе: {sum(by.get(k, 0) for k in ('accepted', 'processing', 'awaiting', 'assembled'))}")
    await tg.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", reply_markup={"inline_keyboard": [
        [{"text": "🆕 Новые", "callback_data": "m:list:new"}, {"text": "⚙️ В работе", "callback_data": "m:list:work"}],
        [{"text": "Открыть админку", "url": base_url() + "/admin/orders"}]]})


async def show_order(chat_id: int, oid: int, user_id: str):
    async with SessionLocal() as db:
        o = await db.get(Order, oid)
        if not o:
            return
        tenant = await db.get(Tenant, o.tenant_id)
        is_mgr, me = await _staff_ctx(db, tenant, user_id)
        if not is_mgr or (me and not team.can_see_order(me, o)):
            return
        ctx = await ns._context(db, oid)
    _, _, _, tg_user = ctx
    await tg.call("sendMessage", chat_id=chat_id, text=ns.order_text(o, tg_user, v=modules.vocab(tenant), title="ЗАКАЗ"), parse_mode="HTML",
                  reply_markup=ns.order_buttons(o), disable_web_page_preview=True)


# ---------------- Кнопки ----------------

async def on_callback(cq: dict):
    data = cq.get("data") or ""
    user = cq.get("from") or {}
    chat_id = ((cq.get("message") or {}).get("chat") or {}).get("id") or user.get("id")

    async def answer(text: str = "", alert: bool = False):
        try:
            await tg.call("answerCallbackQuery", callback_query_id=cq["id"], text=text[:190] or None, show_alert=alert)
        except tg.TelegramError as e:
            log.info("answerCallbackQuery: %s", e)

    if data.startswith(("c:in:", "c:inno:")):
        return await client_login_confirm(cq, data)
    if data == "c:outall":
        return await sign_out_all(cq, "client")
    if data.startswith("s:") and _prov() == "telegram":  # бота сотрудников нет — вход сотрудника через клиентского
        return await staff_callback(cq, data)
    if data.startswith("c:rate:"):
        return await client_rate(cq, data)
    if data == "c:orders":
        await answer()
        return await cmd_orders(chat_id, user)
    if data.startswith(("c:o:", "c:ob:")) and data.rsplit(":", 1)[1].isdigit():
        back = data.startswith("c:ob:")  # «Нет» в подтверждении отмены — вернуть карточку на место
        err = await client_order(chat_id, user, int(data.rsplit(":", 1)[1]), cq.get("message") if back else None,
                                 "show" if back else None)
        return await answer(err or "", bool(err))
    if data.startswith(("c:oc?:", "c:oc:")):
        act, _, oid = data[2:].partition(":")
        if not oid.isdigit():
            return await answer("Неизвестное действие")
        err = await client_order(chat_id, user, int(oid), cq.get("message"), "cancel?" if act == "oc?" else "cancel")
        return await answer(err or "", bool(err) and err != "Заказ отменён")
    if data == "c:talk" or (data.startswith("c:talk:") and data[7:].isdigit()):
        await answer()
        return await start_talk(chat_id, int(data[7:]) if data.startswith("c:talk:") else None)
    if data.startswith("c:thr:"):
        err, alert = await thread_pick(cq, data)
        return await answer(err, alert)
    if data == "c:thrsw":
        err = await thread_switch(chat_id, user, cq.get("message"))
        return await answer(err or "", False)
    if data == "c:talkend":
        await get_redis().delete(talk_key(chat_id))
        await answer("Готово")
        return await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=await T("reply.talk_end"))
    if data == "c:sub":
        on = await toggle_sub(chat_id, user)
        msg = cq.get("message") or {}
        kb = (msg.get("reply_markup") or {}).get("inline_keyboard")
        if kb and msg.get("message_id"):  # переключить подпись кнопки прямо в меню
            for row in kb:
                for b in row:
                    if b.get("callback_data") == "c:sub":
                        b["text"] = await T("menu.sub_on" if on else "menu.sub_off")
            try:
                await tg.call("editMessageReplyMarkup", chat_id=chat_id, message_id=msg["message_id"],
                              reply_markup={"inline_keyboard": kb})
            except tg.TelegramError:
                pass
        return await answer("🔔 Пришлю, когда выйдет новое поступление" if on else "🔕 Уведомления выключены")
    if data == "c:new":
        await answer()
        return await cmd_novinki(chat_id)
    if data == "c:phone":
        await answer()
        return await tg.call("sendMessage", chat_id=chat_id, reply_markup=PHONE_KB,
                             parse_mode="HTML", text=await T("reply.phone"))
    if data == "m:today":
        await answer()
        return await cmd_today(chat_id, user)
    if data.startswith("m:list:"):
        await answer()
        kind = data[7:]
        return await _manager_list(chat_id, user, ["new"] if kind == "new" else list(orders.ACTIVE - {"new"}),
                                   "Новые заказы" if kind == "new" else "В работе")
    if data.startswith("m:show:") and data[7:].isdigit():
        await answer()
        return await show_order(chat_id, int(data[7:]), str(user.get("id")))
    if data.startswith("o:"):
        return await _order_action(cq, answer)
    if data.startswith("a:"):
        return await _access_action(cq, answer)
    await answer("Неизвестное действие")


async def _access_action(cq: dict, answer):
    """a:approved|rejected:<id клиента> — одобрить или отклонить регистрацию прямо из уведомления."""
    parts = (cq.get("data") or "").split(":")
    if len(parts) != 3 or parts[1] not in ("approved", "rejected") or not parts[2].isdigit():
        return await answer("Неизвестное действие")
    status, cid = parts[1], int(parts[2])
    user_id = str((cq.get("from") or {}).get("id") or "")
    msg = cq.get("message") or {}
    async with SessionLocal() as db:
        c = (await db.execute(select(Customer).where(Customer.id == cid).with_for_update())).scalar_one_or_none()
        if not c:
            return await answer("Клиент не найден", True)
        tenant = await db.get(Tenant, c.tenant_id)
        _, staff = await _staff_ctx(db, tenant, user_id)
        if not staff or not team.has(staff, "approve") or not team.can_see_customer(staff, c):
            return await answer("Нет права одобрять регистрации", True)
        if c.access == status:
            await answer("Уже " + ("одобрен" if status == "approved" else "отклонён"))
        else:
            c.access, c.access_at, c.access_by = status, utcnow(), staff.id
            await audit(db, tenant.id, staff.id, f"customer.access_{status}", "customer", c.id, {"via": "telegram"})
            await db.commit()
            from app.orders.events import publish

            await publish(tenant.id, c.id, 0, "access", access=status)
            await try_enqueue("notify_access", c.id, status)
            await answer("Одобрено" if status == "approved" else "Отклонено")
    try:
        await tg.call("editMessageReplyMarkup", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                      reply_markup={"inline_keyboard": [[{
                          "text": ("✅ Одобрен" if status == "approved" else "✖️ Отклонён") + f" · {staff.name or staff.email}",
                          "url": base_url() + f"/admin/customers/{cid}"}]]})
    except tg.TelegramError:
        pass


async def _order_action(cq: dict, answer):
    """o:<статус>:<id> — смена статуса; o:cancel?:<id> — запрос подтверждения отмены."""
    parts = (cq.get("data") or "").split(":")
    user_id = str((cq.get("from") or {}).get("id") or "")
    if len(parts) != 3 or not parts[2].isdigit():
        return await answer("Неизвестное действие")
    action, oid = parts[1], int(parts[2])
    msg = cq.get("message") or {}
    if action == "cancel?":
        await answer()
        return await tg.call("editMessageReplyMarkup", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                             reply_markup={"inline_keyboard": [[
                                 {"text": "Да, отменить заказ", "callback_data": f"o:cancelled:{oid}"},
                                 {"text": "Нет", "callback_data": f"o:back:{oid}"}]]})
    async with SessionLocal() as db:
        o = (await db.execute(select(Order).where(Order.id == oid).with_for_update())).scalar_one_or_none()
        if not o:
            return await answer("Заказ не найден", True)
        tenant = await db.get(Tenant, o.tenant_id)
        is_mgr, staff = await _staff_ctx(db, tenant, user_id)
        if not is_mgr or (staff and not team.can_see_order(staff, o)):
            return await answer("Нет доступа к этому заказу", True)
        if action == "back":
            ctx = await ns._context(db, oid)
            await answer()
            return await tg.call("editMessageReplyMarkup", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                                 reply_markup=ns.order_buttons(ctx[0]))
        if action not in ORDER_STATUSES:
            return await answer("Неизвестное действие")
        if o.status == action:
            return await answer(f"Заказ уже «{ORDER_STATUSES[action]}»")
        try:
            await orders.set_status(db, o, action, staff=staff, source="telegram",
                                    comment=None if staff else f"Telegram ID {user_id}")
        except HTTPException as e:
            await db.rollback()
            return await answer(str(e.detail), True)
        await audit(db, tenant.id, staff.id if staff else None, "order.status", "order", o.id,
                    {"to": action, "via": "telegram", "tg": user_id})
        await db.commit()
        number = o.number
    await answer(f"Заказ №{number}: {ORDER_STATUSES[action]}")
    await try_enqueue("notify_order", oid, "status")


# ---------------- Инлайн-поиск ----------------

async def on_inline(iq: dict):
    q = (iq.get("query") or "").strip()
    results = []
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        rows, _ = await search(db, tenant, q, 20)
        show = await prices_open(db, tenant, (iq.get("from") or {}).get("id"))
        from app.customers import access as _access

        personal = bool(tenant and _access.settings_of(tenant)["approval"])  # кэш Telegram — свой у каждого
    v = modules.vocab(tenant)
    for p, pi in rows:
        desc = price_desc(pi, v) if show else HIDDEN_PRICE
        img = p.images[0] if p.images else None
        thumb = media_url((img.variants or {}).get("thumb") or img.storage_key) if img else None
        if thumb and thumb.startswith("/"):
            thumb = base_url() + thumb
        r = {"type": "article", "id": str(p.id), "title": p.title, "description": desc,
             "input_message_content": {"message_text": f"<b>{esc(p.title)}</b>\n{esc(desc)}", "parse_mode": "HTML"},
             "reply_markup": {"inline_keyboard": [[{"text": "Открыть прайс", "url": base_url() + f"/catalog?q={urlquote(p.title[:40])}"}]]}}
        if thumb and thumb.startswith("https://") and not thumb.endswith(".svg"):
            r["thumbnail_url"] = thumb
        results.append(r)
    await tg.call("answerInlineQuery", inline_query_id=iq["id"], results=results, cache_time=60, is_personal=personal,
                  button={"text": "Открыть весь прайс", "web_app": webapp("/")})


# ---------------- Рассылка о новом поступлении ----------------

async def broadcast_price(db: AsyncSession, version_id: int) -> dict:
    """Подписчикам — сообщение о новом прайсе. Защита от дублей: одна запись журнала на версию и чат."""
    import asyncio

    v = await db.get(PriceVersion, version_id)
    if not v or v.status != "published":
        return {"sent": 0}
    tenant = await db.get(Tenant, v.tenant_id)
    if not (tenant.settings or {}).get("price_broadcast", True):
        return {"sent": 0}
    from app.core import integrations

    cfg = await integrations.get()
    provs = [p for p, on in (("telegram", cfg.telegram), ("max", bool(cfg.max_token))) if on]
    # Сотрудник, выключивший у себя «Рассылка о новом прайсе», не получает и клиентскую рассылку
    staff_all = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars().all()
    muted = [st.customer_id for st in staff_all if st.customer_id and not team.wants(st, "price")]
    conds = [AuthIdentity.tenant_id == tenant.id, AuthIdentity.provider.in_(provs),
             AuthIdentity.data["subscribed"].astext == "true"]
    if muted:
        conds.append(AuthIdentity.customer_id.not_in(muted))
    subs = (await db.execute(select(AuthIdentity.provider, AuthIdentity.provider_uid).where(*conds))).all()
    count = (await db.execute(select(func.count()).select_from(PriceItem).where(PriceItem.version_id == v.id))).scalar()
    st = v.stats or {}
    extra = "".join(f", {w} — {st[k]}" for k, w in (("new", "новинок"), ("cheaper", "подешевело"), ("back", "снова в продаже"))
                    if st.get(k))
    arrival = v.published_at.astimezone(TZ).date() if v.published_at else v.price_date
    text = RT(tenant, "price.new", date=_date(arrival), count=count, new=extra)
    kb = {"inline_keyboard": [[{"text": RT(tenant, "price.btn"), "web_app": webapp("/catalog?sort=new")}],
                              [{"text": RT(tenant, "price.btn_unsub"), "callback_data": "c:sub"}]]}
    sent = failed = 0
    for prov, chat in subs:
        mx = prov == "max"
        key = f"t{tenant.id}:price:{v.id}:{'mx' if mx else ''}{chat}"
        entry = await ns._claim(db, tenant.id, key, chat, "price_broadcast", v.id, channel=prov)
        if not entry:
            continue
        try:
            for _ in range(3):
                await ns._send(db, entry, text, kb, bot="max" if mx else "client")
                wait = getattr(entry, "_retry_after", 0)
                if entry.status == "sent" or not wait:
                    break
                # 429 Too Many Requests: Telegram сказал, сколько ждать, — ждём и шлём этому же подписчику снова,
                # иначе все следующие сообщения рассылки тоже получили бы 429 и потерялись
                log.info("рассылка прайса %s: Telegram просит паузу %s с", v.id, wait)
                await asyncio.sleep(min(wait, 120) + 1)
                entry = await ns._claim(db, tenant.id, key, chat, "price_broadcast", v.id, channel=prov)
                if not entry:
                    break
            sent += bool(entry and entry.status == "sent")
            failed += bool(entry and entry.status != "sent")
        except Exception:  # noqa: BLE001
            failed += 1
        await asyncio.sleep(0.05)  # ~20 сообщений в секунду — в пределах лимитов Telegram
    log.info("рассылка прайса %s: отправлено %s, ошибок %s", v.id, sent, failed)
    return {"sent": sent, "failed": failed}


# ---------------- Маршрутизация update ----------------

async def handle(update: dict):
    if tg.current_bot.get() == "staff":
        return await handle_staff(update)
    if "callback_query" in update:
        return await on_callback(update["callback_query"])
    if "inline_query" in update:
        return await on_inline(update["inline_query"])
    m = update.get("message") or {}
    chat = m.get("chat") or {}
    user = m.get("from") or {}
    if chat.get("type") != "private" or not user.get("id") or user.get("is_bot"):
        return
    cid = chat["id"]
    text = (m.get("text") or "").strip()
    if m.get("contact"):
        return await save_phone(cid, user, m["contact"])
    if text.startswith("/"):
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "/start" and arg.strip().startswith(("link_", "login_")) and _prov() == "telegram":
            # только Telegram: сотрудник привязан по Telegram ID, у MAX номера пользователей — другие
            return await staff_deeplink(cid, user, arg.strip())
        if cmd == "/start" and arg.strip().startswith("in_"):
            return await client_login_prompt(cid, arg.strip()[3:])
        if cmd == "/start":
            return await cmd_start(cid, user, arg.strip())
        if cmd == "/id":
            return await tg.call("sendMessage", chat_id=cid, parse_mode="HTML",
                                 text=f"Ваш {'MAX' if _prov() == 'max' else 'Telegram'} ID: <code>{cid}</code>")
        if cmd == "/orders":
            return await cmd_orders(cid, user)
        if cmd == "/novinki":
            return await cmd_novinki(cid)
        if cmd == "/manager":
            return await start_talk(cid)
        if cmd == "/subscribe":
            on = await toggle_sub(cid, user)
            return await tg.call("sendMessage", chat_id=cid,
                                 parse_mode="HTML", text=await T("reply.sub_on" if on else "reply.sub_off"))
        if cmd == "/new":
            return await _manager_list(cid, user, ["new"], "Новые заказы")
        if cmd == "/work":
            return await _manager_list(cid, user, list(orders.ACTIVE - {"new"}), "В работе")
        if cmd == "/today":
            return await cmd_today(cid, user)
        return await cmd_start(cid, user, "")
    if text == B_CANCEL:
        return await tg.call("sendMessage", chat_id=cid, text="Хорошо 👌", reply_markup=NO_KB)
    if text == B_PRICE:  # кнопки старой клавиатуры — на случай, если она ещё осталась у клиента
        return await tg.call("sendMessage", chat_id=cid, text="Актуальный прайс с фото и ценами:",
                             reply_markup={"inline_keyboard": [[{"text": await T("menu.open_price"), "web_app": webapp("/")}]]})
    if text == B_NEW:
        return await cmd_novinki(cid)
    if text == B_ORDERS:
        return await cmd_orders(cid, user)
    if text == B_MGR:
        return await start_talk(cid)
    if text == B_SUB:
        on = await toggle_sub(cid, user)
        return await tg.call("sendMessage", chat_id=cid,
                             parse_mode="HTML", text=await T("reply.sub_on" if on else "reply.sub_off"))
    r = get_redis()
    reply_to = (m.get("reply_to_message") or {}).get("message_id")
    if reply_to:  # менеджер отвечает на пересланное сообщение клиента
        target = await r.get(reply_key("client", cid, reply_to))
        if target:
            return await manager_to_client(m, user, target)
        thr = await r.get(thread_key(cid, reply_to))
        if thr:  # клиент ответил на уведомление по заказу (или из общего чата) — в ту же ветку
            return await client_to_manager(m, user, None, thread=thr)
    talk = await r.get(talk_key(cid))
    if talk is not None or not text:  # режим переписки, а фото/файлы без текста — всегда вопрос менеджеру
        return await client_to_manager(m, user, int(talk) if talk and talk.isdigit() and talk != "0" else None)
    return await cmd_search(cid, text)


# ---------------- Бот сотрудников ----------------

def staff_menu_kb(staff: StaffUser | None) -> dict:
    kb = []
    if staff is None or team.has(staff, "orders"):
        kb += [[{"text": "🆕 Новые заказы", "callback_data": "m:list:new"}, {"text": "⚙️ В работе", "callback_data": "m:list:work"}],
               [{"text": "📊 Сводка за сегодня", "callback_data": "m:today"}]]
    kb.append([{"text": "🖥 Открыть админку", "web_app": webapp("/admin/login?tg=1")}])
    return {"inline_keyboard": kb}


async def staff_by_tg(db: AsyncSession, tenant: Tenant, user_id) -> StaffUser | None:
    return team.attach(tenant, (await db.execute(select(StaffUser).where(
        StaffUser.tenant_id == tenant.id, StaffUser.telegram_id == int(user_id), StaffUser.is_active))).scalars().first())


async def staff_start(chat_id: int, user: dict):
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        if not tenant:
            return
        me = await staff_by_tg(db, tenant, user["id"])
        is_mgr, _ = await _staff_ctx(db, tenant, str(user["id"]))
    if not me and not is_mgr:
        return await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=(
            f"Это рабочий бот сотрудников «{tenant.name}».\n\n"
            "Чтобы подключить его, войдите в админку на сайте → <b>Настройки → Профиль → «Подключить Telegram»</b> "
            "и нажмите ссылку оттуда.\n\n"
            f"Ваш Telegram ID: <code>{chat_id}</code>"))
    role = team.ROLES.get(me.role, me.role) if me else "получатель уведомлений"
    name = esc((me.name or me.email) if me else (user.get("first_name") or ""))
    lines = [f"<b>{name}</b> · {esc(role)}", ""]
    if not me or team.has(me, "orders"):
        lines += ["Сюда приходят новые заказы и сообщения ваших клиентов.",
                  "Чтобы ответить клиенту — ответьте (Reply) на его сообщение.", ""]
    else:
        lines += ["Сюда приходят отметки по позициям заказов.", ""]
    lines.append("<i>Какие уведомления получать — в админке: Настройки → Профиль.</i>")
    await tg.call("sendMessage", chat_id=chat_id, text="\n".join(lines), parse_mode="HTML", reply_markup=staff_menu_kb(me))


async def client_login_prompt(chat_id: int, code: str):
    """Вход или привязка с сайта: что именно подтверждает человек, где и когда начат вход, и сверка кода —
    три кнопки с кодами, верный показан на сайте (защита от подсунутой ссылки, app.auth.bot_guard)."""
    from app.auth import bot_guard
    from app.auth.router import bot_describe

    d = await bot_describe(code, _prov())
    if not d:
        return await tg.call("sendMessage", chat_id=chat_id, text="Ссылка устарела — обновите страницу входа на сайте.")
    where = "MAX" if _prov() == "max" else "Telegram"
    if d["link"]:
        text = (f"🔗 Привязать этот {where} к аккаунту <b>{esc(d['name'] or 'на сайте')}</b>?\n\n"
                f"После привязки вход через {where} откроет этот аккаунт, заказы и корзина будут общими.")
    else:
        text = f"🔐 Вход на сайт через этот {where}"
    text += "\n\n" + "\n".join(bot_guard.prompt_lines(d.get("device") or "", d.get("ts")))
    if not d.get("pin"):  # вход начат до обновления — без кода сверки его уже не подтвердить
        return await tg.call("sendMessage", chat_id=chat_id, text="Ссылка устарела — обновите страницу входа на сайте.")
    await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=text,
                  reply_markup=bot_guard.pin_keyboard("c:in", code, d["pin"], "c:inno"))


async def client_rate(cq: dict, data: str):
    """Оценка заказа звёздами прямо из сообщения «Заказ завершён»."""
    from fastapi import HTTPException

    from app.orders import events
    from app.orders.feedback import set_rating
    from app.orders.router import notify

    parts = data.split(":")
    user = cq.get("from") or {}
    msg = cq.get("message") or {}
    if len(parts) != 4 or not parts[2].isdigit() or parts[3] not in ("1", "2", "3", "4", "5"):
        return
    oid, n = int(parts[2]), int(parts[3])
    err = None
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        customer = await ns.customer_by_tg(db, tenant.id, str(user.get("id")), _prov()) if tenant else None
        o = (await db.execute(select(Order).where(Order.id == oid).with_for_update())).scalar_one_or_none()
        if not o or not customer or o.customer_id != customer.id:
            err = "Заказ не найден"
        else:
            try:
                await set_rating(db, o, n, None)
                await db.commit()
            except HTTPException as e:
                err = str(e.detail)
    try:
        await tg.call("answerCallbackQuery", callback_query_id=cq["id"], text=(err or "Спасибо за оценку!")[:190])
    except tg.TelegramError:
        pass
    if err:
        return
    await events.publish(o.tenant_id, o.customer_id, o.id, "message")
    await notify(o.id, f"rating:{n}:{int(utcnow().timestamp())}")
    stars = "★" * n + "☆" * (5 - n)
    tail = await T("order.rated_bad" if n <= 3 else "order.rated_good")
    try:
        await tg.call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"], parse_mode="HTML",
                      text=f"Заказ <b>№{o.number}</b> завершён.\nВаша оценка: {stars}\n{tail}",
                      reply_markup={"inline_keyboard": [[{"text": "Открыть заказ", "web_app": {
                          "url": f"{base_url()}/orders/{o.id}"}}]]})
    except tg.TelegramError:
        pass


async def client_login_confirm(cq: dict, data: str):
    """c:in:<код>:<цифры> — нажали код сверки; c:inno:<код> — «Это не я»."""
    from app.auth.router import bot_confirm

    parts = data.split(":")
    ok = parts[1] == "in"
    code = parts[2] if len(parts) > 2 else ""
    pin = parts[3] if ok and len(parts) > 3 else None
    user = cq.get("from") or {}
    msg = cq.get("message") or {}
    res = await bot_confirm(code, _prov(), str(user.get("id")), _profile(user), ok, pin)
    err = res.get("error")
    kb = None
    if err:
        text = err
    elif res.get("denied"):
        text = ("🚫 Вход отменён. Без вашего подтверждения войти в аккаунт нельзя. "
                "Если вы не начинали вход — кто-то пытался войти от вашего имени, ничего делать не нужно.")
    elif res.get("handoff"):
        text = ("🔐 Код верный. Из соображений безопасности вход в этот аккаунт выполнится на том устройстве, "
                "где вы нажмёте кнопку ниже (ссылка одноразовая, действует 5 минут).\n\n"
                "Если вход начинали не вы — просто не нажимайте её.")
        kb = {"inline_keyboard": [[{"text": "Войти на этом устройстве", "url": res["handoff"]}]]}
    else:
        text = "✅ Готово — вернитесь на сайт, вход выполнится сам."
        kb = {"inline_keyboard": [[{"text": "Вернуться на сайт", "url": base_url() + "/profile"}]]}
    try:
        await tg.call("answerCallbackQuery", callback_query_id=cq["id"],
                      text=(err or ("Отменено" if res.get("denied") else "Готово"))[:190])
    except tg.TelegramError:
        pass
    try:
        await tg.call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"], text=text,
                      **({"reply_markup": kb} if kb else {}))
    except tg.TelegramError:
        pass


async def sign_out_all(cq: dict, who: str):
    """«Завершить все сеансы» из сообщения о входе: аккаунт сайта и связанный сотрудник — на всех устройствах."""
    from app.auth import bot_guard
    from app.auth.staff_link import staff_for_customer

    user = cq.get("from") or {}
    msg = cq.get("message") or {}
    uid = str(user.get("id") or "")
    n = 0
    async with SessionLocal() as db:
        tenant = await default_tenant(db)
        if tenant and uid:
            customer = await ns.customer_by_tg(db, tenant.id, uid, _prov())
            staff = await staff_for_customer(db, customer, link=False) if customer else None
            if not staff and _prov() == "telegram" and uid.isdigit():
                staff = await staff_by_tg(db, tenant, uid)
            if who == "staff" and staff and staff.customer_id and not customer:
                customer = await db.get(Customer, staff.customer_id)
            n = await bot_guard.revoke_everything(db, customer, staff)
            await audit(db, tenant.id, staff.id if staff else None, "auth.revoke_all_bot", "customer",
                        customer.id if customer else None, {"sessions": n, "provider": _prov()})
            await db.commit()
    try:
        await tg.call("answerCallbackQuery", callback_query_id=cq["id"], text=f"Завершено сеансов: {n}")
    except tg.TelegramError:
        pass
    try:
        await tg.call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                      text=f"✅ Все сеансы завершены ({n}). Войдите заново на своих устройствах. "
                           "Если вход выполнили не вы — никому не пересылайте ссылки и коды из бота.")
    except tg.TelegramError:
        pass


async def staff_deeplink(chat_id: int, user: dict, payload: str):
    """link_<код> — привязать этот Telegram к сотруднику (код выдала админка);
    login_<код> — подтвердить вход в админку на другом устройстве."""
    r = get_redis()
    kind, _, code = payload.partition("_")
    if kind == "link":
        sid = await r.getdel(f"tg:link:{code}")
        if not sid:
            return await tg.call("sendMessage", chat_id=chat_id,
                                 text="Ссылка устарела. Получите новую в админке: Настройки → Профиль → «Подключить Telegram».")
        async with SessionLocal() as db:
            u = await db.get(StaffUser, int(sid))
            if not u or not u.is_active:
                return
            busy = (await db.execute(select(StaffUser).where(
                StaffUser.tenant_id == u.tenant_id, StaffUser.telegram_id == int(user["id"]), StaffUser.id != u.id,
                StaffUser.is_active))).scalars().first()
            if busy:
                return await tg.call("sendMessage", chat_id=chat_id,
                                     text=f"Этот Telegram уже подключён к сотруднику «{busy.name or busy.email}». "
                                          "Сначала отключите его там.")
            u.telegram_id = int(user["id"])
            await audit(db, u.tenant_id, u.id, "staff.telegram_linked", "staff", u.id, {"via": tg.current_bot.get()})
            await db.commit()
            await r.set(f"tg:linked:{code}", u.id, ex=LINK_TTL)
        await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML",
                      text=f"✅ Telegram подключён к сотруднику <b>{esc(u.name or u.email)}</b>.\n"
                           "Уведомления о заказах будут приходить сюда.")
        return await staff_start(chat_id, user) if tg.current_bot.get() == "staff" else None
    if kind == "login":
        from app.auth import bot_guard
        from app.auth.staff import tg_login_state

        st = tg_login_state(await r.get(f"tg:login:{code}"))
        if not st or st.get("s") != "wait":
            return await tg.call("sendMessage", chat_id=chat_id, text="Ссылка для входа устарела — обновите страницу входа.")
        async with SessionLocal() as db:
            tenant = await default_tenant(db)
            me = await staff_by_tg(db, tenant, user["id"]) if tenant else None
        if not me:
            return await tg.call("sendMessage", chat_id=chat_id,
                                 text="Этот Telegram не подключён ни к одному сотруднику — войти нельзя.")
        text = "\n".join([f"🔐 Вход в управление как <b>{esc(me.name or me.email)}</b>", "",
                          *bot_guard.prompt_lines(st.get("dev") or "", st.get("ts"))])
        return await tg.call("sendMessage", chat_id=chat_id, parse_mode="HTML", text=text,
                             reply_markup=bot_guard.pin_keyboard("s:login", code, st["pin"], "s:notme"))


async def staff_confirm_login(cq: dict, rest: str, answer, ok: bool = True):
    """s:login:<код>:<цифры> — код сверки; s:notme:<код> — «Это не я». На знакомое устройство — вход сразу,
    на новое — кнопка «Открыть управление» с одноразовой ссылкой (вход там, где её нажали)."""
    import json as _json

    from app.auth import bot_guard
    from app.auth.staff import tg_login_state

    r = get_redis()
    user = cq.get("from") or {}
    msg = cq.get("message") or {}
    code, _, pin = rest.partition(":")
    key = f"tg:login:{code[:64]}"
    kb = None

    async def edit(text: str):
        try:
            await tg.call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"], text=text,
                          **({"reply_markup": kb} if kb else {}))
        except tg.TelegramError:
            pass

    if not await r.set(f"{key}:lock", 1, nx=True, ex=10):
        return await answer("Подождите…")
    try:
        st = tg_login_state(await r.get(key))
        async with SessionLocal() as db:
            tenant = await default_tenant(db)
            me = await staff_by_tg(db, tenant, user.get("id") or 0) if tenant else None
            if not st or st.get("s") != "wait" or not me or st.get("t") != tenant.id:
                await answer("Ссылка устарела", True)
                return await edit("Ссылка для входа устарела — обновите страницу входа.")
            if not ok or not bot_guard.pin_ok(st, pin):
                st.update({"s": "no", "why": "notme" if not ok else "pin"})
                await r.set(key, _json.dumps(st), xx=True, keepttl=True)
                await audit(db, tenant.id, me.id, "staff.login_denied" if not ok else "staff.login_bad_pin", "staff", me.id,
                            {"device": st.get("dev")})
                await db.commit()
                await answer("Вход отменён")
                return await edit("🚫 Вход отклонён. Если входили не вы — никому не пересылайте ссылки и коды из бота "
                                  "и сообщите владельцу магазина." if not ok else
                                  "Код не совпал — вход отменён. Если входили вы, начните вход заново и нажмите код с экрана.")
            known = await bot_guard.is_known("s", me.id, st.get("dev_id")) or (
                bool(me.customer_id) and await bot_guard.is_known("c", me.customer_id, st.get("dev_id")))
        st.update({"uid": str(user.get("id")), "bot": tg.current_bot.get() or "staff"})
        if known:
            st.update({"s": "ok", "sid": me.id})
            await r.set(key, _json.dumps(st), xx=True, keepttl=True)
            await answer("Вход подтверждён")
            return await edit("✅ Вход подтверждён — вернитесь на сайт.")
        tok = await bot_guard.handoff_create({"kind": "staff", "t": st["t"], "sid": me.id, "uid": st["uid"], "bot": st["bot"]})
        st["s"] = "away"
        await r.set(key, _json.dumps(st), xx=True, keepttl=True)
        kb = {"inline_keyboard": [[{"text": "Открыть управление", "url": bot_guard.site(f"/admin/login?h={tok}")}]]}
        await answer("Код верный")
        return await edit("🔐 Код верный. На этом устройстве вы ещё не входили в управление, поэтому вход выполнится там, "
                          "где вы нажмёте кнопку ниже (ссылка одноразовая, 5 минут).\n\n"
                          "Если вход начинали не вы — не нажимайте её.")
    finally:
        await r.delete(f"{key}:lock")


async def staff_callback(cq: dict, data: str):
    """Кнопки входа сотрудника (s:…) — в боте сотрудников, а без него — в клиентском боте Telegram."""
    async def answer(text: str = "", alert: bool = False):
        try:
            await tg.call("answerCallbackQuery", callback_query_id=cq["id"], text=text[:190] or None, show_alert=alert)
        except tg.TelegramError:
            pass
    if data.startswith("s:login:"):
        return await staff_confirm_login(cq, data[8:], answer)
    if data.startswith("s:notme:"):
        return await staff_confirm_login(cq, data[8:], answer, ok=False)
    if data == "s:outall":
        return await sign_out_all(cq, "staff")
    if data == "s:no":
        await answer("Отменено")
        msg = cq.get("message") or {}
        try:
            return await tg.call("editMessageText", chat_id=msg["chat"]["id"], message_id=msg["message_id"],
                                 text="Вход отклонён. Если это были не вы — смените пароль и сообщите владельцу.")
        except tg.TelegramError:
            return
    return await answer("Неизвестное действие")


async def handle_staff(update: dict):
    """Бот сотрудников: меню, списки заказов, кнопки статусов, ответы клиентам, привязка и вход."""
    if "callback_query" in update:
        cq = update["callback_query"]
        data = cq.get("data") or ""
        if data.startswith(("m:", "o:", "a:")):
            return await on_callback(cq)

        return await staff_callback(cq, data)
    m = update.get("message") or {}
    chat = m.get("chat") or {}
    user = m.get("from") or {}
    if chat.get("type") != "private" or not user.get("id") or user.get("is_bot"):
        return
    cid = chat["id"]
    text = (m.get("text") or "").strip()
    reply_to = (m.get("reply_to_message") or {}).get("message_id")
    if reply_to:  # ответ клиенту реплаем на его сообщение
        target = await get_redis().get(reply_key("staff", cid, reply_to))
        if target:
            return await manager_to_client(m, user, target)
    if text.startswith("/"):
        cmd, _, arg = text.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd == "/start" and arg.strip().startswith(("link_", "login_")):
            return await staff_deeplink(cid, user, arg.strip())
        if cmd == "/new":
            return await _manager_list(cid, user, ["new"], "Новые заказы")
        if cmd == "/work":
            return await _manager_list(cid, user, list(orders.ACTIVE - {"new"}), "В работе")
        if cmd == "/today":
            return await cmd_today(cid, user)
        if cmd == "/id":
            return await tg.call("sendMessage", chat_id=cid, parse_mode="HTML", text=f"Ваш Telegram ID: <code>{cid}</code>")
        return await staff_start(cid, user)
    if reply_to:
        return await tg.call("sendMessage", chat_id=cid, reply_to_message_id=m["message_id"],
                             text="Не понял, кому ответ: отвечайте (Reply) на сообщение клиента от бота.")
    return await staff_start(cid, user)
