"""События заказов в реальном времени (Server-Sent Events через Redis pub/sub).

Каналы: ev:c:<клиент> — страница заказов клиента, ev:t:<магазин> — админка.
Событие — только «что изменилось» ({"order_id", "kind"}); данные страница перезапрашивает обычным API,
поэтому права доступа проверяются там же, где и всегда.
ИП: событие по заказу организации получают ещё те участники, кто видит этот заказ (владелец, «все адреса»,
люди этого адреса); событие общего чата (org=<id> без заказа) — все участники.
"""
import asyncio
import json
import logging

from fastapi.responses import StreamingResponse

from app.core.deps import get_redis

log = logging.getLogger("events")
PING = 25  # секунд: держим соединение живым через прокси


async def org_targets(order_id: int, org_id: int | None) -> list[int]:
    """Кому из людей ИП ещё отправить событие (без заказа ИП — никому)."""
    from app.core.db import SessionLocal
    from app.customers import orgs
    from app.models import Order

    async with SessionLocal() as db:
        if order_id:
            o = await db.get(Order, order_id)
            return await orgs.order_audience(db, o) if o and o.org_id else []
        return await orgs.org_audience(db, org_id) if org_id else []


async def publish(tenant_id: int, customer_id: int | None, order_id: int, kind: str, **extra) -> None:
    msg = json.dumps({"order_id": order_id, "kind": kind, **extra}, ensure_ascii=False, default=str)
    try:
        r = get_redis()
        await r.publish(f"ev:t:{tenant_id}", msg)
        targets = [customer_id] if customer_id else []
        # «прочитал клиент» (без адресата) — только админке; остальное — и людям ИП, кто видит заказ
        if customer_id or extra.get("org"):
            targets += [c for c in await org_targets(order_id, extra.get("org")) if c not in targets]
        for c in targets:
            await r.publish(f"ev:c:{c}", msg)
    except Exception:  # noqa: BLE001 — событие не критично: страница обновится при следующем запросе
        log.warning("не удалось отправить событие %s по заказу %s", kind, order_id)


def stream(channel: str) -> StreamingResponse:
    async def gen():
        pubsub = get_redis().pubsub()
        await pubsub.subscribe(channel)
        try:
            yield "retry: 3000\n\n"
            while True:
                m = await pubsub.get_message(ignore_subscribe_messages=True, timeout=PING)
                if m and m.get("type") == "message":
                    yield f"data: {m['data']}\n\n"
                else:
                    yield ": ping\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            try:
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()
            except Exception:  # noqa: BLE001
                pass

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
