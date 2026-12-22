"""Сервис bot: забирает сообщения у обоих ботов (клиентского и сотрудников) — long polling —
и передаёт их в app.notify.bot.handle.

Почему не webhook: сервер может стоять за NAT/домашним интернетом, куда Telegram не достучится.
Для polling нужен только исходящий доступ к api.telegram.org. Защита от двойной обработки —
тот же ключ в Redis по update_id, что и у webhook.

python -m app.notify.poller
"""
import asyncio
import logging

from app.core import integrations
from app.core.config import settings
from app.core.deps import get_redis
from app.notify import bot
from app.notify import telegram as tg

log = logging.getLogger("poller")
MAX_PARALLEL = 8
_tasks: set[asyncio.Task] = set()  # ссылки на задачи: иначе сборщик мусора может прервать обработку посередине


async def _process(which: str, upd: dict, sem: asyncio.Semaphore):
    async with sem:
        tg.current_bot.set(which)  # ответы обработчиков уходят от того же бота
        try:
            await bot.handle(upd)
        except Exception:  # noqa: BLE001 — одно сообщение не должно ронять бота
            log.exception("ошибка обработки update %s бота %s", upd.get("update_id"), which)


async def run(which: str, sem: asyncio.Semaphore):
    """Long polling одного бота. Токен перечитывается: сменили в админке — переподключаемся."""
    from app.notify.integrations_api import connect_bot

    r, offset, delay, connected = get_redis(), None, 2, None
    tg.current_bot.set(which)
    while True:
        cfg = await integrations.get()
        token = cfg.tg_token if which == "client" else cfg.staff_token
        if not token:
            connected = None
            await asyncio.sleep(15)
            continue
        try:
            if connected != token:
                offset = None
                await connect_bot(which)  # снимает webhook, ставит кнопку меню, команды и описание
                connected = token
                log.info("бот %s подключён, жду сообщения", which)
            updates = await tg.call("getUpdates", bot=which, offset=offset, timeout=50, _timeout=65,
                                    allowed_updates=["message", "callback_query", "inline_query"])
            delay = 2
        except tg.TelegramError as e:
            log.warning("Telegram (%s): %s — повтор через %s с", which, e, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        for upd in updates or []:
            offset = upd["update_id"] + 1
            if await r.set(bot.update_key(which, upd["update_id"]), 1, nx=True, ex=3600):
                t = asyncio.create_task(_process(which, upd, sem))
                _tasks.add(t)
                t.add_done_callback(_tasks.discard)


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if settings.telegram_mode == "webhook":
        log.info("TELEGRAM_MODE=webhook — polling не нужен, сервис простаивает")
        while True:
            await asyncio.sleep(3600)
    sem = asyncio.Semaphore(MAX_PARALLEL)
    await asyncio.gather(run("client", sem), run("staff", sem))


if __name__ == "__main__":
    asyncio.run(main())
