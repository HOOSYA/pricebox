"""Страница разработчика «Crocus»: каталог срезки поставщика (только роль «Разработчик»).

Результат последней выгрузки лежит в Redis (``supplier:crocus:items`` + короткая сводка ``supplier:crocus:meta``,
живут ``CACHE_TTL``). Выгрузка идёт в фоне (2–4 минуты, ~100 запросов к сайту с паузой 1 с) и не запускается
дважды: замок ``supplier:crocus:lock``. Ход выгрузки — ``supplier:crocus:status``.
"""
import asyncio
import json
import logging
import time
from collections import Counter

from fastapi import APIRouter, Query
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.deps import DevStaff, get_redis
from app.core.security import utcnow
from app.suppliers import photos
from app.suppliers.catalog import normalize
from app.suppliers.crocus import CrocusClient, CrocusError

log = logging.getLogger("supplier.crocus")
router = APIRouter(prefix="/api/admin/dev/crocus", tags=["dev-crocus"])

K_ITEMS = "supplier:crocus:items"
K_META = "supplier:crocus:meta"
K_LOCK = "supplier:crocus:lock"
K_STATUS = "supplier:crocus:status"
K_COOLDOWN = "supplier:crocus:cooldown"  # после сбоя сами не перезапускаем выгрузку 10 минут
COOLDOWN_TTL = 10 * 60
CACHE_TTL = 60 * 60
LOCK_TTL = 15 * 60
PAGE_MAX = 200

_tasks: set[asyncio.Task] = set()
_memo: dict = {"fetched_at": None, "items": [], "stats": None}


def stats_of(items: list[dict]) -> dict:
    by_section = Counter(i.get("section_name") or i.get("section") for i in items)
    by_group = Counter(i.get("group") or "—" for i in items)
    return {
        "count": len(items),
        "by_section": dict(by_section.most_common()),
        "by_group": dict(by_group.most_common()),
        "with_price": sum(1 for i in items if i.get("price") is not None),
        "with_photo": sum(1 for i in items if i.get("photo")),
    }


async def _set_status(r, **kw) -> None:
    try:
        await r.set(K_STATUS, json.dumps({**kw, "at": utcnow().isoformat()}, ensure_ascii=False), ex=LOCK_TTL)
    except RedisError:
        pass


_EXTEND = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('expire', KEYS[1], ARGV[2]) end return 0"
_RELEASE = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"


async def _run_refresh(token: str) -> None:
    """Полная выгрузка; держит замок ``token``."""
    r = get_redis()
    t0 = time.monotonic()

    async def progress(p: dict) -> None:
        await _set_status(r, state="running", **p)
        try:  # продлеваем свой замок, пока выгрузка жива
            await r.eval(_EXTEND, 1, K_LOCK, token, LOCK_TTL)
        except RedisError:
            pass

    try:
        async with asyncio.timeout(LOCK_TTL - 60):
            async with CrocusClient(cookie=settings.crocus_cookie, proxy=settings.crocus_proxy, progress=progress) as c:
                res = await c.fetch_cut_flowers()
        items = res["items"]
        meta = {
            "fetched_at": utcnow().isoformat(), "duration_s": round(time.monotonic() - t0, 1),
            "sections": res["sections"], "skipped_sections": res["skipped_sections"],
            "requests": res["stats"]["requests"], "bytes": res["stats"]["bytes"],
            "errors": res["stats"]["errors"], "authenticated": res["stats"]["authenticated"],
            "stats": stats_of(items),
        }
        if not items:
            raise CrocusError("с сайта не пришло ни одного товара" + (f": {meta['errors'][0]}" if meta["errors"] else ""))
        pipe = r.pipeline()
        pipe.set(K_ITEMS, json.dumps(items, ensure_ascii=False), ex=CACHE_TTL)
        pipe.set(K_META, json.dumps(meta, ensure_ascii=False), ex=CACHE_TTL)
        await pipe.execute()
        await _set_status(r, state="done", count=len(items), duration_s=meta["duration_s"])
        log.info("crocus: %s товаров за %s с, %s запросов", len(items), meta["duration_s"], meta["requests"])
    except Exception as e:  # noqa: BLE001 — показываем любую ошибку на странице
        log.warning("crocus: выгрузка не удалась: %s", e)
        msg = "выгрузка не уложилась по времени" if isinstance(e, TimeoutError) else str(e)
        await _set_status(r, state="error", error=msg[:500])
        try:
            await r.set(K_COOLDOWN, "1", ex=COOLDOWN_TTL)
        except RedisError:
            pass
    finally:
        try:  # снимаем только свой замок, атомарно
            await r.eval(_RELEASE, 1, K_LOCK, token)
        except RedisError:
            pass


async def start_refresh() -> bool:
    """Запускает выгрузку в фоне, если она ещё не идёт. True — запущена сейчас."""
    r = get_redis()
    token = f"{time.time():.6f}"
    if not await r.set(K_LOCK, token, nx=True, ex=LOCK_TTL):
        return False
    await _set_status(r, state="running", section=None)
    t = asyncio.create_task(_run_refresh(token))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return True


async def _load_items(meta: dict | None) -> list[dict]:
    if not meta:
        _memo.update(fetched_at=None, items=[], stats=None)  # кэш истёк — не держим каталог в памяти API
        return []
    if _memo["fetched_at"] == meta.get("fetched_at"):
        return _memo["items"]
    raw = await get_redis().get(K_ITEMS)
    raw_items = json.loads(raw) if raw else []
    items = await asyncio.to_thread(normalize, raw_items)  # своя категория, без горшечных и декора, партии склеены
    st = stats_of(items)
    st["raw_count"] = len(raw_items)
    _memo.update(fetched_at=meta.get("fetched_at"), items=items, stats=st)
    return items


def _match(it: dict, q: str, group: str, section: str) -> bool:
    if group and (it.get("group") or "—") != group:
        return False
    if section and it.get("section") != section:
        return False
    if q:
        hay = " ".join(str(it.get(k) or "") for k in ("name", "name_en", "grower", "group", "color", "id")).lower()
        return all(w in hay for w in q.lower().split())
    return True


@router.get("")
async def catalog(staff: DevStaff, refresh: int = Query(0, ge=0, le=1), q: str = Query("", max_length=100),
                  group: str = Query("", max_length=120), section: str = Query("", max_length=60),
                  offset: int = Query(0, ge=0), limit: int = Query(60, ge=1, le=PAGE_MAX)):
    r = get_redis()
    meta_raw = await r.get(K_META)
    meta = json.loads(meta_raw) if meta_raw else None
    started = False
    if refresh or (not meta and not await r.exists(K_COOLDOWN)):
        if refresh:
            await r.delete(K_COOLDOWN)
        started = await start_refresh()
    status_raw = await r.get(K_STATUS)
    status = json.loads(status_raw) if status_raw else None
    running = bool(await r.exists(K_LOCK))
    items = await _load_items(meta)
    found = [i for i in items if _match(i, q.strip(), group, section)]
    page = found[offset:offset + limit]
    await photos.register(page)
    return {
        "fetched_at": meta and meta["fetched_at"],
        "meta": meta and {k: v for k, v in meta.items() if k != "stats"},
        "stats": meta and (_memo["stats"] or meta["stats"]),
        "refreshing": running, "started": started, "status": status,
        "total": len(found), "offset": offset,
        "items": page,
    }
