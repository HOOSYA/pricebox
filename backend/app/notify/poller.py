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
MAX_BACKLOG = 200  # столько update ждут обработки — больше не забираем, пока не разгребём (память не растёт)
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
        try:
            cfg = await integrations.get()
        except Exception as e:  # noqa: BLE001 — база перезапускается: бот не должен падать целиком
            log.warning("бот %s: не прочитать настройки (%s) — повтор через %s с", which, type(e).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        token = cfg.tg_token if which == "client" else cfg.staff_token
        if not token:
            connected = None
            await asyncio.sleep(15)
            continue
        while len(_tasks) >= MAX_BACKLOG:
            await asyncio.sleep(0.5)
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
        except Exception as e:  # noqa: BLE001 — непредвиденное (Redis, база): пауза и снова, без падения сервиса
            log.warning("бот %s: сбой %s — повтор через %s с", which, type(e).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        for upd in updates or []:
            try:
                fresh = await r.set(bot.update_key(which, upd["update_id"]), 1, nx=True, ex=3600)
            except Exception:  # noqa: BLE001 — Redis недоступен: offset не двигаем, Telegram отдаст update снова
                log.warning("бот %s: Redis недоступен, update %s обработаем позже", which, upd.get("update_id"))
                await asyncio.sleep(delay)
                break
            offset = upd["update_id"] + 1
            if fresh:
                t = asyncio.create_task(_process(which, upd, sem))
                _tasks.add(t)
                t.add_done_callback(_tasks.discard)


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    tg.install_log_redaction()  # токен бота не попадёт в лог, даже если его напишет сторонняя библиотека
    if settings.telegram_mode == "webhook":
        log.info("TELEGRAM_MODE=webhook — polling не нужен, сервис простаивает")
        while True:
            await asyncio.sleep(3600)
    sem = asyncio.Semaphore(MAX_PARALLEL)
    await asyncio.gather(run("client", sem), run("staff", sem))


if __name__ == "__main__":
    asyncio.run(main())
