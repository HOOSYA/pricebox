"""Минимальный клиент Telegram Bot API. Токены в логи не попадают.

Ботов два (см. app.core.integrations): client и staff. Какой бот вызывать — параметр bot=,
а по умолчанию — бот, от которого пришло обрабатываемое сообщение (current_bot ставит поллер/webhook).
"""
import contextvars
import logging
import re

import httpx

from app.core import integrations

log = logging.getLogger("telegram")
# httpx на уровне INFO пишет полный URL запроса, а в URL Bot API — токен. Никогда не логируем его.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# Токен бота в URL: …/bot123456:AA…/method и …/file/bot123456:AA…/path
_TOKEN_RE = re.compile(r"bot\d{5,}:[A-Za-z0-9_-]{20,}")


def redact(text: str) -> str:
    return _TOKEN_RE.sub("bot<скрыто>", text)


class RedactTokens(logging.Filter):
    """Второй рубеж: даже если какая-то библиотека запишет URL Bot API в лог, токен в нём будет скрыт."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        if _TOKEN_RE.search(msg) or (record.exc_text and _TOKEN_RE.search(record.exc_text)):
            record.msg, record.args = redact(msg), None
            if record.exc_text:
                record.exc_text = redact(record.exc_text)
        return True


def install_log_redaction() -> None:
    """Повесить фильтр на все обработчики корневого логгера (вызывать после logging.basicConfig)."""
    for h in logging.getLogger().handlers:
        if not any(isinstance(f, RedactTokens) for f in h.filters):
            h.addFilter(RedactTokens())


async def get_limited(url: str, *, limit: int, timeout: float = 60, proxy: str | None = None,
                      follow_redirects: bool = False) -> bytes:
    """Скачать файл не больше limit байт (читаем потоком: огромный ответ не займёт память).
    Ошибки — httpx.HTTPError или ValueError (слишком большой файл)."""
    async with httpx.AsyncClient(timeout=timeout, proxy=proxy or None, follow_redirects=follow_redirects) as http:
        async with http.stream("GET", url) as r:
            r.raise_for_status()
            if int(r.headers.get("content-length") or 0) > limit:
                raise ValueError("файл слишком большой")
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > limit:
                    raise ValueError("файл слишком большой")
            return bytes(buf)


current_bot: contextvars.ContextVar[str] = contextvars.ContextVar("current_bot", default="client")


class TelegramError(Exception):
    def __init__(self, message: str, *, retry: bool = False, blocked: bool = False, retry_after: int = 0):
        super().__init__(message)
        self.retry = retry
        self.blocked = blocked  # пользователь заблокировал бота / чат недоступен — повтор бесполезен
        self.retry_after = retry_after  # 429: сколько секунд Telegram просит подождать


async def enabled() -> bool:
    return (await integrations.get()).telegram


async def staff_enabled() -> bool:
    """Есть ли отдельный бот сотрудников (иначе сотрудникам пишет клиентский бот)."""
    return (await integrations.get()).staff_bot


async def call(method: str, *, bot: str | None = None, _token: str | None = None, _proxy: str | None = None,
               _api_url: str | None = None, _timeout: float = 15, **params) -> dict:
    """Вызов Bot API. bot — client | staff (staff без своего токена = клиентский бот).
    _token/_proxy/_api_url — для проверки ещё не сохранённых настроек.
    bot="max" — тот же вызов в бот MAX (app.notify.maxbridge переводит его в MAX API)."""
    if (bot or current_bot.get()) == "max" and not _token:
        from app.notify import maxbridge

        return await maxbridge.call(method, **params)
    cfg = await integrations.get()
    token = _token or cfg.token(bot or current_bot.get())
    if not token:
        raise TelegramError("Бот не подключён — добавьте токен в админке: Настройки → Telegram")
    proxy = cfg.tg_proxy if _proxy is None else _proxy
    url = f"{(_api_url or cfg.tg_api_url).rstrip('/')}/bot{token}/{method}"
    try:
        async with httpx.AsyncClient(timeout=_timeout, proxy=proxy or None) as http:
            r = await http.post(url, json={k: v for k, v in params.items() if v is not None})
    except httpx.HTTPError as e:
        # Текст исключения httpx может содержать URL с токеном — не логируем его
        raise TelegramError(f"Нет связи с Telegram API ({type(e).__name__})", retry=True) from None
    try:
        data = r.json()
    except ValueError:
        raise TelegramError(f"Telegram API ответил {r.status_code}", retry=r.status_code >= 500) from None
    if not data.get("ok"):
        desc = str(data.get("description") or r.status_code)
        code = data.get("error_code")
        blocked = code == 403 or "chat not found" in desc.lower()
        raise TelegramError(f"Telegram: {desc}", retry=code == 429 or (code or 0) >= 500, blocked=blocked,
                            retry_after=_retry_after(data))
    return data.get("result") or {}


async def download(bot: str, file_id: str) -> bytes:
    """Скачать файл, присланный боту (Bot API отдаёт до 20 МБ)."""
    if bot == "max":
        from app.notify import maxbridge

        return await maxbridge.download(file_id)
    f = await call("getFile", bot=bot, file_id=file_id)
    cfg = await integrations.get()
    url = f"{cfg.tg_api_url.rstrip('/')}/file/bot{cfg.token(bot)}/{f['file_path']}"
    try:
        return await get_limited(url, limit=MAX_FILE, proxy=cfg.tg_proxy)
    except httpx.HTTPError as e:
        raise TelegramError(f"Не удалось скачать файл ({type(e).__name__})", retry=True) from None
    except ValueError:
        raise TelegramError("Файл больше 20 МБ") from None


async def upload(bot: str, method: str, field: str, data: bytes, filename: str, **params) -> dict:
    """Отправить файл (multipart): sendPhoto/sendDocument/…; остальные параметры — как в call()."""
    import json

    if bot == "max":
        from app.notify import maxbridge

        return await maxbridge.upload(method, data, filename, **params)
    cfg = await integrations.get()
    if not cfg.token(bot):
        raise TelegramError("Бот не подключён — добавьте токен в админке: Настройки → Telegram")
    url = f"{cfg.tg_api_url.rstrip('/')}/bot{cfg.token(bot)}/{method}"
    form = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))
            for k, v in params.items() if v is not None}
    try:
        async with httpx.AsyncClient(timeout=120, proxy=cfg.tg_proxy or None) as http:
            r = await http.post(url, data=form, files={field: (filename, data)})
        res = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise TelegramError(f"Нет связи с Telegram API ({type(e).__name__})", retry=True) from None
    if not res.get("ok"):
        code = res.get("error_code")
        raise TelegramError(f"Telegram: {res.get('description')}", retry=code == 429 or (code or 0) >= 500,
                            blocked=code == 403, retry_after=_retry_after(res))
    return res.get("result") or {}


MAX_FILE = 20 * 1024 * 1024  # Bot API отдаёт файлы до 20 МБ


def _retry_after(data: dict) -> int:
    try:
        return max(0, int((data.get("parameters") or {}).get("retry_after") or 0))
    except (TypeError, ValueError):
        return 0


def esc(s) -> str:
    return str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
