"""Разбор строки прайса в характеристики товара.

Правило: только то, что явно есть в данных. Длина — число 30–200 в конце названия или «NN см»;
цвет — явное слово цвета; страна — явное название страны. Ничего не выдумываем.
Отраслевые правила (сокращения, вид, длина из названия) — в модуле: точка встраивания parse.
"""
import re
from dataclasses import asdict, dataclass

from app.catalog.text import norm, translit
from app.pricing.parser import RawItem

COUNTRIES = {
    "эквадор": "Эквадор", "ecuador": "Эквадор", "колумбия": "Колумбия", "colombia": "Колумбия",
    "кения": "Кения", "kenya": "Кения", "голландия": "Нидерланды", "нидерланды": "Нидерланды",
    "holland": "Нидерланды", "израиль": "Израиль", "италия": "Италия", "россия": "Россия",
    "эфиопия": "Эфиопия", "китай": "Китай", "турция": "Турция", "испания": "Испания",
}


# Служебные слова групп прайса — не часть названия товара (модуль может добавить свои: parse.group_noise)
GROUP_NOISE = {"группа"}


@dataclass
class Parsed:
    title: str
    kind: str | None  # вид товара из справочника модуля («Роза» у «Цветов»)
    species: str | None  # ключ вида в справочнике модуля
    image_key: str | None
    variety: str | None
    variety_norm: str  # для сравнения: транслит названия без слов группы и длины
    line: str  # линейка/группа поставщика — часть идентичности товара
    stem_length_cm: int | None  # длина товара, см (историческое имя поля)
    pack_qty: int | None
    price_unit: str
    price_per_stem: float | None  # цена за единицу (штуку, стебель…) — историческое имя поля
    price_per_pack: float | None
    color: str | None
    country: str | None
    name_norm: str  # нормализованное полное название — ключ памяти сопоставлений

    def dict(self):
        return asdict(self)


PACK_TAIL = re.compile(r"\s*(\d{1,3})\s*(?:шт|ст|стеб)\.?\s*(?:/?\s*(?:уп|банч|бан)\.?)?\s*$", re.I)


def _pack_tail(name: str) -> tuple[int | None, str]:
    """«RED PIANO 50 10шт» → (10, «RED PIANO 50»)."""
    m = PACK_TAIL.search(name)
    if m:
        return int(m.group(1)), name[:m.start()].strip()
    return None, name


def _pretty(word: str) -> str:
    # «ATOMIC» → «Atomic»; русские слова — как есть
    return word.capitalize() if word.isupper() and len(word) > 2 and re.match(r"[A-Z]", word) else word


def parse_item(it: RawItem, ext=None) -> Parsed:
    """ext — разбор отраслевого модуля (точка встраивания parse, см. app.modules): сокращения, длина из названия,
    вид и фото из справочника, цвет. Без модуля — только то, что явно есть в колонках прайса."""
    name = ext.expand(it.name) if ext else it.name
    tail_qty, name_wo_pack = _pack_tail(name)
    length, rest = (it.length, name_wo_pack) if it.length or not ext else ext.length_from_name(name_wo_pack)
    full = f"{it.group or ''} {name}"
    species, kind, img = ext.classify(name, full) if ext else (None, None, None)
    noise = GROUP_NOISE | (ext.group_noise if ext else set())

    # Сорт: название без префикса группы и без длины («группа ATOMIC 50» → «ATOMIC»)
    variety = it.variety
    if not variety:
        v = rest
        if it.group and norm(v).startswith(norm(it.group)):
            v = v[len(it.group):].strip()
        variety = v.strip(" ,.-")[:200] or None
    color = it.color or (ext.color(name) if ext else None)
    country = it.country
    if not country:
        for w in norm(full).split():
            if w in COUNTRIES:
                country = COUNTRIES[w]
                break

    # Ключ сравнения: название без слов группы и длины, в транслите («группа ATOMIC 50» → «атомик»)
    group_words = set(norm(it.group or "").split())
    core = [w for w in norm(rest).split() if w not in group_words and w not in noise]
    if not core:
        core = [w for w in norm(rest).split() if w not in noise]
    vn = translit(" ".join(core))
    line = " ".join(w for w in norm(it.group or "").split() if w not in noise)
    if line and ext and species:
        # Заголовок чужого вида (статица под «Роза Экуанрос Премиум» — ошибка в прайсе) — не линейка этой позиции,
        # иначе в следующем прайсе под правильным заголовком «линейка» не совпадёт и появится дубль карточки
        g_species = ext.classify(it.group or "", it.group or "")[0]
        if g_species and g_species != species:
            line = ""

    qty = it.pack_qty or tail_qty  # разбанчовка из колонки, иначе явное «10шт» в названии
    ps, pp = it.price_stem, it.price_pack
    if ps is None and pp is not None and qty:
        ps = round(pp / qty, 2)
    if pp is None and ps is not None and qty:
        pp = round(ps * qty, 2)
    # единица продажи: штука, упаковка; без разбанчовки модуль может назвать свою единицу (стебель)
    unit = "piece" if qty == 1 or (not qty and not (ext and ext.unit_without_pack)) else ("pack" if qty else ext.unit_without_pack)

    # Название карточки — слова прайса без служебных слов групп и повторов
    words = []
    for w in rest.split():
        if norm(w) in noise or (words and norm(words[-1]) == norm(w)):
            continue
        words.append(_pretty(w))
    title = " ".join(words) or rest
    title = title[:1].upper() + title[1:]
    if length and ext and ext.title_with_length:
        title = f"{title} {length} см"
    return Parsed(
        title=title[:300], kind=(kind or None) and kind[:120], species=species, image_key=img, variety=variety, variety_norm=vn, line=line,
        stem_length_cm=length, pack_qty=qty, price_unit=unit, price_per_stem=ps, price_per_pack=pp,
        color=color, country=country, name_norm=norm(name),
    )


def guess_categories(parsed: Parsed, group: str | None, name: str, categories: list, ext=None) -> tuple[list[int], bool]:
    """Категории по виду (с подкатегориями) или по ключевым словам. Возвращает (ids, уверенно ли).
    Без «Прочего»: если вид не распознан и ключевых слов нет — товар остаётся без категории (виден в «Все»)."""
    path = None
    if parsed.species and ext:  # вид знает только отраслевой модуль
        path = ext.category_path(parsed.species, f"{group or ''} {name}")
    if path:
        cat_name, parent_name = path
        parent = next((c for c in categories if c.name == parent_name), None) if parent_name else None
        same = [c for c in categories if c.name == cat_name]
        c = (next((c for c in same if c.parent_id == parent.id), None) if parent
             else None if parent_name else next(iter(sorted(same, key=lambda c: c.parent_id is not None)), None))
        if c:
            return [c.id], True
        if parent:
            return [parent.id], True
    # по ключевым словам категорий из админки: сначала по самому названию, группа прайса — только если в названии
    # ничего нет (иначе «экзотика каланхое» под заголовком «роза экуанрос премиум» уезжала в «Экуанрос»)
    for text in (norm(name), norm(f"{group or ''} {name}")):
        best, best_len = None, 0
        for c in categories:
            for kw in c.match_keywords or []:
                k = norm(kw)
                if k and k in text and len(k) > best_len:
                    best, best_len = c, len(k)
        if best:
            return [best.id], True
    return [], False
