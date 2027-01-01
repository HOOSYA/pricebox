"""Уведомления о заказах в Telegram с журналом и защитой от повторной отправки.

Каждое сообщение получателю имеет dedup_key (заказ + событие + чат) с UNIQUE в notification_log:
повтор задачи (сбой воркера, ретрай) не отправит одно и то же уведомление дважды.
"""
import contextvars
import logging
from datetime import date, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import modules
from app.notify import texts
from app.core import integrations
from app.core.config import settings
from app.core.security import utcnow
from app.models import AuthIdentity, Customer, NotificationLog, Order, OrderStatusHistory, StaffUser, Tenant
from app.models.orders import ORDER_STATUSES
from app.notify import telegram as tg
from app.notify.telegram import esc

log = logging.getLogger("notify")
# Последняя попытка задачи очереди: временный сбой мессенджера больше не повторится — пора писать письмом.
# Вне воркера (тесты, прямой вызов) — True: решение о письме принимается сразу.
LAST_TRY: contextvars.ContextVar[bool] = contextvars.ContextVar("notify_last_try", default=True)
MAX_TEXT = 3900
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
          "ноября", "декабря"]


def money(x) -> str:
    v = float(x)
    s = f"{v:,.2f}".replace(",", " ").replace(".00", "")
    return s.replace(".", ",") + " ₽"


def plural(n: int, one: str, few: str, many: str) -> str:
    m10, m100 = n % 10, n % 100
    if m10 == 1 and m100 != 11:
        return one
    if 2 <= m10 <= 4 and not 12 <= m100 <= 14:
        return few
    return many


def unit_word(price_unit: str, pack_qty: int | None, n: int, v: dict) -> str:
    """Сколько единиц заказа: «3 банча», «2 упаковки», «5 шт.» — слова из словаря (modules.vocab)."""
    if (price_unit != "pack" and price_unit in v["packs"]) or (pack_qty and pack_qty > 1):
        return plural(n, *modules.pack_word(v, price_unit, "forms"))
    return "шт."


def fmt_date(d: date | None) -> str:
    return f"{d.day} {MONTHS[d.month - 1]}" if d else ""


def items_word(n: int) -> str:
    return f"{n} {plural(n, 'позиция', 'позиции', 'позиций')}"


def msg_body(m) -> str:
    """Текст сообщения для уведомления на телефон: как написал человек, фото — словом."""
    t = (m.text or "").strip()
    n = len(m.attachments or [])
    if n:
        t = (t + "\n" if t else "") + ("Фото" if n == 1 else f"Фото: {n}")
    return t


def admin_url(order_id: int) -> str:
    return f"{settings.public_url.rstrip('/')}/admin/orders/{order_id}"


def recipients(tenant: Tenant, staff: list[StaffUser]) -> list[str]:
    out: list[str] = []
    for r in (tenant.settings or {}).get("telegram_recipients") or []:
        cid = r.get("chat_id") if isinstance(r, dict) else r
        if r and str(cid).lstrip("-").isdigit():
            out.append(str(cid))
    for s in staff:
        if s.is_active and s.telegram_id:
            out.append(str(s.telegram_id))
    return list(dict.fromkeys(out))


def order_text(o: Order, tg_user: dict | None, *, v: dict, title: str = "НОВЫЙ ЗАКАЗ") -> str:
    c = o.contact or {}
    if o.kind == "preorder":
        title = title.replace("ЗАКАЗ", "ПРЕДЗАКАЗ")
    head = [f"🧾 <b>{esc(title)} №{o.number}</b>", ""]
    head.append(f"Клиент: {esc(c.get('name') or '—')}")
    if c.get("phone"):
        head.append(f"Телефон: {esc(c['phone'])}")
    if c.get("company"):
        head.append(f"Компания: {esc(c['company'])}")
    if tg_user:
        head.append("Telegram: " + (f"@{esc(tg_user['username'])}" if tg_user.get("username")
                                    else f'<a href="tg://user?id={esc(tg_user["id"])}">написать</a>'))
    if o.desired_date:
        head.append(f"Желаемая дата: {fmt_date(o.desired_date)}")
    if (o.delivery or {}).get("type"):
        from app.orders.delivery import short

        head.append(f"Доставка: {esc(short(o.delivery))}")
        if o.delivery.get("contact_name") or o.delivery.get("contact_phone"):
            head.append("Принимает: " + esc(" ".join(x for x in (o.delivery.get("contact_name"), o.delivery.get("contact_phone")) if x)))
    tail = [""]
    if o.discount_pct:
        tail.append(f"Сумма: {money(o.subtotal if o.subtotal is not None else o.total)} · скидка {float(o.discount_pct):g}%")
    tail.append(f"<b>Итого: {money(o.total)}</b>")
    if o.comment:
        tail += ["", f"Комментарий: {esc(o.comment)}"]
    tail += ["", f"Статус: <b>{ORDER_STATUSES.get(o.status, o.status)}</b>"]

    items = sorted(o.items, key=lambda x: x.id or 0)
    lines = ["", "Состав заказа:"]
    budget = MAX_TEXT - len("\n".join(head + tail)) - 60
    for i, it in enumerate(items, 1):
        if it.product_id is None and not it.image_key and it.price_unit in ("pack", "piece"):  # своя позиция клиента
            word = "упак." if it.price_unit == "pack" else "шт."
        else:
            word = unit_word(it.price_unit, it.pack_qty, it.qty, v)
        price = f" × {money(it.unit_price)}" if it.unit_price else " · цена не указана"
        line = f"{i}. {esc(it.title)} — {it.qty} {word}{price}"
        if budget - len(line) - 1 < 0:
            rest = len(items) - i + 1
            lines.append(f"… и ещё {rest} {plural(rest, 'позиция', 'позиции', 'позиций')} — полный состав в админке")
            break
        budget -= len(line) + 1
        lines.append(line)
    return "\n".join(head + lines + tail)


BUTTON_FLOW: dict[str, list[tuple[str, str]]] = {
    "new": [("✅ Принять заказ", "accepted"), ("⚙️ В обработку", "processing")],
    "accepted": [("⚙️ В обработку", "processing"), ("📦 Собран", "assembled")],
    "processing": [("📦 Собран", "assembled"), ("⏳ Ждёт подтверждения", "awaiting")],
    "awaiting": [("⚙️ В обработку", "processing"), ("📦 Собран", "assembled")],
    "assembled": [("🏁 Завершён", "done")],
}


def order_buttons(o: Order) -> dict:
    """Кнопки ведут заказ по статусам; отмена — с подтверждением."""
    rows = [[{"text": "Открыть заказ", "url": admin_url(o.id)}]]
    act = [{"text": t, "callback_data": f"o:{st}:{o.id}"} for t, st in BUTTON_FLOW.get(o.status, [])]
    if act:
        rows.append(act)
    if o.status not in ("done", "cancelled"):
        rows.append([{"text": "✖️ Отменить", "callback_data": f"o:cancel?:{o.id}"}])
    return {"inline_keyboard": rows}


async def _claim(db: AsyncSession, tenant_id: int, key: str, recipient: str, kind: str, ref_id: int,
                 channel: str = "telegram") -> NotificationLog | None:
    """Занимает запись журнала. None — уже отправлено (или отправляется прямо сейчас)."""
    await db.execute(insert(NotificationLog).values(
        tenant_id=tenant_id, dedup_key=key, channel=channel, recipient=recipient, kind=kind, ref_id=ref_id,
        status="pending", payload={}).on_conflict_do_nothing(index_elements=["dedup_key"]))
    # «sending» дольше 10 минут — отправку оборвали (воркер убит посреди отправки): пробуем снова,
    # иначе уведомление потерялось бы навсегда
    stuck = (NotificationLog.status == "sending") & (NotificationLog.created_at < utcnow() - timedelta(minutes=10))
    row = (await db.execute(update(NotificationLog).where(
        NotificationLog.dedup_key == key, or_(NotificationLog.status.in_(["pending", "failed"]), stuck))
        .values(status="sending").returning(NotificationLog.id))).scalar_one_or_none()
    await db.commit()
    return await db.get(NotificationLog, row) if row else None


async def _send(db: AsyncSession, entry: NotificationLog, text: str, markup: dict | None, bot: str = "client",
                push_text: tuple[str, str] | None = None) -> bool:
    """Отправляет и фиксирует результат. True — нужно повторить позже (временная ошибка).
    bot="staff" — сообщение сотруднику: через бота сотрудников, а если его нет — через клиентского;
    дублируется push на его телефон (приложение) и сайт, если там включены уведомления."""
    if bot == "staff":
        from app.notify import push

        try:
            await push.send_staff(db, entry.recipient, entry.dedup_key, text, push.url_from(markup), push_text,
                                  tenant_id=entry.tenant_id)
        except Exception:  # noqa: BLE001 — push не должен ломать Telegram
            log.exception("push сотруднику %s не отправлен", entry.recipient)
        bot = "staff" if await tg.staff_enabled() else "client"
    elif bot != "max":
        bot = "client"
    from app.core.queue import uninterrupted

    async def run() -> bool:
        try:
            res = await tg.call("sendMessage", bot=bot, chat_id=entry.recipient, text=text, parse_mode="HTML",
                                reply_markup=markup, disable_web_page_preview=True)
            entry.status, entry.sent_at, entry.error = "sent", utcnow(), None
            # каким ботом отправлено — редактировать сообщение потом можно только им же
            entry.payload = {"message_id": res.get("message_id"), "chat_id": entry.recipient, "bot": bot}
            retry = False
        except tg.TelegramError as e:
            entry.status, entry.error = "failed", str(e)[:500]
            retry = e.retry
            entry._retry_after = e.retry_after  # 429: рассылка подождёт столько, сколько просит Telegram
            log.warning("уведомление %s → %s не отправлено: %s", entry.dedup_key, entry.recipient, e)
        except Exception as e:  # noqa: BLE001 — непредвиденная ошибка: не оставлять запись «sending», повторить
            entry.status, entry.error = "failed", f"{type(e).__name__}: {e}"[:500]
            retry = True
            log.exception("уведомление %s → %s: ошибка отправки", entry.dedup_key, entry.recipient)
        await db.commit()
        return retry

    # остановка воркера (деплой) не обрывает отправку посередине: сообщение и отметка «sent» — вместе
    return await uninterrupted(run())


# ---------------- Уведомления клиенту: все его мессенджеры с учётом настроек ----------------

CLIENT_EVENTS = {
    "orders": "Заказы: статус, наличие позиций, претензии",
    "chat": "Сообщения менеджера",
    "price": "Новое поступление — свежий прайс",
}


async def client_targets(db: AsyncSession, customer_id: int, event: str) -> list[dict]:
    """Куда писать клиенту: Telegram и MAX, если подключены, бот не остановлен и событие не выключено
    (профиль → «Уведомления»). price — подписка на рассылку поступлений (та же, что кнопка в боте)."""
    if not customer_id:
        return []
    cfg = await integrations.get()
    rows = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id == customer_id, AuthIdentity.provider.in_(["telegram", "max"]))
        .order_by(AuthIdentity.id))).scalars().all()
    out = []
    for i in rows:
        d = i.data or {}
        if i.provider == "telegram" and (not cfg.telegram or d.get("allows_write_to_pm") is False):
            continue
        if i.provider == "max" and not cfg.max_token:
            continue
        if d.get("blocked"):
            continue
        on = d.get("subscribed", False) if event == "price" else (d.get("notify") or {}).get(event, True)
        if not on:
            continue
        mx = i.provider == "max"
        out.append({"bot": "max" if mx else "client", "id": i.provider_uid, "prov": i.provider,
                    "key": f"mx{i.provider_uid}" if mx else "client"})
    return out


async def opted_out(db: AsyncSession, customer_id: int, event: str) -> bool:
    """Клиент сам выключил это событие в мессенджере (профиль → «Уведомления») — письмом тоже не дублируем."""
    rows = (await db.execute(select(AuthIdentity.data).where(
        AuthIdentity.customer_id == customer_id, AuthIdentity.provider.in_(["telegram", "max"])))).scalars().all()
    return any(((d or {}).get("notify") or {}).get(event) is False for d in rows)


async def client_email(db: AsyncSession, customer_id: int) -> str | None:
    c = await db.get(Customer, customer_id)
    if not c:
        return None
    if c.email:
        return c.email
    return (await db.execute(select(AuthIdentity.provider_uid).where(
        AuthIdentity.customer_id == customer_id, AuthIdentity.provider == "email")
        .order_by(AuthIdentity.id).limit(1))).scalar_one_or_none()


async def _email_fallback(db: AsyncSession, tenant_id: int, customer_id: int, key: str, kind: str, ref_id: int,
                          text: str, url: str | None, push_text: tuple[str, str] | None) -> bool:
    """Письмо клиенту, если важное событие не дошло ни в один мессенджер и ни на одно устройство.
    Журнал (dedup_key …:email) — одно письмо на событие, даже при повторах задачи."""
    from app.customers.access import settings_of
    from app.notify import email_tpl, push

    if not (await integrations.get()).email:
        return False
    tenant = await db.get(Tenant, tenant_id)
    if not tenant or not settings_of(tenant).get("notify_email", True):
        return False
    to = await client_email(db, customer_id)
    if not to:
        return False
    entry = await _claim(db, tenant_id, f"{key}:email", to, kind, ref_id, channel="email")
    if not entry:
        return False
    title, body = push.compose(text, push_text, tenant.title or "")
    subject, plain, page = email_tpl.order_event(tenant, title, body, url)
    from app.core.queue import enqueue

    try:
        await enqueue("send_email", to, subject, plain, page)
        entry.status, entry.sent_at, entry.error = "sent", utcnow(), None
        retry = False
    except Exception as e:  # noqa: BLE001 — очередь недоступна: повторим задачу
        entry.status, entry.error = "failed", f"очередь: {type(e).__name__}"
        retry = True
    await db.commit()
    return retry


# ---------------- Ответ реплаем → нужная ветка чата (app.notify.bot) ----------------

async def remember_thread(entry: NotificationLog, kind: str, ref_id: int, prov: str) -> None:
    """Клиенту ушло уведомление по заказу (или сообщение общего чата): его ответ реплаем на это сообщение в боте
    ляжет в ветку этого заказа (у ИП) / будет вопросом по этому заказу, а не уйдёт в поиск по прайсу."""
    p = getattr(entry, "payload", None) or {}
    if getattr(entry, "status", None) != "sent" or not p.get("message_id") or kind not in ("order_client", "chat_client"):
        return
    from app.core.deps import get_redis
    from app.notify.bot import REPLY_TTL, thread_key

    try:
        await get_redis().set(thread_key(entry.recipient, p["message_id"], prov),
                              f"o{ref_id}" if kind == "order_client" else "c", ex=REPLY_TTL)
    except Exception:  # noqa: BLE001 — без связки ответ просто уйдёт по обычным правилам бота
        log.warning("не запомнена ветка уведомления %s", entry.dedup_key)


async def reply_ref(db: AsyncSession, customer_id: int) -> str | None:
    """Куда уйдёт ответ менеджера реплаем из Telegram: Telegram клиента, а если его нет — MAX."""
    idents = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id == customer_id, AuthIdentity.provider.in_(["telegram", "max"])).order_by(AuthIdentity.id))).scalars().all()
    ident = next((i for i in idents if i.provider == "telegram"), None) or next((i for i in idents if i.provider == "max"), None)
    return (f"max:{ident.provider_uid}" if ident.provider == "max" else ident.provider_uid) if ident else None


async def org_thread_head(db: AsyncSession, o: Order) -> str | None:
    """Подпись ветки заказа ИП для менеджера: «ИП Петров · №17 · Мира»."""
    if not o.org_id:
        return None
    from app.models import CustomerOrg
    from app.notify.bot import thread_label

    org = await db.get(CustomerOrg, o.org_id)
    return await thread_label(db, org, o) if org else None


async def remember_staff_replies(db: AsyncSession, key: str, chats, ref: str | None) -> None:
    """Уведомления менеджерам (dedup_key = «<key>:<чат>») → ответ реплаем на них уходит в ref («<клиент>|<ветка>»)."""
    if not ref:
        return
    from app.core.deps import get_redis
    from app.notify.bot import REPLY_TTL, reply_key

    for chat in chats or []:
        e = (await db.execute(select(NotificationLog).where(NotificationLog.dedup_key == f"{key}:{chat}"))).scalar_one_or_none()
        p = (e.payload or {}) if e else {}
        if e and e.status == "sent" and p.get("message_id"):
            await get_redis().set(reply_key(p.get("bot") or "client", chat, p["message_id"]), ref, ex=REPLY_TTL)


async def send_client(db: AsyncSession, tenant_id: int, targets: list[dict], key: str, kind: str, ref_id: int,
                      text: str, markup: dict | None, customer_id: int | None = None,
                      push_text: tuple[str, str] | None = None, event: str | None = "orders") -> bool:
    """Отправить клиенту во все мессенджеры и push на его устройства (приложение, сайт).
    key — основа ключа защиты от повторов (+ мессенджер); push_text — (заголовок, текст) для телефона.
    event — какое это событие для клиента (orders | chat): если ни мессенджер, ни push не доставили, а клиент
    сам его не выключал, — письмо на почту (None — без письма)."""
    retry = False
    delivered = pending = False
    for t in targets:
        entry = await _claim(db, tenant_id, f"{key}:{t['key']}", t["id"], kind, ref_id,
                             channel="max" if t["prov"] == "max" else "telegram")
        if not entry:  # уже отправлено раньше (повтор задачи)
            delivered = True
            continue
        r = await _send(db, entry, text, markup, bot=t["bot"])
        await remember_thread(entry, kind, ref_id, t["prov"])
        retry |= r
        delivered |= entry.status == "sent"
        pending |= r
    if customer_id:
        from app.notify import push

        try:
            delivered |= await push.send_customer(db, tenant_id, customer_id, key, text, push.url_from(markup), push_text) > 0
        except Exception:  # noqa: BLE001 — push не должен ломать уведомления в мессенджеры
            log.exception("push клиенту %s не отправлен", customer_id)
        # Важное событие не дошло никуда (нет мессенджеров, бот остановлен, нет push) — пишем на почту.
        # Пока мессенджер сбоит временно и задача ещё повторится — ждём, чтобы не дублировать.
        if event and not delivered and (not pending or LAST_TRY.get()) and not await opted_out(db, customer_id, event):
            from app.notify import push

            try:
                retry |= await _email_fallback(db, tenant_id, customer_id, key, kind, ref_id, text,
                                               push.url_from(markup), push_text)
            except Exception:  # noqa: BLE001
                log.exception("письмо клиенту %s не поставлено", customer_id)
    return retry


async def _staff_more(db: AsyncSession, tenant: Tenant, staff: list[StaffUser], manager_id: int | None, event: str,
                      tg_chats: list[str], base_key: str, kind: str, ref_id: int, text: str, markup: dict | None,
                      push_text: tuple[str, str] | None, *, email: bool = False, throttle: str | None = None,
                      tag: str | None = None, people: list[StaffUser] | None = None) -> bool:
    """Сотрудникам без Telegram (или если Telegram не дошёл) — push на устройства и, для важного, письмо.
    Получатели — по тем же правилам, что в Telegram (app.notify.staff_notify)."""
    from app.notify import staff_notify
    from app.orders.team import order_staff

    if people is None:
        people = order_staff(tenant, staff, manager_id, event)
    return await staff_notify.fanout(db, tenant, people, tg_chats, base_key, kind, ref_id, text, markup, push_text,
                                     email=email, throttle=throttle, tag=tag)


async def _context(db: AsyncSession, order_id: int):
    o = await db.get(Order, order_id)
    if not o:
        return None
    tenant = await db.get(Tenant, o.tenant_id)
    if not tenant:  # магазин удалён, пока задача ждала в очереди
        return None
    staff = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars())
    ident = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id == o.customer_id, AuthIdentity.provider == "telegram"))).scalars().first()
    tg_user = {"id": ident.provider_uid, "username": (ident.data or {}).get("username"),
               "can_write": (ident.data or {}).get("allows_write_to_pm")} if ident else None
    return o, tenant, staff, tg_user


async def refresh_messages(db: AsyncSession, o: Order, tg_user: dict | None) -> None:
    """Обновляет уже отправленные менеджерам карточки заказа: статус и набор кнопок."""
    logs = (await db.execute(select(NotificationLog).where(
        NotificationLog.tenant_id == o.tenant_id, NotificationLog.ref_id == o.id, NotificationLog.status == "sent",
        NotificationLog.kind.in_(["order_new", "order_resend"])))).scalars().all()
    text, markup = order_text(o, tg_user, v=modules.vocab(await db.get(Tenant, o.tenant_id))), order_buttons(o)
    for n in logs:
        mid = (n.payload or {}).get("message_id")
        if not mid:
            continue
        try:
            await tg.call("editMessageText", bot=(n.payload or {}).get("bot") or "client",
                          chat_id=n.recipient, message_id=mid, text=text, parse_mode="HTML",
                          reply_markup=markup, disable_web_page_preview=True)
        except tg.TelegramError as e:
            if "not modified" not in str(e):
                log.info("не удалось обновить сообщение %s: %s", mid, e)


STATUS_PUSH = {
    "accepted": ("Заказ №{n} принят", "Сумма {total}. Менеджер свяжется, если что-то изменится."),
    "awaiting": ("Заказ №{n} ждёт подтверждения", "Менеджер свяжется с вами, чтобы согласовать детали."),
    "assembled": ("Заказ №{n} собран", "Сумма {total}."),
    "done": ("Заказ №{n} завершён", "Спасибо за заказ!"),
    "cancelled": ("Заказ №{n} отменён", "Если это ошибка, напишите менеджеру в чат."),
}


def status_push(o: Order, status: str, rate: bool, mgr: StaffUser | None) -> tuple[str, str]:
    """Короткое уведомление клиенту на телефон о смене статуса (текст в мессенджерах компания правит сама)."""
    title, body = STATUS_PUSH.get(status, ("Заказ №{n}: " + ORDER_STATUSES.get(status, status).lower(), ""))
    if status == "done" and rate:
        body = "Спасибо! Оцените заказ — это помогает нам работать лучше."
    if status == "accepted" and mgr and (mgr.name or "").strip():
        body = f"Сумма {{total}}. Ваш менеджер — {mgr.name.strip()}."
    return title.format(n=o.number), body.format(total=money(o.total))


async def notify_order(db: AsyncSession, order_id: int, kind: str) -> bool:
    """kind: new | status | resend:<метка>. Возвращает True, если есть временные сбои (повторить задачу)."""
    ctx = await _context(db, order_id)
    if not ctx:
        return False
    o, tenant, staff, tg_user = ctx
    if kind in ("new", "status"):  # статус мог смениться из админки, бота или клиентом — обновим открытые страницы
        from app.orders.events import publish

        await publish(o.tenant_id, o.customer_id, o.id, kind)
    if kind.startswith(("item:", "decision:", "chat:", "claim:", "rating:", "wh:", "claimres:", "cedit:", "creq:", "cres:", "added:")):
        return await notify_work(db, ctx, kind)
    retry = False
    from app.orders.team import order_recipients

    # Только закреплённому менеджеру; клиент без менеджера — старшим менеджерам и общим чатам.
    # Без Telegram менеджерам не пишем, но клиент всё равно получит MAX, push и (если больше некуда) письмо.
    managers = order_recipients(tenant, staff, o.manager_id, "order_status" if kind == "status" else "order_new") \
        if await tg.enabled() else []
    if not managers:
        log.info("нет получателей Telegram у организации %s (заказ №%s)", tenant.slug, o.number)

    if kind == "new" or kind.startswith("resend"):
        log_kind = "order_new" if kind == "new" else "order_resend"
        title = "НОВЫЙ ЗАКАЗ" if kind == "new" else "ЗАКАЗ (повторно)"
        text = order_text(o, tg_user, v=modules.vocab(tenant), title=title)
        what = "предзаказ" if o.kind == "preorder" else "заказ"
        p_title = (f"Новый {what} №{o.number}" if kind == "new" else f"{what.capitalize()} №{o.number}, повторно")
        p_body = " · ".join(x for x in ((o.contact or {}).get("name"), money(o.total), items_word(len(o.items)),
                                        f"на {fmt_date(o.desired_date)}" if o.desired_date else None) if x)
        for chat in managers:
            entry = await _claim(db, tenant.id, f"t{tenant.id}:order:{o.id}:{kind}:{chat}", chat, log_kind, o.id)
            if entry:
                retry |= await _send(db, entry, text, order_buttons(o), bot="staff", push_text=(p_title, p_body))
        retry |= await _staff_more(db, tenant, staff, o.manager_id, "order_new", managers,
                                   f"t{tenant.id}:order:{o.id}:{kind}", log_kind, o.id, text, order_buttons(o),
                                   (p_title, p_body), email=kind == "new", throttle=f"order:{o.id}")
        if kind == "new":
            what = "Предзаказ" if o.kind == "preorder" else "Заказ"
            author = (o.contact or {}).get("name") or "Клиент"
            place = ", ".join(x for x in ((o.delivery or {}).get("title"), (o.delivery or {}).get("address")) if x)
            kb = {"inline_keyboard": [[{"text": "Мои заказы",
                                        "web_app": {"url": f"{settings.public_url.rstrip('/')}/orders/{o.id}"}}]]}
            for cid in await client_audience(db, o):
                key = f"t{tenant.id}:order:{o.id}:new" + ("" if cid == o.customer_id else f":c{cid}")
                if cid == o.customer_id:
                    msg = (f"Спасибо! {what} <b>№{o.number}</b> на {money(o.total)} отправлен менеджеру.\n"
                           "Менеджер проверит наличие и свяжется с вами для подтверждения.")
                    push_text = (f"{what} №{o.number} отправлен", f"{money(o.total)}. Менеджер проверит наличие "
                                 "и свяжется с вами для подтверждения.")
                else:  # ИП: владелец и «все адреса» — заказ оформил другой человек на адресе
                    msg = (f"{esc(author)} оформил(а) {what.lower()} <b>№{o.number}</b>"
                           + (f" на {esc(place)}" if place else "") + ".")
                    push_text = (f"{author} оформил(а) {what.lower()} №{o.number}",
                                 f"на {place}" if place else "")
                targets = await client_targets(db, cid, "orders")
                retry |= await send_client(db, tenant.id, targets, key, "order_client", o.id, msg, kb,
                                           customer_id=cid, push_text=push_text)
        return retry

    if kind == "status":
        h = (await db.execute(select(OrderStatusHistory).where(
            OrderStatusHistory.order_id == o.id, OrderStatusHistory.from_status.is_not(None),
            OrderStatusHistory.from_status != OrderStatusHistory.to_status)
            .order_by(OrderStatusHistory.id.desc()).limit(1))).scalar_one_or_none()
        if not h:
            return False
        await refresh_messages(db, o, tg_user)
        who = next((s.name or s.email for s in staff if s.id == h.staff_user_id), None)
        if h.source == "customer":
            who = "клиент"
        text = (f"Заказ <b>№{o.number}</b> ({esc((o.contact or {}).get('name') or '')}): "
                f"{ORDER_STATUSES.get(h.from_status, h.from_status)} → <b>{ORDER_STATUSES.get(h.to_status, h.to_status)}</b>"
                + (f"\nИзменил: {esc(who)}" if who else "")
                + (f"\n{esc(h.comment)}" if h.comment else ""))
        markup = {"inline_keyboard": [[{"text": "Открыть заказ", "url": admin_url(o.id)}]]}
        p_staff = (f"Заказ №{o.number}: {ORDER_STATUSES.get(h.to_status, h.to_status).lower()}",
                   " · ".join(x for x in ((o.contact or {}).get("name"), f"изменил {who}" if who else None, h.comment) if x))
        for chat in managers:
            entry = await _claim(db, tenant.id, f"t{tenant.id}:order:{o.id}:status:{h.id}:{chat}", chat, "order_status", o.id)
            if entry:
                retry |= await _send(db, entry, text, markup, bot="staff", push_text=p_staff)
        retry |= await _staff_more(db, tenant, staff, o.manager_id, "order_status", managers,
                                   f"t{tenant.id}:order:{o.id}:status:{h.id}", "order_status", o.id, text, markup, p_staff)
        # Клиенту — только значимые для него статусы; в ИП — всем, кто видит адрес заказа
        relevant = h.source != "customer" and h.to_status in ("accepted", "assembled", "done", "cancelled", "awaiting")
        if relevant:
            kb = None
            if h.to_status == "done" and not o.rating and modules.enabled(tenant, "feedback"):  # сразу просим оценку — одним нажатием в боте
                kb = {"inline_keyboard": [[{"text": "★" * n, "callback_data": f"c:rate:{o.id}:{n}"} for n in (1, 2, 3)],
                                          [{"text": "★" * n, "callback_data": f"c:rate:{o.id}:{n}"} for n in (4, 5)]]}
            mgr = await db.get(StaffUser, o.manager_id) if o.manager_id else None
            ov = {"number": o.number, "total": esc(money(o.total)), "manager": esc((mgr.name or "").strip() if mgr else "")}
            if kb:
                text_c = texts.render(tenant, "order.done_rate", **ov)
            else:
                text_c = texts.render(tenant, f"order.{h.to_status}", **ov)
            open_kb = {"inline_keyboard": [[{"text": "Открыть заказ", "web_app": {
                "url": f"{settings.public_url.rstrip('/')}/orders/{o.id}"}}]]}
            for cid in await client_audience(db, o):
                author = cid == o.customer_id
                # Оценку ставит только тот, кто оформил заказ — остальным людям ИП без просьбы оценить
                rate = bool(kb) and author
                key = f"t{tenant.id}:order:{o.id}:status:{h.id}" + ("" if author else f":c{cid}")
                text_x = text_c if author or not kb else texts.render(tenant, "order.done", **ov)
                targets = await client_targets(db, cid, "orders")
                retry |= await send_client(db, tenant.id, targets, key, "order_client", o.id, text_x,
                                           kb if rate else open_kb, customer_id=cid,
                                           push_text=status_push(o, h.to_status, rate, mgr))
        return retry
    return False


async def customer_by_tg(db: AsyncSession, tenant_id: int, tg_id: str, provider: str = "telegram") -> Customer | None:
    ident = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.tenant_id == tenant_id, AuthIdentity.provider == provider,
        AuthIdentity.provider_uid == tg_id))).scalar_one_or_none()
    return await db.get(Customer, ident.customer_id) if ident else None


async def notify_work(db: AsyncSession, ctx, kind: str) -> bool:
    """Позиции и чат заказа: item:<id>:<статус>:<метка> | decision:<id>:yes|no | chat:<id сообщения>."""
    from app.models import OrderItem, OrderMessage
    from app.models.orders import ITEM_STATUSES
    from app.orders import service as orders_service
    from app.orders.team import order_recipients

    o, tenant, staff, tg_user = ctx
    tg_on = await tg.enabled()  # без Telegram сотрудникам не пишем; клиенту — MAX, push, письмо
    base = settings.public_url.rstrip("/")
    client_kb = {"inline_keyboard": [[{"text": "Открыть заказ", "web_app": {"url": f"{base}/orders/{o.id}"}}]]}
    staff_kb = {"inline_keyboard": [[{"text": "Открыть заказ", "url": admin_url(o.id)}]]}
    who = esc((o.contact or {}).get("name") or "клиент")
    retry = False

    name_raw = (o.contact or {}).get("name") or "Клиент"

    async def to_client(text: str, event: str = "orders", push_text: tuple[str, str] | None = None,
                        audience: bool = False) -> None:
        """Клиенту — во все его мессенджеры (Telegram, MAX) с учётом его настроек уведомлений.
        audience — заказ ИП: ещё владельцу, «всем адресам» и людям этого адреса (каждому по своим настройкам)."""
        nonlocal retry
        for cid in await client_audience(db, o) if audience else [o.customer_id]:
            key = f"t{tenant.id}:order:{o.id}:{kind}" + ("" if cid == o.customer_id else f":c{cid}")
            targets = await client_targets(db, cid, event)
            retry |= await send_client(db, tenant.id, targets, key, "order_client", o.id,
                                       text, client_kb, customer_id=cid, push_text=push_text, event=event)

    async def send(chats, text, kb, tag, push_text: tuple[str, str] | None = None, event: str | None = None,
                   email: bool = False, people: list | None = None):
        """event — по каким правилам выбраны chats: тем же сотрудникам без Telegram — push (и письмо, если email)."""
        nonlocal retry
        if tg_on:
            for chat in chats:
                entry = await _claim(db, tenant.id, f"t{tenant.id}:order:{o.id}:{kind}:{chat}", chat, f"order_{tag}", o.id)
                if entry:
                    retry |= await _send(db, entry, text, kb, bot="client" if tag == "client" else "staff", push_text=push_text)
        if event or people is not None:
            retry |= await _staff_more(db, tenant, staff, o.manager_id, event or "", chats if tg_on else [],
                                       f"t{tenant.id}:order:{o.id}:{kind}", f"order_{tag}", o.id, text, kb, push_text,
                                       email=email, throttle=f"order:{o.id}", people=people)

    if kind.startswith(("chat:", "claim:")):
        m = await db.get(OrderMessage, int(kind.split(":")[1]))
        if not m or m.order_id != o.id:
            return False
        photos = len(m.attachments or [])
        body = esc(m.text) + (f"\n📷 Фото: {photos}" if photos else "")
        if m.org_id and m.author == "customer" and m.customer_id != o.customer_id:  # в ветку написал другой человек ИП
            writer = await db.get(Customer, m.customer_id)
            who = esc((writer.name if writer else "") or "клиент")
            name_raw = (writer.name if writer else "") or name_raw
        if kind.startswith("claim:"):
            # Претензия — закреплённому менеджеру и старшим: её нельзя пропустить
            chats = set(order_recipients(tenant, staff, o.manager_id, "order_chat"))
            chats |= set(order_recipients(tenant, staff, None, "order_chat"))
            from app.orders.team import order_staff

            people = {x.id: x for x in order_staff(tenant, staff, o.manager_id, "order_chat")
                      + order_staff(tenant, staff, None, "order_chat")}
            await send(sorted(chats), f"🚨 <b>Претензия по заказу №{o.number}</b> · {who}\n\n{body}", staff_kb, "claim",
                       (f"Претензия по заказу №{o.number}", f"{name_raw}: {msg_body(m)}"), email=True,
                       people=list(people.values()))
            await to_client(f"Претензия по заказу <b>№{o.number}</b> передана менеджеру. Ответ придёт в чат заказа.",
                            push_text=(f"Претензия по заказу №{o.number} передана", "Ответ менеджера придёт в чат заказа."),
                            audience=True)
        elif m.author == "customer":
            chats = order_recipients(tenant, staff, o.manager_id, "order_chat")
            # ИП: видно, какая ветка; ответ реплаем из Telegram — в эту же ветку
            head = await org_thread_head(db, o) if m.org_id else None
            ref = await reply_ref(db, m.customer_id) if head else None
            hint = "\n\n<i>Ответьте на это сообщение (Reply) — ответ уйдёт в эту ветку.</i>" if ref else ""
            await send(chats, (f"💬 <b>{esc(head)}</b> · {who}" if head else f"💬 <b>Заказ №{o.number}</b> · {who}")
                       + f"\n\n{body}{hint}", staff_kb, "chat",
                       (f"{name_raw} · заказ №{o.number}", msg_body(m)), "order_chat", email=True)
            if ref and tg_on:
                await remember_staff_replies(db, f"t{tenant.id}:order:{o.id}:{kind}", chats, f"{ref}|o{o.id}")
        elif m.author == "staff":
            name = next((s.name for s in staff if s.id == m.staff_user_id and s.name), "Менеджер")
            await to_client(f"💬 <b>{esc(name)}</b> по заказу №{o.number}:\n\n{body}", "chat",
                            (f"{name} · заказ №{o.number}", msg_body(m)), audience=True)
        return retry

    if kind.startswith("claimres:"):
        # Претензию рассмотрели — клиенту обязательно (ответ менеджера — в чате заказа)
        if o.claim_status != "resolved":
            return False
        await to_client(f"Претензия по заказу <b>№{o.number}</b> рассмотрена. Подробности — в чате заказа.",
                        push_text=(f"Претензия по заказу №{o.number} рассмотрена", "Ответ менеджера — в чате заказа."),
                        audience=True)
        return retry

    if kind.startswith("wh:"):
        # Склад — только менеджеру заказа (без менеджера — старшим); клиенту ничего: сначала решает менеджер
        chats = order_recipients(tenant, staff, o.manager_id, "order_chat")
        if kind.startswith("wh:done:"):
            marks = sum(1 for it in o.items if it.wh_mark)
            text = (f"📦 <b>Заказ №{o.number} собран на складе</b> · {who}\n"
                    + (f"Отметок склада: {marks} — проверьте и подтвердите «Собран»." if marks else "Подтвердите «Собран» — тогда клиент увидит."))
            await send(chats, text, staff_kb, "wh", (f"Заказ №{o.number} собран на складе",
                       f"{name_raw}. " + (f"Отметок склада: {marks}, проверьте и подтвердите «Собран»." if marks
                                          else "Подтвердите «Собран», тогда клиент увидит.")), "order_chat")
        elif kind.startswith("wh:mark:"):
            it = await db.get(OrderItem, int(kind.split(":")[2]))
            if not it or it.order_id != o.id or not it.wh_mark:
                return False
            from app.models.orders import WH_MARKS
            what = WH_MARKS.get(it.wh_mark, it.wh_mark)
            extra = f" ({it.wh_qty} из {it.qty} уп.)" if it.wh_mark == "short" else ""
            text = (f"⚠️ <b>Склад, заказ №{o.number}</b> · {who}\n«{esc(it.title)}»: {what.lower()}{extra}"
                    + (f"\n{esc(it.wh_note)}" if it.wh_note else "") + "\n\nКлиент пока не видит — решите в заказе.")
            await send(chats, text, staff_kb, "wh", (f"Склад, заказ №{o.number}",
                       f"«{it.title}»: {what.lower()}{extra}" + (f". {it.wh_note}" if it.wh_note else "")), "order_chat")
        return retry

    if kind.startswith("added:"):
        # Клиент дописал корзину в свой «Новый» заказ — менеджеру заказа (без менеджера — старшим)
        h = await db.get(OrderStatusHistory, int(kind.split(":")[1]))
        if not h or h.order_id != o.id:
            return False
        what = (h.comment or "Клиент дописал позиции").removeprefix("Клиент дописал: ")
        await send(order_recipients(tenant, staff, o.manager_id, "order_new"),
                   f"<b>Заказ №{o.number}</b> · {who}: клиент дописал позиции\n{esc(what)}", staff_kb, "added",
                   (f"Заказ №{o.number}: клиент дописал позиции", f"{name_raw}: {what}"), "order_new")
        return retry

    if kind.startswith("rating:"):
        if not o.rating:
            return False
        stars = "★" * o.rating + "☆" * (5 - o.rating)
        mark = "⚠️ " if o.rating <= 3 else "⭐ "
        text = (f"{mark}<b>Оценка заказа №{o.number}</b> · {who}: {stars}"
                + (f"\n«{esc(o.rating_comment)}»" if o.rating_comment else ""))
        await send(order_recipients(tenant, staff, o.manager_id, "order_chat"), text, staff_kb, "rating",
                   (f"Оценка заказа №{o.number}: {o.rating} из 5",
                    name_raw + (f": «{o.rating_comment}»" if o.rating_comment else "")), "order_chat")
        return retry

    if kind.startswith(("cedit:", "creq:", "cres:")):
        return await _client_edit(db, o, kind, who, name_raw, staff_kb, send, to_client, tenant, staff) or retry

    parts = kind.split(":")
    it = await db.get(OrderItem, int(parts[1])) if parts[1].isdigit() else None
    if not it or it.order_id != o.id:
        return False
    title = esc(it.title)
    if kind.startswith("decision:"):
        text = (f"✅ <b>Заказ №{o.number}</b> · {who}: клиент согласился на замену — «{title}»" if parts[2] == "yes"
                else f"✖️ <b>Заказ №{o.number}</b> · {who}: клиент отказался от замены, позиция «{title}» убрана")
        await send(order_recipients(tenant, staff, o.manager_id, "items"), text, staff_kb, "items",
                   (f"Заказ №{o.number}: " + ("замену приняли" if parts[2] == "yes" else "от замены отказались"),
                    f"{name_raw} · «{it.title}»" + ("" if parts[2] == "yes" else " убрана из заказа")), "items")
        return retry

    status = parts[2]
    if status in ("check", "missing", "quality", "missort"):
        note = f" — {esc(it.status_note)}" if it.status_note else ""
        await send(order_recipients(tenant, staff, o.manager_id, "items"),
                   f"⚠️ <b>Заказ №{o.number}</b> · {who}\n«{title}»: {ITEM_STATUSES[status].lower()}{note}\n"
                   "Предложите клиенту замену или уберите позицию.", staff_kb, "items",
                   (f"Заказ №{o.number}: проблема с позицией", f"«{it.title}»: {ITEM_STATUSES[status].lower()}. "
                    "Предложите замену или уберите позицию."), "items")
        if status != "check" and orders_service.marks_shown(tenant):
            await to_client(f"По заказу <b>№{o.number}</b>: «{title}» — {ITEM_STATUSES[status].lower()}.\n"
                       "Менеджер подберёт замену или уберёт позицию — сумма пересчитается.",
                       push_text=(f"Заказ №{o.number}: изменение по позиции", f"«{it.title}»: {ITEM_STATUSES[status].lower()}. "
                                  "Менеджер подберёт замену или уберёт позицию."))
    elif status == "reduced":  # «взял меньше» — менеджер уменьшил количество до того, что есть
        await to_client(f"По заказу <b>№{o.number}</b>: «{title}» — в наличии {it.qty} уп., количество уменьшено.\n"
                        f"Сумма заказа пересчитана: {money(o.total)}.",
                        push_text=(f"Заказ №{o.number}: изменено количество",
                                   f"«{it.title}»: в наличии {it.qty} уп. Сумма — {money(o.total)}."))
    elif status == "replace":
        r = it.replacement or {}
        await to_client(f"🔁 <b>Заказ №{o.number}</b>: вместо «{title}» предлагаем «{esc(r.get('title') or '')}»"
                   f" — {r.get('qty')} уп. на {money(r.get('line_total') or 0)}.\n"
                   + (f"{esc(r['note'])}\n" if r.get("note") else "") + "Подтвердите или откажитесь в заказе.",
                   push_text=(f"Заказ №{o.number}: предлагаем замену", f"Вместо «{it.title}» — «{r.get('title') or ''}», "
                              f"{r.get('qty')} уп. на {money(r.get('line_total') or 0)}. Подтвердите или откажитесь в заказе."))
    elif status == "removed":
        await to_client(f"По заказу <b>№{o.number}</b>: позиция «{title}» убрана, сумма — {money(o.total)}.",
                        push_text=(f"Заказ №{o.number}: позиция убрана", f"«{it.title}» убрана. Новая сумма — {money(o.total)}."))
    return retry


async def _client_edit(db: AsyncSession, o: Order, kind: str, who: str, name_raw: str, staff_kb: dict, send, to_client,
                       tenant: Tenant, staff: list[StaffUser]) -> bool:
    """Клиент сам изменил заказ (cedit:<история>), попросил изменить (creq:<запрос>:<версия>) или менеджер решил
    по его запросу (cres:<запрос>). Тексты без эмодзи, как у push."""
    from app.models import OrderChangeRequest
    from app.orders import changes
    from app.orders.team import order_recipients

    chats = order_recipients(tenant, staff, o.manager_id, "order_chat")
    if kind.startswith("cedit:"):
        h = await db.get(OrderStatusHistory, int(kind.split(":")[1]))
        if not h or h.order_id != o.id:
            return False
        what = h.comment or "Клиент изменил заказ"
        await send(chats, f"<b>Заказ №{o.number}</b> · {who}\n{esc(what)}", staff_kb, "cedit",
                   (f"Заказ №{o.number}: клиент изменил заказ", f"{name_raw}. {what}"), "order_chat")
        return False
    r = await db.get(OrderChangeRequest, int(kind.split(":")[1]))
    if not r or r.order_id != o.id:
        return False
    lines = "; ".join(changes.request_lines(r.payload or {}))
    if kind.startswith("creq:"):
        if r.status != "pending":
            return False
        await send(chats, f"<b>Заказ №{o.number}</b> · {who}\nКлиент просит: {esc(lines)}\n\nПримените или отклоните в заказе.",
                   staff_kb, "creq", (f"Заказ №{o.number}: клиент просит изменить",
                                      f"{name_raw}: {lines}. Примените или отклоните в заказе."), "order_chat", email=True)
        return False
    if r.status == "pending" or not r.decided_by:  # отозван самим клиентом — ему сообщать не о чем
        return False
    note = f" Комментарий менеджера: {r.comment}" if r.comment else ""
    if r.status == "applied":
        await to_client(f"По заказу <b>№{o.number}</b> изменения внесены: {esc(lines)}.{esc(note)}\nСумма заказа: {money(o.total)}.",
                        push_text=(f"Заказ №{o.number}: изменения внесены", f"{lines}. Сумма {money(o.total)}.{note}"),
                        audience=True)
    else:
        await to_client(f"По заказу <b>№{o.number}</b> менеджер не смог внести изменения: {esc(lines)}.{esc(note)}\n"
                        "Подробности — в чате заказа.",
                        push_text=(f"Заказ №{o.number}: изменения не внесены", (note.strip() or "Подробности в чате заказа.")),
                        audience=True)
    return False


# ---------------- Одобрение регистраций ----------------

def access_buttons(cid: int) -> dict:
    return {"inline_keyboard": [
        [{"text": "✅ Одобрить", "callback_data": f"a:approved:{cid}"}, {"text": "✖️ Отклонить", "callback_data": f"a:rejected:{cid}"}],
        [{"text": "Карточка клиента", "url": f"{settings.public_url.rstrip('/')}/admin/customers/{cid}"}]]}


async def notify_access(db: AsyncSession, customer_id: int, event: str) -> bool:
    """new — сотрудникам с правом «Одобрение регистраций»; approved/rejected — клиенту (Telegram и email)."""
    from app.customers.access import settings_of
    from app.orders import team

    c = await db.get(Customer, customer_id)
    if not c:
        return False
    tenant = await db.get(Tenant, c.tenant_id)
    idents = list((await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == c.id))).scalars())
    tg_ident = next((i for i in idents if i.provider == "telegram"), None)
    retry = False
    if event == "new":
        if c.access != "pending":
            return False
        tg_on = await tg.enabled()
        staff = [team.attach(tenant, s) for s in (await db.execute(select(StaffUser).where(
            StaffUser.tenant_id == tenant.id, StaffUser.is_active))).scalars()]
        people = [s for s in staff if team.has(s, "approve") and team.wants(s, "registration")]
        chats = list(dict.fromkeys(str(s.telegram_id) for s in people if s.telegram_id)) if tg_on else []
        logins = ", ".join(
            (f"Telegram @{(i.data or {}).get('username')}" if i.provider == "telegram" and (i.data or {}).get("username")
             else f"{i.provider}: {i.provider_uid}") for i in idents)
        text = ("🆕 <b>Новая регистрация ждёт одобрения</b>\n\n"
                f"{esc(c.name or 'Без имени')}"
                + (f"\n📱 {esc(c.phone)}" if c.phone else "") + (f"\n✉️ {esc(c.email)}" if c.email else "")
                + (f"\nВход: {esc(logins)}" if logins else "")
                + "\n\nПока не одобрите — клиент видит каталог без цен и не может заказать.")
        for chat in chats:
            entry = await _claim(db, tenant.id, f"t{tenant.id}:access:{c.id}:new:{chat}", chat, "access_new", c.id)
            if entry:
                retry |= await _send(db, entry, text, access_buttons(c.id), bot="staff", push_text=(
                    "Новая регистрация", " · ".join(x for x in (c.name or "Без имени", c.phone, c.company) if x) + ". Ждёт одобрения."))
        retry |= await _staff_more(db, tenant, staff, None, "registration", chats, f"t{tenant.id}:access:{c.id}:new",
                                   "access_new", c.id, text, access_buttons(c.id), (
                                       "Новая регистрация", " · ".join(x for x in (c.name or "Без имени", c.phone, c.company)
                                                                      if x) + ". Ждёт одобрения."),
                                   tag=f"access:{c.id}", people=people)
        return retry

    base = settings.public_url.rstrip("/")
    if event == "approved":
        text = texts.render(tenant, "access.approved", **texts.company_vars(tenant))
    else:
        text = texts.render(tenant, "access.rejected", **texts.company_vars(tenant))
    if tg_ident and await tg.enabled() and (tg_ident.data or {}).get("allows_write_to_pm") is not False:
        entry = await _claim(db, tenant.id, f"t{tenant.id}:access:{c.id}:{event}:{int(c.access_at.timestamp()) if c.access_at else 0}",
                             tg_ident.provider_uid, "access_client", c.id)
        if entry:
            kb = {"inline_keyboard": [[{"text": texts.render(tenant, "menu.catalog"), "web_app": {"url": base + "/catalog"}}]]} \
                if event == "approved" else None
            retry |= await _send(db, entry, text, kb)
    try:
        from app.notify import push

        await push.send_customer(db, tenant.id, c.id, f"access:{c.id}:{event}:{int(c.access_at.timestamp()) if c.access_at else 0}",
                                 text, "/catalog" if event == "approved" else "/profile",
                                 ("Доступ открыт", "Цены и оформление заказа теперь доступны.") if event == "approved"
                                 else ("Регистрация не подтверждена", "Если это ошибка, напишите менеджеру."))
    except Exception:  # noqa: BLE001 — push не должен ломать письма и Telegram
        log.exception("push клиенту %s не отправлен", c.id)
    email = c.email or next((i.provider_uid for i in idents if i.provider == "email"), None)
    if email and (await integrations.get()).email and settings_of(tenant).get("notify_email", True):
        from app.core.queue import enqueue
        from app.notify import email_tpl

        first = (c.name or "").strip().split(" ")[0]
        letter = email_tpl.access_approved(tenant, first) if event == "approved" else email_tpl.access_rejected(tenant, first)
        await enqueue("send_email", email, *letter)
    return retry


async def notify_chat(db: AsyncSession, message_id: int) -> bool:
    """Сообщение общего чата без заказа. От клиента — закреплённому менеджеру (или старшим) в бот сотрудников:
    ответ реплаем уходит клиенту и сохраняется в чате. От менеджера — клиенту в Telegram и MAX."""
    from app.models import OrderMessage
    from app.orders.team import order_recipients

    m = await db.get(OrderMessage, message_id)
    if not m or m.author == "system" or m.order_id:
        return False
    tg_on = await tg.enabled()
    tenant = await db.get(Tenant, m.tenant_id)
    c = await db.get(Customer, m.customer_id)
    if not tenant or not c:
        return False
    staff = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id))).scalars())
    idents = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id == c.id, AuthIdentity.provider.in_(["telegram", "max"])).order_by(AuthIdentity.id))).scalars().all()
    # ответ менеджера реплаем — в Telegram клиента, а если его нет — в MAX
    ident = next((i for i in idents if i.provider == "telegram"), None) or next((i for i in idents if i.provider == "max"), None)
    ref = (f"max:{ident.provider_uid}" if ident.provider == "max" else ident.provider_uid) if ident else None
    base = settings.public_url.rstrip("/")
    photos = len(m.attachments or [])
    body = esc(m.text) + (f"\n📷 Фото: {photos}" if photos else "")
    retry = False
    if m.author == "customer":
        from app.core.deps import get_redis
        from app.notify.bot import REPLY_TTL, reply_key

        who = esc(c.name or "Клиент") + (f" · {esc(c.company)}" if c.company else "")
        if m.org_id:  # общий чат ИП — так и подписываем; ответ реплаем — в общий чат ИП
            from app.models import CustomerOrg

            org = await db.get(CustomerOrg, m.org_id)
            who = esc(c.name or "Клиент") + f" · {esc(org.name if org else 'ИП')} · общий чат"
            ref = f"{ref}|c" if ref else None
        hint = "\n\n<i>Ответьте на это сообщение (Reply) — ответ уйдёт клиенту.</i>" if ident else ""
        kb = {"inline_keyboard": [[{"text": "Открыть чат", "url": f"{base}/admin/chats/{c.id}"}]]}
        for chat in order_recipients(tenant, staff, c.manager_id, "order_chat") if tg_on else []:
            entry = await _claim(db, tenant.id, f"t{tenant.id}:chat:{m.id}:{chat}", chat, "chat_staff", c.id)
            if not entry:
                continue
            retry |= await _send(db, entry, f"💬 <b>{who}</b>\n\n{body}{hint}", kb, bot="staff",
                                 push_text=(" · ".join(x for x in (c.name or "Клиент", c.company) if x), msg_body(m)))
            p = entry.payload or {}
            if ident and entry.status == "sent" and p.get("message_id"):
                await get_redis().set(reply_key(p.get("bot") or "client", chat, p["message_id"]), ref, ex=REPLY_TTL)
        retry |= await _staff_more(db, tenant, staff, c.manager_id, "order_chat",
                                   order_recipients(tenant, staff, c.manager_id, "order_chat") if tg_on else [],
                                   f"t{tenant.id}:chat:{m.id}", "chat_staff", c.id, f"💬 <b>{who}</b>\n\n{body}", kb,
                                   (" · ".join(x for x in (c.name or "Клиент", c.company) if x), msg_body(m)),
                                   email=True, throttle=f"chat:{c.id}", tag=f"chat:{c.id}")
        return retry
    name = next((s.name for s in staff if s.id == m.staff_user_id and s.name), "Менеджер")
    kb = {"inline_keyboard": [[{"text": "Открыть чат", "web_app": {"url": f"{base}/chat"}}]]}
    for cid in await chat_audience(db, m, c.id):  # общий чат ИП — всем людям организации, каждому по его настройкам
        key = f"t{tenant.id}:chat:{m.id}" + ("" if cid == c.id else f":c{cid}")
        retry |= await send_client(db, tenant.id, await client_targets(db, cid, "chat"), key, "chat_client",
                                   cid, f"💬 <b>{esc(name)}</b>:\n\n{body}", kb, customer_id=cid, push_text=(name, msg_body(m)),
                                   event="chat")
    return retry


async def client_audience(db: AsyncSession, o: Order) -> list[int]:
    """Клиенты, которым идёт ответ магазина по заказу: автор; в ИП — ещё те, кто видит этот адрес. Без дублей."""
    from app.customers import orgs

    return await orgs.order_audience(db, o)


async def chat_audience(db: AsyncSession, m, customer_id: int) -> list[int]:
    """Ответ в общем чате: обычному клиенту — ему; в ИП — всем участникам организации (адресат первым)."""
    from app.customers import orgs

    out = [customer_id]
    if m.org_id:
        out += [c for c in await orgs.org_audience(db, m.org_id) if c != customer_id]
    return out
