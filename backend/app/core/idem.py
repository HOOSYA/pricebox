"""Ключ повтора (заголовок Idempotency-Key) для отправки сообщений.

На слабой связи ответ может потеряться, хотя сообщение уже сохранено, — клиент повторяет с тем же ключом,
и мы отдаём уже созданное сообщение вместо второго. Ключ живёт в Redis 15 минут. Redis недоступен —
работаем как без ключа (отправка важнее защиты от дубля).
"""
import logging
from typing import Annotated

from fastapi import Header, HTTPException

from app.core.deps import get_redis

log = logging.getLogger(__name__)

TTL = 15 * 60
IdemKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=64)]


def _k(scope: str, key: str) -> str:
    return f"idem:{scope}:{key}"


async def begin(scope: str, key: str | None) -> int | None:
    """Отметить начало. Возвращает id уже созданной записи (повтор) или None — создавать.
    Первая попытка ещё выполняется — 409, клиент покажет ошибку и повторит позже."""
    if not key:
        return None
    try:
        r = get_redis()
        if await r.set(_k(scope, key), "", nx=True, ex=TTL):
            return None
        v = await r.get(_k(scope, key))
    except Exception:  # noqa: BLE001
        log.warning("ключ повтора: Redis недоступен")
        return None
    if v:
        return int(v)
    raise HTTPException(409, "Сообщение ещё отправляется — подождите пару секунд")


async def done(scope: str, key: str | None, obj_id: int) -> None:
    if key:
        try:
            await get_redis().set(_k(scope, key), str(obj_id), ex=TTL)
        except Exception:  # noqa: BLE001
            pass


async def fail(scope: str, key: str | None) -> None:
    """Создать не вышло — снимаем отметку, повтор с тем же ключом выполнится заново."""
    if key:
        try:
            await get_redis().delete(_k(scope, key))
        except Exception:  # noqa: BLE001
            pass
