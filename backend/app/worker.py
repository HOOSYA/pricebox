"""Фоновые задачи (arq): разбор прайса, сохранение профиля колонок.

Запуск: arq app.worker.WorkerSettings
"""
import functools
import logging

from arq import Retry, cron, func
from arq.connections import RedisSettings
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import select
from sqlalchemy.exc import InterfaceError, OperationalError

from app.core.config import settings
from app.core.db import SessionLocal
from app.models import ImportProfile, PriceVersion
from app.pricing import parser, service

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# httpx на INFO пишет полный URL запроса, а в URL Bot API — токен бота (был инцидент). Глушим до любого запроса
# и вешаем фильтр, который скрывает токен в любой строке лога.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
from app.notify.telegram import install_log_redaction  # noqa: E402

install_log_redaction()
log = logging.getLogger("worker")
MAX_TRIES = 5  # arq по умолчанию: попытка 6 уже не запускается


def _last_try(ctx) -> bool:
    return ctx.get("job_try", 1) >= MAX_TRIES

# Временные сбои (база/Redis перезапускаются, сеть) — задачу стоит повторить, а не терять
TRANSIENT = (OSError, InterfaceError, OperationalError, RedisConnectionError, RedisTimeoutError)


def retry_transient(fn):
    """Уведомления и рассылка: при временном сбое — повтор с нарастающей паузой
    (повторы безопасны: журнал NotificationLog, рассылка продолжает с места остановки)."""

    @functools.wraps(fn)
    async def wrapper(ctx, *args, **kw):
        try:
            return await fn(ctx, *args, **kw)
        except TRANSIENT as e:
            n = ctx.get("job_try", 1)
            log.warning("%s%s: временный сбой %s (попытка %s)", fn.__name__, args, type(e).__name__, n)
            if n < 5:
                raise Retry(defer=30 * n) from e
            raise

    return wrapper


async def process_price(ctx, version_id: int, column_map: dict | None):
    async with SessionLocal() as db:
        v = await service.process_version(db, version_id, column_map)
        log.info("price %s → %s %s", version_id, v.status, v.stats if v.status == "review" else v.error)
        return v.status


async def save_profile(ctx, version_id: int, column_map: dict, name: str):
    """Запомнить карту колонок для шапки с такой же подписью — следующие прайсы распознаются сами."""
    async with SessionLocal() as db:
        v = await db.get(PriceVersion, version_id)
        import os

        with open(os.path.join(service.UPLOAD_DIR, v.storage_key), "rb") as f:
            book = parser.read_workbook(f.read())
        for sheet, m in column_map.items():
            rows = book.get(sheet) or []
            hr = int(m.get("header_row", 0))
            headers = [str(x or "") for x in rows[hr]] if hr < len(rows) else []
            sig = parser.header_signature(headers)
            prof = (await db.execute(select(ImportProfile).where(
                ImportProfile.tenant_id == v.tenant_id, ImportProfile.header_signature == sig))).scalar_one_or_none()
            if not prof:
                prof = ImportProfile(tenant_id=v.tenant_id, name=name, header_signature=sig)
                db.add(prof)
            prof.header_row, prof.column_map, prof.name = hr, {k: int(i) for k, i in m["map"].items()}, name
        await db.commit()


@retry_transient
async def notify_order(ctx, order_id: int, kind: str):
    """Уведомления о заказе в Telegram; временные сбои (сеть, 429, 5xx) — повтор с нарастающей паузой."""
    from app.notify.service import LAST_TRY
    from app.notify.service import notify_order as run

    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm.exc import StaleDataError

    LAST_TRY.set(_last_try(ctx))  # на последней попытке — письмо клиенту, если мессенджеры так и не ответили
    async with SessionLocal() as db:
        try:
            retry = await run(db, order_id, kind)
        except (IntegrityError, StaleDataError):
            # заказ (или организацию) удалили, пока уведомление ждало очереди — отправлять уже некому
            log.info("уведомление по заказу %s пропущено: заказ удалён", order_id)
            return
    if retry and ctx.get("job_try", 1) < MAX_TRIES:
        raise Retry(defer=30 * ctx.get("job_try", 1))


@retry_transient
async def notify_access(ctx, customer_id: int, event: str):
    """Регистрация ждёт одобрения (new) / клиенту: одобрен или отклонён."""
    from app.notify.service import notify_access as run

    async with SessionLocal() as db:
        retry = await run(db, customer_id, event)
    if retry and ctx.get("job_try", 1) < MAX_TRIES:
        raise Retry(defer=30 * ctx.get("job_try", 1))


@retry_transient
async def notify_chat(ctx, message_id: int):
    """Сообщение общего чата без заказа — в Telegram менеджеру или клиенту."""
    from app.notify.service import LAST_TRY
    from app.notify.service import notify_chat as run

    LAST_TRY.set(_last_try(ctx))
    async with SessionLocal() as db:
        retry = await run(db, message_id)
    if retry and ctx.get("job_try", 1) < MAX_TRIES:
        raise Retry(defer=30 * ctx.get("job_try", 1))


async def send_email(ctx, to: str, subject: str, text: str, html: str | None = None):
    from app.auth.mailer import send_mail

    try:
        await send_mail(to, subject, text, html=html)
    except Exception as e:  # noqa: BLE001 — временные сбои почтового сервера: повтор
        log.warning("письмо %s не отправлено: %s", subject, type(e).__name__)
        if ctx.get("job_try", 1) < 4:
            raise Retry(defer=60 * ctx.get("job_try", 1))


@retry_transient
async def broadcast_price(ctx, version_id: int):
    """Подписчикам бота — сообщение о новом поступлении после публикации прайса."""
    from app.notify.bot import broadcast_price as run

    async with SessionLocal() as db:
        return await run(db, version_id)


@retry_transient
async def send_mailing(ctx, mailing_id: int):
    """Рассылка прайса: письма по одному с паузой; при перезапуске продолжает с места остановки."""
    from app.mailing.service import run_mailing

    await run_mailing(mailing_id)


async def fetch_avatar(ctx, customer_id: int):
    from app.chats import avatars

    async with SessionLocal() as db:
        await avatars.fetch(db, customer_id)


async def startup(ctx):
    """При старте: подключить webhook, кнопку Mini App и команды бота (если токен задан)."""
    from app.core import integrations
    from app.notify.integrations_api import connect_bot
    from app.notify.telegram import TelegramError

    cfg = await integrations.get()
    for which, on in (("client", cfg.telegram), ("staff", cfg.staff_bot)):
        if not on:
            continue
        try:
            await connect_bot(which)
            log.info("Telegram-бот %s подключён (кнопка меню, команды)", which)
        except TelegramError as e:
            log.warning("Telegram-бот %s не подключён: %s", which, e)


async def after_restore(ctx):
    """Раз в минуту: если базу восстановили из копии — довести её схему до текущей версии кода."""
    from app.backups import migrate_after_restore

    return await migrate_after_restore()


class WorkerSettings:
    # рассылка прайса подписчикам бота: тысячи сообщений с паузами (и ожиданием 429) не укладываются в 5 минут
    functions = [fetch_avatar, process_price, save_profile, notify_order, notify_access, notify_chat, send_email,
                 func(broadcast_price, timeout=2 * 3600), func(send_mailing, timeout=8 * 3600)]
    cron_jobs = [cron(after_restore, second=15, run_at_startup=True)]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    max_jobs = 6  # долгая рассылка не должна задерживать уведомления о заказах
    job_timeout = 300
