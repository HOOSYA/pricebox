"""Свои фото карточек: общие для «родственных» карточек и в приоритете над фото вида.

Родственные карточки — один и тот же товар в разных позициях прайса: та же роза одного сорта
длиной 40, 50 и 60 см или карточка, созданная заново после смены названия у поставщика.
Снятое для одной из них фото подходит всем, поэтому:
- при загрузке фото можно сразу добавить родственным карточкам (те же файлы, без копий);
- новая карточка из прайса берёт свои фото родственной карточки, а не фото вида из библиотеки.
"""
import re

from rapidfuzz import fuzz
from sqlalchemy import func, select

from app.models import Product, ProductImage


def family_key(p: Product) -> tuple | None:
    """Вид + линейка + сорт; без сорта — нормализованное название без чисел (длины, разбанчовки)."""
    a = p.attributes or {}
    variety = _no_numbers(a.get("variety_norm") or "")  # без модуля «Цветы» длина остаётся в сорте: «голден 70»
    if variety:
        # Линейка поставщика («экуанрос» / «экуанрос премиум» / «стар розес») на фото не влияет: Kahala есть Kahala.
        # Сборные «микс» в разных линейках — разные букеты, их различаем по линейке.
        line = (a.get("line") or "") if GENERIC.intersection(variety.split()) else ""
        return ("v", a.get("species") or "", line, variety)
    name = _no_numbers(a.get("name_norm") or (p.title or "").lower())
    return ("n", name) if name else None


GENERIC = {"микс", "mix", "ассорти", "асорти", "mixed"}


def _no_numbers(s: str) -> str:
    return " ".join(re.sub(r"\d+", " ", s).replace(" см ", " ").split()).removesuffix(" см")


async def family(db, tenant_id: int, p: Product) -> list[Product]:
    """Родственные карточки (без самой карточки), по названию."""
    key = family_key(p)
    if not key:
        return []
    q = select(Product).where(Product.tenant_id == tenant_id, Product.id != p.id)
    attr = Product.attributes
    if key[0] == "v":
        # грубый отбор по виду и началу сорта (3 буквы — опечатка дальше не мешает), точно — same_family
        q = q.where(func.coalesce(attr["species"].astext, "") == key[1],
                    attr["variety_norm"].astext.like(key[3].split()[0][:3] + "%"))
    else:
        # грубый отбор в БД по первому слову, точная проверка — тем же family_key
        first = key[1].split()[0]
        q = q.where(func.lower(Product.title).like(f"{first}%"))
    rows = (await db.execute(q.order_by(Product.title, Product.id).limit(300))).scalars().all()
    return [x for x in rows if same_family(family_key(x), key)]


def same_family(a: tuple | None, b: tuple | None) -> bool:
    """Тот же сорт с точностью до опечатки в слове: «Candelight» у одной плантации = «Candlelight» у другой.
    Слова сравниваются по одному и их число должно совпасть: «мандала» ≠ «пинк мандала»."""
    if a == b:
        return a is not None
    if not a or not b or a[0] != "v" or b[0] != "v" or a[:3] != b[:3]:
        return False
    wa, wb = a[3].split(), b[3].split()
    return len(wa) == len(wb) and all(x == y or (min(len(x), len(y)) >= 5 and fuzz.ratio(x, y) >= 85) for x, y in zip(wa, wb))


def own(p: Product) -> list[ProductImage]:
    return [i for i in p.images if not i.is_placeholder]


def share(src: list[ProductImage], dst: Product, main: bool = False) -> int:
    """Добавить карточке те же фото (ссылки на те же файлы). Фото вида у неё убираются, первое своё — главное.
    main=True — новое фото становится главным и у карточки, где своё фото уже было (замена фото из списка)."""
    have = {i.storage_key: i for i in dst.images}
    new = [i for i in src if i.storage_key not in have]
    if main and src and src[0].storage_key in have:  # это фото уже есть — просто сделать главным
        for i in dst.images:
            i.is_main = i.storage_key == src[0].storage_key
    if not new:
        return 0
    had_own = bool(own(dst)) and not main
    if not had_own:
        for i in list(dst.images):
            if i.is_placeholder:
                dst.images.remove(i)
    if not had_own:
        for i in dst.images:
            i.is_main = False
    base = len(dst.images)
    for k, i in enumerate(new):
        dst.images.append(ProductImage(
            tenant_id=dst.tenant_id, product_id=dst.id, storage_key=i.storage_key, variants=dict(i.variants or {}),
            width=i.width, height=i.height, sort=base + k, is_main=not had_own and k == 0, is_placeholder=False,
        ))
    return len(new)


async def borrow(db, tenant_id: int, p: Product) -> bool:
    """Новой карточке — свои фото родственной (с самым свежим фото), вместо фото вида."""
    best, best_at = None, None
    for x in await family(db, tenant_id, p):
        mine = own(x)
        if mine:
            at = max(i.created_at for i in mine if i.created_at) if any(i.created_at for i in mine) else None
            if best is None or (at and (best_at is None or at > best_at)):
                best, best_at = x, at
    if not best:
        return False
    main = sorted(own(best), key=lambda i: (not i.is_main, i.sort))
    return share(main, p) > 0


async def file_in_use(db, key: str) -> bool:
    return bool((await db.execute(select(func.count()).select_from(ProductImage)
                                  .where(ProductImage.storage_key == key))).scalar())
