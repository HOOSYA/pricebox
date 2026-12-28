"""Уведомления сотрудникам без Telegram: push на устройства и резервное письмо.

Получатели — те же, что у Telegram (app.orders.team.order_staff — те же правила, но без требования Telegram).
Кто получил сообщение в Telegram, тому push уже ушёл вместе с ним (service._send → push.send_staff);
остальным push отправляется здесь. Если не дошло ни в Telegram, ни на одно устройство — письмо на почту сотрудника,
но только о новом заказе и новом сообщении клиента и не чаще одного письма на заказ (чат) за 10 минут.

Устройства сотрудник подписывает в управлении: Настройки → Профиль → «Получать уведомления на это устройство»
(API ниже: /api/admin/me/push/…). Подписка хранится в push_subscriptions.staff_user_id.
"""
import logging
import re
import time

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.core import integrations
from app.core.deps import DB, CurrentStaff, CurrentTenant, get_redis
from app.core.security import utcnow
from app.models import NotificationLog, PushSubscription, StaffUser, Tenant
from app.notify import apns, fcm, push

log = logging.getLogger("notify")
MAIL_EVERY = 10 * 60  # не чаще одного письма на заказ (чат) сотруднику
MAX_DEVICES = 10
# Ошибки Telegram, после которых повтора не будет (бот заблокирован, чат удалён) — письмо можно слать сразу
_PERMANENT = re.compile(r"forbidden|blocked|chat not found|deactivated|kicked|not enough rights", re.I)


def staff_email(s: StaffUser) -> str | None:
    """Почта сотрудника. Служебная «customer…@staff.local» (вход через аккаунт сайта) — не почта."""
    e = (s.email or "").strip()
    return e if "@" in e and not e.endswith("@staff.local") else None


async def _tg_state(db, key: str) -> tuple[bool, bool]:
    """Что с сообщением в Telegram по ключу журнала: (доставлено вместе с push, ещё будет повтор)."""
    row = (await db.execute(select(NotificationLog.status, NotificationLog.error)
                            .where(NotificationLog.dedup_key == key))).first()
    raw = await get_redis().get(f"push:staff:{key}")
    try:
        pushed = int(raw or 0) > 0
    except (TypeError, ValueError):
        pushed = False
    if not row:
        return pushed, False
    status, error = row
    pending = status in ("pending", "sending") or (status == "failed" and not _PERMANENT.search(error or ""))
    return status == "sent" or pushed, pending


async def fanout(db, tenant: Tenant, people: list[StaffUser], tg_chats: list[str], base_key: str, kind: str,
                 ref_id: int, text: str, markup: dict | None, push_text: tuple[str, str] | None, *,
                 email: bool = False, throttle: str | None = None, tag: str | None = None) -> bool:
    """people — получатели события (team.order_staff); tg_chats — кому оно уже ушло в Telegram (ключ журнала
    Telegram = f"{base_key}:{chat}"). → True, если нужно повторить задачу (временный сбой очереди писем)."""
    from app.notify.service import LAST_TRY

    retry = False
    url = push.url_from(markup)
    chats = {str(c) for c in tg_chats}
    for s in people:
        if not s.is_active:
            continue
        pending = False
        if s.telegram_id and str(s.telegram_id) in chats:
            delivered, pending = await _tg_state(db, f"{base_key}:{s.telegram_id}")
        else:
            try:
                delivered = await push.send_staff_user(db, s, f"{base_key}:s{s.id}", text, url, push_text, tag) > 0
            except Exception:  # noqa: BLE001 — push не должен ломать остальные уведомления
                log.exception("push сотруднику %s не отправлен", s.id)
                delivered = False
        if email and not delivered and (not pending or LAST_TRY.get()):
            try:
                retry |= await _mail(db, tenant, s, f"{base_key}:s{s.id}:email", kind, ref_id, text, url, push_text,
                                     throttle or base_key)
            except Exception:  # noqa: BLE001
                log.exception("письмо сотруднику %s не поставлено", s.id)
    return retry


async def _mail(db, tenant: Tenant, s: StaffUser, key: str, kind: str, ref_id: int, text: str, url: str | None,
                push_text: tuple[str, str] | None, throttle: str) -> bool:
    from app.core.queue import enqueue
    from app.notify import email_tpl
    from app.notify.service import _claim

    to = staff_email(s)
    if not to or not (await integrations.get()).email:
        return False
    r = get_redis()
    tkey = f"staffmail:{s.id}:{throttle}"
    if await r.exists(tkey):  # недавно уже писали по этому заказу — новости увидит, открыв его
        return False
    entry = await _claim(db, tenant.id, key, to, kind, ref_id, channel="email")
    if not entry:
        return False
    if not await r.set(tkey, 1, nx=True, ex=MAIL_EVERY):
        entry.status, entry.error = "skipped", "письмо по этому заказу уже было"
        await db.commit()
        return False
    title, body = push.compose(text, push_text, tenant.title or "")
    subject, plain, page = email_tpl.order_event(tenant, title, body, url, ignore=email_tpl.STAFF_IGNORE)
    try:
        await enqueue("send_email", to, subject, plain, page)
        entry.status, entry.sent_at, entry.error = "sent", utcnow(), None
        retry = False
    except Exception as e:  # noqa: BLE001 — очередь недоступна: повторим задачу
        entry.status, entry.error = "failed", f"очередь: {type(e).__name__}"
        await r.delete(tkey)
        retry = True
    await db.commit()
    return retry


# ---------------- API: устройства сотрудника ----------------

router = APIRouter(prefix="/api/admin/me/push", tags=["admin-push"])


async def _attach(db, tenant_id: int, staff: StaffUser, endpoint: str, p256dh: str, auth: str, ua: str | None) -> None:
    """Отметить устройство как устройство сотрудника. Если на нём включены и клиентские уведомления —
    запись общая (customer_id остаётся)."""
    old = (await db.execute(select(PushSubscription).where(PushSubscription.endpoint == endpoint))).scalar_one_or_none()
    if old and old.tenant_id == tenant_id:
        old.staff_user_id, old.p256dh, old.auth, old.failed = staff.id, p256dh, auth, 0
        old.user_agent = ua or old.user_agent
    else:
        if old:
            await db.delete(old)
            await db.flush()
        db.add(PushSubscription(tenant_id=tenant_id, customer_id=None, staff_user_id=staff.id, endpoint=endpoint,
                                p256dh=p256dh, auth=auth, user_agent=ua))
    await db.flush()
    ids = (await db.execute(select(PushSubscription.id).where(PushSubscription.staff_user_id == staff.id)
                            .order_by(PushSubscription.id.desc()).offset(MAX_DEVICES))).scalars().all()
    if ids:  # старые устройства вытесняются
        await db.execute(delete(PushSubscription).where(PushSubscription.id.in_(ids), PushSubscription.customer_id.is_(None)))
        from sqlalchemy import update

        await db.execute(update(PushSubscription).where(PushSubscription.id.in_(ids)).values(staff_user_id=None))
    await db.commit()


@router.post("/subscribe")
async def subscribe(body: push.SubIn, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    if not push.push_host_ok(body.endpoint):
        raise HTTPException(422, "Неверная подписка")
    try:
        if len(push.unb64u(body.p256dh)) != 65 or len(push.unb64u(body.auth)) != 16:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "Неверная подписка") from None
    await _attach(db, tenant.id, staff, body.endpoint, body.p256dh, body.auth, body.user_agent)
    return await _state(db, staff, body.endpoint)


@router.post("/native")
async def native(body: push.NativeIn, db: DB, tenant: CurrentTenant, staff: CurrentStaff):
    """Приложение Android (Firebase) / iPhone (Apple): токен устройства → уведомления управления."""
    if body.platform == "ios" and not re.fullmatch(r"[0-9a-fA-F]{64,200}", body.token):
        raise HTTPException(422, "Неверный токен устройства")
    endpoint = (apns.PREFIX + body.token.lower()) if body.platform == "ios" else (fcm.PREFIX + body.token)
    await _attach(db, tenant.id, staff, endpoint, "", "", f"app:{body.platform}")
    return await _state(db, staff, endpoint)


class EndpointIn(BaseModel):
    endpoint: str | None = Field(default=None, max_length=2000)


async def _state(db, staff: StaffUser, endpoint: str | None) -> dict:
    n = (await db.execute(select(func.count()).select_from(PushSubscription)
                          .where(PushSubscription.staff_user_id == staff.id))).scalar() or 0
    on = bool(endpoint) and bool((await db.execute(select(PushSubscription.id).where(
        PushSubscription.endpoint == endpoint, PushSubscription.staff_user_id == staff.id))).first())
    return {"on": on, "devices": n, "telegram": bool(staff.telegram_id), "email": bool(staff_email(staff))}


@router.post("/state")
async def state(body: EndpointIn, db: DB, staff: CurrentStaff):
    """Включены ли уведомления управления на этом устройстве (endpoint браузера или fcm:<токен> приложения)."""
    return await _state(db, staff, body.endpoint)


@router.post("/unsubscribe")
async def unsubscribe(body: EndpointIn, db: DB, staff: CurrentStaff):
    if body.endpoint:
        conds = [PushSubscription.endpoint == body.endpoint, PushSubscription.staff_user_id == staff.id]
        await db.execute(delete(PushSubscription).where(*conds, PushSubscription.customer_id.is_(None)))
        from sqlalchemy import update

        await db.execute(update(PushSubscription).where(*conds).values(staff_user_id=None))
        await db.commit()
    return await _state(db, staff, body.endpoint)


@router.post("/test")
async def test(db: DB, staff: CurrentStaff):
    """Проверка: push на все устройства сотрудника."""
    msg = "Уведомления включены. Сюда придут новые заказы и сообщения клиентов."
    n = await push.send_staff_user(db, staff, f"test:{staff.id}:{int(time.time())}", msg, "/admin",
                                   ("Управление магазином", msg), tag=f"test:{staff.id}")
    return {"sent": n}
