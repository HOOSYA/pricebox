"""Аватарки клиентов из Telegram, MAX и VK — для чатов и карточек в админке.

Фото забираем один раз фоновой задачей и храним у себя (маленький квадрат WebP): ссылки мессенджеров живут
недолго, а t.me на части сетей недоступен. Сменилось фото в мессенджере — при следующем входе придёт новая
ссылка, и картинка обновится сама.
"""
import hashlib
import io
import logging
import os

import httpx
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.catalog.public import media_url
from app.core.deps import get_redis
from app.models import AuthIdentity

log = logging.getLogger("avatars")
MEDIA_DIR = "/data/media"
SIDE = 160
ORDER = {"telegram": 0, "max": 1, "vk": 2}  # чьё фото показывать, если входов несколько


def _src(i: AuthIdentity) -> str | None:
    d = i.data or {}
    u = d.get("photo_url") or d.get("avatar")
    return u if isinstance(u, str) and u.startswith("https://") else None


def _best(idents: list[AuthIdentity]) -> AuthIdentity | None:
    have = [i for i in idents if _src(i)]
    return min(have, key=lambda i: (ORDER.get(i.provider, 9), i.id)) if have else None


async def urls(db, customer_ids) -> dict[int, str | None]:
    """{клиент: адрес аватарки или None}. Чего ещё нет — ставит в очередь на загрузку."""
    ids = [c for c in set(customer_ids) if c]
    if not ids:
        return {}
    rows = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id.in_(ids), AuthIdentity.provider.in_(list(ORDER))))).scalars().all()
    by: dict[int, list[AuthIdentity]] = {}
    for i in rows:
        by.setdefault(i.customer_id, []).append(i)
    out: dict[int, str | None] = {}
    todo = []
    for cid, idents in by.items():
        i = _best(idents)
        if not i:
            continue
        d = i.data or {}
        if d.get("av_src") == _src(i):
            out[cid] = d.get("av")
        else:
            todo.append(cid)
    if todo:
        from app.core.queue import enqueue

        r = get_redis()
        for cid in todo:
            if await r.set(f"av:{cid}", 1, nx=True, ex=6 * 3600):
                try:
                    await enqueue("fetch_avatar", cid)
                except Exception:  # noqa: BLE001 — без аватарки чат работает, покажем инициалы
                    pass
    return out


async def fetch(db, customer_id: int) -> str | None:
    idents = (await db.execute(select(AuthIdentity).where(
        AuthIdentity.customer_id == customer_id, AuthIdentity.provider.in_(list(ORDER))))).scalars().all()
    i = _best(list(idents))
    if not i:
        return None
    src = _src(i)
    url = None
    from app.notify.telegram import get_limited

    content = b""
    try:  # потоком и не больше 5 МБ: огромный «аватар» не займёт память воркера
        content = await get_limited(src, limit=5 * 1024 * 1024, timeout=15, follow_redirects=True)
    except httpx.HTTPStatusError:
        pass  # ссылка устарела — запомним, чтобы не ходить снова
    except httpx.HTTPError as e:  # сеть: попробуем снова в следующий раз (через 6 ч)
        log.info("аватарка клиента %s: нет связи (%s)", customer_id, type(e).__name__)
        return None
    except ValueError:
        log.info("аватарка клиента %s: файл слишком большой", customer_id)
    try:
        if content:
            im = Image.open(io.BytesIO(content))  # SVG (заглушка Telegram «нет фото») сюда не пройдёт
            im.load()
            im = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (SIDE, SIDE), Image.LANCZOS)
            rel = f"t{i.tenant_id}/av"
            os.makedirs(os.path.join(MEDIA_DIR, rel), exist_ok=True)
            name = f"{i.id}-{hashlib.sha256(src.encode()).hexdigest()[:16]}.webp"
            im.save(os.path.join(MEDIA_DIR, rel, name), "WEBP", quality=80)
            url = media_url(f"uploads/{rel}/{name}")
    except Exception as e:  # noqa: BLE001
        log.info("аватарка клиента %s не загружена: %s", customer_id, type(e).__name__)
    i.data = {**(i.data or {}), "av": url, "av_src": src}
    flag_modified(i, "data")
    await db.commit()
    return url
