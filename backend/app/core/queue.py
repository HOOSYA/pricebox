"""Постановка фоновых задач в очередь arq (общий пул на процесс)."""
import asyncio
import logging

from arq import create_pool
from arq.connections import RedisSettings

from app.core.config import settings

log = logging.getLogger("queue")
_pool = None


async def enqueue(fn: str, *args, **kw):
    global _pool
    if _pool is None:
        rs = RedisSettings.from_dsn(settings.redis_url)
        rs.conn_retries = 1  # Redis недоступен — не держим запрос клиента 5+ секунд на повторных подключениях
        _pool = await create_pool(rs)
    return await _pool.enqueue_job(fn, *args, **kw)


async def try_enqueue(fn: str, *args, **kw) -> bool:
    """Поставить задачу, не ломая действие пользователя (оно уже сохранено): сбой очереди — только в лог."""
    try:
        await enqueue(fn, *args, **kw)
        return True
    except Exception:  # noqa: BLE001
        log.exception("не удалось поставить задачу %s%s в очередь", fn, args[:2])
        return False


async def uninterrupted(coro):
    """Довести до конца шаг, который нельзя оборвать посередине (отправка + отметка в базе).
    Остановка воркера (деплой) отменяет задачу: шаг дорабатывает, и только потом задача прерывается —
    иначе письмо/сообщение уйдёт, а отметки «отправлено» не будет, и после перезапуска оно уйдёт второй раз."""
    task = asyncio.ensure_future(coro)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        except Exception:  # noqa: BLE001
            pass
        raise
