"""Фото поставщиков через наш сервер, с кэшем на диске.

Зачем: у российских операторов соединения с зарубежными CDN (image.floriday.io, florinet.nl и др.) часто
«замерзают» после ~16 КБ. Браузер грузит все фото одного хоста через одно HTTP/2-соединение — замирает всё сразу.
Сервер качает каждое фото отдельным коротким соединением, с повторами и уменьшенной копией, ужимает в WebP
и отдаёт с нашего домена (с долгим кэшем).

Без SSRF: качаем только адреса, которые сами положили в Redis (``supplier:photos`` — ключ → URL) при выдаче
каталога. Ключ — sha1 от URL, произвольный адрес через эндпоинт не скачать.
"""
import asyncio
import hashlib
import io
import logging
import os
import re

import httpx
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from PIL import Image
from redis.exceptions import RedisError

from app.core.brand import MEDIA_DIR
from app.core.config import settings
from app.core.deps import get_redis

log = logging.getLogger("supplier.photos")
router = APIRouter(prefix="/api/supplier-img", tags=["supplier-img"])

K_MAP = "supplier:photos"
MAP_TTL = 14 * 24 * 3600
CACHE_DIR = os.path.join(MEDIA_DIR, "cache", "suppliers")
SIDE = 240  # px, карточка 96 px на экране 2x
MAX_BYTES = 8 * 1024 * 1024
BAD_TTL = 30 * 60  # не скачалось — 30 минут не пробуем
_KEY = re.compile(r"^[0-9a-f]{24}$")
_sem = asyncio.Semaphore(4)  # не больше 4 одновременных загрузок с CDN поставщиков
_inflight: dict[str, asyncio.Task] = {}


def key_of(url: str) -> str:
    return hashlib.sha1(url.encode()).hexdigest()[:24]


def source_url(url: str) -> str:
    """Floriday (CloudFront) умеет отдавать уменьшенную копию — ~10 КБ вместо ~700 КБ."""
    if url.startswith("https://image.floriday.io/") and "?" not in url:
        return f"{url}?width=200"  # ~8–13 КБ: проходит под порогом «заморозки» ~16 КБ, 320 px — уже нет
    return url


async def register(items: list[dict]) -> None:
    """Добавляет ``thumb`` к позициям страницы и запоминает соответствие ключ → URL."""
    mapping = {}
    for it in items:
        u = it.get("photo")
        if u and re.match(r"https?://", u):
            k = key_of(u)
            mapping[k] = u
            it["thumb"] = f"/api/supplier-img/{k}.webp"
    if not mapping:
        return
    try:
        r = get_redis()
        pipe = r.pipeline()
        pipe.hset(K_MAP, mapping=mapping)
        pipe.expire(K_MAP, MAP_TTL)
        await pipe.execute()
    except RedisError:
        for it in items:
            it.pop("thumb", None)  # без Redis — пусть браузер грузит как раньше


def _to_webp(data: bytes) -> bytes:
    im = Image.open(io.BytesIO(data))
    im.draft("RGB", (SIDE * 2, SIDE * 2))
    im = im.convert("RGB")
    im.thumbnail((SIDE, SIDE))
    out = io.BytesIO()
    im.save(out, "WEBP", quality=78, method=4)
    return out.getvalue()


async def _download(url: str) -> bytes:
    last: Exception | None = None
    for attempt in range(3):
        try:
            # новое соединение на каждую попытку: «замёрзшее» не переиспользуем
            async with httpx.AsyncClient(timeout=httpx.Timeout(6, connect=4), follow_redirects=True,
                                         proxy=settings.crocus_proxy or None,
                                         headers={"User-Agent": "Mozilla/5.0"}) as c:
                async with c.stream("GET", url) as resp:
                    if resp.status_code != 200:
                        raise HTTPException(404 if resp.status_code in (403, 404, 410) else 502)
                    buf = bytearray()
                    async for chunk in resp.aiter_bytes():
                        buf += chunk
                        if len(buf) > MAX_BYTES:
                            raise HTTPException(502)
                    return bytes(buf)
        except HTTPException as e:
            if e.status_code == 404:
                raise
            last = e
        except (httpx.HTTPError, asyncio.TimeoutError) as e:
            last = e
        await asyncio.sleep(0.5 * (attempt + 1))
    log.info("фото не скачалось: %s (%s)", url[:120], type(last).__name__)
    raise HTTPException(502)


async def _fetch(key: str, url: str, path: str) -> None:
    async with _sem:
        if os.path.exists(path):
            return
        data = await _download(source_url(url))
        webp = await asyncio.to_thread(_to_webp, data)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "wb") as f:
            f.write(webp)
        os.replace(tmp, path)


@router.get("/{name}")
async def photo(name: str):
    key = name.removesuffix(".webp")
    if not _KEY.match(key):
        raise HTTPException(404)
    path = os.path.join(CACHE_DIR, key[:2], f"{key}.webp")
    if not os.path.exists(path):
        try:
            url = await get_redis().hget(K_MAP, key)
        except RedisError:
            raise HTTPException(503)
        if not url:
            raise HTTPException(404)
        r = get_redis()
        if await r.exists(f"{K_MAP}:bad:{key}"):
            raise HTTPException(404)  # недавно не скачалось — не дёргаем CDN поставщика заново
        task = _inflight.get(key)
        if task is None:  # одно скачивание на ключ, даже если фото просят сразу несколько клиентов
            task = asyncio.create_task(_fetch(key, url, path))
            _inflight[key] = task
            task.add_done_callback(lambda _t, k=key: _inflight.pop(k, None))
        try:
            await asyncio.shield(task)
        except Exception as e:  # noqa: BLE001 — не скачалось, битая картинка и т. п.
            if not isinstance(e, HTTPException):
                log.info("фото не обработалось: %s (%s)", url[:120], e)
            try:
                await r.set(f"{K_MAP}:bad:{key}", "1", ex=BAD_TTL)
            except RedisError:
                pass
            raise HTTPException(404) from None
    return FileResponse(path, media_type="image/webp",
                        headers={"Cache-Control": "public, max-age=2592000, immutable"})
