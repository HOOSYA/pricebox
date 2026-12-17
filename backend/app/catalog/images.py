"""Размеры фото: что отдавать клиенту, чтобы каталог на телефоне не тянул лишние мегабайты.

Загруженное фото режется на thumb / md / card / full (WebP). md — для сетки каталога на телефоне
(две колонки по ~180 точек). Фото-база видов (library/photos/*.jpg, оригиналы по 100–400 КБ) режется
один раз при старте в общий каталог медиа и отдаётся теми же размерами.
"""
import asyncio
import io
import logging
import os

from PIL import Image, ImageOps

log = logging.getLogger(__name__)

MEDIA_DIR = "/data/media"
LIB_SRC = os.path.join(os.environ.get("LIBRARY_DIR", "/srv/library"), "photos")
LIB_OUT = "lib"  # /data/media/lib → /media/uploads/lib/
VARIANTS = {"thumb": (240, 300), "md": (420, 525), "card": (640, 800), "full": (1280, 1600)}
QUALITY = {"thumb": 74, "md": 72, "card": 78, "full": 82}
LIB_VARIANTS = ("thumb", "md", "card")
# порядок замены, если нужного размера нет (старое фото без md, фото вида)
FALLBACK = {"thumb": ("thumb", "md", "card"), "md": ("md", "card"), "card": ("card",), "full": ("full", "card")}

_lib_ready: set[str] = set()  # «photos/rose.jpg:md» — нарезка фото вида есть на диске


def encode(im: Image.Image, name: str) -> bytes:
    v = im.copy()
    v.thumbnail(VARIANTS[name], Image.LANCZOS)
    buf = io.BytesIO()
    v.save(buf, "WEBP", quality=QUALITY[name], method=4)  # method=6 втрое дольше при той же картинке
    return buf.getvalue()


def _lib_key(photo: str, name: str) -> str:
    stem = os.path.splitext(photo.replace("/", "__"))[0]
    return f"{LIB_OUT}/{stem}-{name}.webp"


def variant(variants: dict | None, storage_key: str, name: str) -> str:
    """Ключ файла нужного размера (или ближайшего, который есть)."""
    v = variants or {}
    for n in FALLBACK[name]:
        if v.get(n):
            return v[n]
    if storage_key.startswith("library/") and name != "full":
        photo = storage_key[len("library/"):]
        for n in FALLBACK[name]:
            if f"{photo}:{n}" in _lib_ready:
                return "uploads/" + _lib_key(photo, n)
    return storage_key


def _cut_library() -> int:
    """Нарезать фото-базу видов (один раз: готовые файлы пропускаются)."""
    made = 0
    if not os.path.isdir(LIB_SRC):
        return 0
    os.makedirs(os.path.join(MEDIA_DIR, LIB_OUT), exist_ok=True)
    for fn in sorted(os.listdir(LIB_SRC)):
        if not fn.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            continue
        photo = f"photos/{fn}"
        todo = [n for n in LIB_VARIANTS if not os.path.exists(os.path.join(MEDIA_DIR, _lib_key(photo, n)))]
        if todo:
            try:
                with Image.open(os.path.join(LIB_SRC, fn)) as src:
                    im = ImageOps.exif_transpose(src).convert("RGB")
                for n in todo:
                    path = os.path.join(MEDIA_DIR, _lib_key(photo, n))
                    with open(path + ".tmp", "wb") as fh:
                        fh.write(encode(im, n))
                    os.replace(path + ".tmp", path)  # несколько процессов API — без полузаписанных файлов
                    made += 1
            except Exception:  # noqa: BLE001
                log.warning("фото вида %s не нарезано", fn, exc_info=True)
                continue
        for n in LIB_VARIANTS:
            if os.path.exists(os.path.join(MEDIA_DIR, _lib_key(photo, n))):
                _lib_ready.add(f"{photo}:{n}")
    return made


async def prepare_library() -> None:
    made = await asyncio.to_thread(_cut_library)
    if made:
        log.info("фото-база видов: нарезано %s файлов", made)


async def backfill_md(apply: bool) -> None:
    """Добавить размер md загруженным раньше фото (из full). Без --apply — только посчитать."""
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models import ProductImage

    async with SessionLocal() as db:
        rows = (await db.execute(select(ProductImage).where(ProductImage.is_placeholder.is_(False)))).scalars().all()
        need = [i for i in rows if (i.variants or {}).get("full") and not (i.variants or {}).get("md")]
        print(f"фото без размера md: {len(need)} из {len(rows)}")
        if not apply:
            return
        done: dict[str, str] = {}  # одно и то же фото у нескольких карточек — файл один
        for i in need:
            full = i.variants["full"]
            if full not in done:
                md = full.removesuffix("-full.webp") + "-md.webp"
                path = os.path.join(MEDIA_DIR, md[len("uploads/"):])
                if not os.path.exists(path):
                    with Image.open(os.path.join(MEDIA_DIR, full[len("uploads/"):])) as src:
                        data = encode(src.convert("RGB"), "md")
                    with open(path + ".tmp", "wb") as fh:
                        fh.write(data)
                    os.replace(path + ".tmp", path)
                done[full] = md
            i.variants = {**i.variants, "md": done[full]}
        await db.commit()
        print(f"готово: {len(need)} записей, файлов {len(done)}")
