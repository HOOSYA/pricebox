import os
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.core.deps import get_redis, rate_limit

from app.auth import router as auth_router
from app.auth import staff as staff_router
from app.auth import dev_settings, dev_users
from app.catalog import admin as catalog_admin
from app.catalog import images as catalog_images
from app.catalog import public as catalog_public
from app.chats import router as chats_router
from app.customers import orgs_api
from app.core.config import settings
from app.notify import integrations_api
from app.notify import maxbot
from app.notify import router as notify_router
from app.orders import admin as orders_admin
from app.orders import cart as orders_cart
from app.orders import feedback as orders_feedback
from app.mailing import router as mailing_router
from app.core import brand as brand_router
from app import modules as modules_router
from app import setup as setup_router
from app import backups as backups_router
from app.core import site as site_router
from app.notify import texts_api
from app.orders import router as orders_router
from app.orders import changes as orders_changes
from app.orders import merge_api as orders_merge
from app.orders import team_api as orders_team
from app.orders import work_api as orders_work
from app.orders import preorder_api
from app.orders import warehouse as warehouse_api
from app.orders import delivery as delivery_api
from app.chats import replies as chat_replies
from app.notify import push as push_api
from app.notify import staff_notify
from app.pricing import router as pricing_router
from app.suppliers import crocus_api, photos as supplier_photos

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
from app.notify.telegram import install_log_redaction  # noqa: E402

install_log_redaction()  # токены ботов не попадают в логи API (был инцидент через логи httpx)
log = logging.getLogger("app")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # фоновые задачи при старте: синхронизация сайта и лёгкие размеры фото видов
    tasks = [asyncio.create_task(site_router.sync_on_start()), asyncio.create_task(catalog_images.prepare_library())]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(
    lifespan=lifespan,
    title="Актуальный прайс API",
    docs_url="/api/docs" if settings.env == "dev" else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if settings.env == "dev" else None,
)

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse({"detail": "Внутренняя ошибка сервера"}, status_code=500)


@app.get("/api/health")
async def health():
    return {"ok": True}


@app.post("/api/diag/kb", dependencies=[rate_limit("diag", 40, 600)])
async def diag_kb(request: Request):
    """Замеры экрана с телефона при открытой клавиатуре в чате (разбор, почему поле ввода уходит под клавиатуру).
    Только числа и короткие строки, последние 200 записей на неделю."""
    import json as _json
    try:
        raw = await request.json()
    except Exception:
        return {"ok": False}
    if not isinstance(raw, dict):
        return {"ok": False}
    clean = {str(k)[:24]: (v if isinstance(v, (int, float, bool)) or v is None else str(v)[:160]) for k, v in list(raw.items())[:40]}
    r = get_redis()
    await r.lpush("diag:kb", _json.dumps(clean, ensure_ascii=False))
    await r.ltrim("diag:kb", 0, 199)
    await r.expire("diag:kb", 7 * 86400)
    return {"ok": True}


# ---------- Проверка связи (страница /net): скачать и отправить данные разного размера, замерить, где обрывается.
# Нужна, чтобы отличить «слабый сигнал» от обрыва соединения по пути (оператор режет крупные ответы).
_NET_BLOB: bytes | None = None


@app.get("/api/diag/blob", dependencies=[rate_limit("diag-net", 40, 600)])  # проверка — 9 запросов
async def diag_blob(kb: int = 16):
    """Случайные байты заданного размера (без сжатия и кэша)."""
    from fastapi.responses import Response
    global _NET_BLOB
    if _NET_BLOB is None:
        _NET_BLOB = os.urandom(1024 * 1024)
    n = max(1, min(kb, 1024)) * 1024  # страница проверки берёт до 1 МБ; больше — лишь трафик для злоупотреблений
    return Response(_NET_BLOB[:n], media_type="application/octet-stream",
                    headers={"Cache-Control": "no-store", "Content-Encoding": "identity"})


@app.post("/api/diag/sink", dependencies=[rate_limit("diag-net", 40, 600)])
async def diag_sink(request: Request):
    """Принять тело (до 2 МБ) и выбросить — проверка отправки фото."""
    got = 0
    async for chunk in request.stream():
        got += len(chunk)
        if got > 2 * 1024 * 1024:
            break
    return {"got": got}


@app.post("/api/diag/net", dependencies=[rate_limit("diag", 40, 600)])
async def diag_net(request: Request):
    """Итог проверки связи с телефона: размеры, время, где оборвалось. Последние 200 записей на 2 недели."""
    import json as _json
    try:
        raw = await request.json()
    except Exception:
        return {"ok": False}
    if not isinstance(raw, dict):
        return {"ok": False}
    raw["ip_hint"] = (request.headers.get("x-real-ip") or "").rsplit(".", 1)[0] + ".x"  # X-Real-IP ставит nginx, X-Forwarded-For подделывается
    raw["ua"] = (request.headers.get("user-agent") or "")[:200]
    txt = _json.dumps(raw, ensure_ascii=False)[:8000]
    r = get_redis()
    await r.lpush("diag:net", txt)
    await r.ltrim("diag:net", 0, 199)
    await r.expire("diag:net", 14 * 86400)
    return {"ok": True}


app.include_router(auth_router.router)
app.include_router(auth_router.me_router)
app.include_router(staff_router.router)
app.include_router(catalog_public.router)
app.include_router(pricing_router.router)
app.include_router(pricing_router.products_router)
app.include_router(orders_router.router)
app.include_router(orders_changes.router)
app.include_router(orders_changes.admin_router)
app.include_router(orgs_api.me)
app.include_router(orgs_api.invite)
app.include_router(orgs_api.admin)
app.include_router(orders_cart.router)
app.include_router(orders_merge.router)
app.include_router(orders_feedback.router)
app.include_router(mailing_router.router)
app.include_router(mailing_router.public)
app.include_router(brand_router.router)
app.include_router(modules_router.router)
app.include_router(texts_api.router)
app.include_router(maxbot.router)
app.include_router(backups_router.router)
app.include_router(orders_admin.router)
app.include_router(orders_team.router)
app.include_router(orders_work.router)
app.include_router(preorder_api.router)
app.include_router(warehouse_api.router)
app.include_router(delivery_api.me_router)
app.include_router(delivery_api.admin_router)
app.include_router(delivery_api.public_router)
app.include_router(chat_replies.router)
app.include_router(push_api.router)
app.include_router(staff_notify.router)
app.include_router(chats_router.router)
app.include_router(chats_router.me)
app.include_router(notify_router.router)
app.include_router(notify_router.admin_router)
app.include_router(integrations_api.router)
app.include_router(staff_router.staff_admin)
app.include_router(staff_router.invite_router)
app.include_router(dev_users.router)
app.include_router(dev_settings.router)
app.include_router(crocus_api.router)
app.include_router(supplier_photos.router)
app.include_router(catalog_admin.router)
app.include_router(setup_router.router)
app.include_router(site_router.router)
