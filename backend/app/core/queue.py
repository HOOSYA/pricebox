"""Постановка фоновых задач в очередь arq (общий пул на процесс)."""
from arq import create_pool
from arq.connections import RedisSettings

from app.core.config import settings

_pool = None


async def enqueue(fn: str, *args, **kw):
    global _pool
    if _pool is None:
        _pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    return await _pool.enqueue_job(fn, *args, **kw)
