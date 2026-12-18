"""Модуль «Цветы»: разбор названий цветочного прайса — сокращения, длина стебля, вид, подкатегории."""
import re

from app.catalog.text import norm
from app.modules.flowers.species import COLOR_WORDS, SPECIES, classify, detect_color, image_key  # noqa: F401

# Сокращения в названиях поставщиков
ABBR = {"куст": "кустовая", "станд": "стандартная", "одн": "одноголовая", "хриз": "хризантема"}


def expand(name: str) -> str:
    return " ".join(ABBR.get(norm(w), w) for w in name.split())


def length_from_name(name: str) -> tuple[int | None, str]:
    """«ATOMIC 50» / «ATOMIC 50 см» → (50, «ATOMIC»): длина стебля 30–200 см в конце названия."""
    m = re.search(r"(\d{2,3})\s*см\b", name, re.I) or re.search(r"\s(\d{2,3})\s*$", name)
    if m and 30 <= int(m.group(1)) <= 200:
        return int(m.group(1)), (name[:m.start()] + name[m.end():]).strip()
    return None, name


# Подкатегории: (вид, регулярка по «группа + название», подкатегория, родитель). Первое совпадение побеждает.
# Плантации эквадорской розы; кустовая «субати» и всё с «кения» — кенийская роза; «голландия» — голландская кустовая.
SUBCATEGORIES = [
    (("rose", "rose_spray"), r"ред\s*ленс|red\s*lens", "Ред Ленс", "Роза кенийская"),
    (("rose", "rose_spray"), r"субб?ати|subati", "Субати", "Роза кенийская"),
    (("rose", "rose_spray"), r"голд?е?н\s*тулип|golden\s*tulip", "Голден Тулип", "Роза кенийская"),
    (("rose", "rose_spray"), r"кени", "Роза кенийская", "Розы"),
    (("rose_spray",), r"голланд", "Голландская", "Роза кустовая"),
    (("rose_spray",), r"экуанро[сз]", "Экуанрос", "Роза кустовая"),
    (("rose",), r"экуанро[сз]", "Экуанрос", "Роза эквадорская"),
    (("rose",), r"стар\s*роз", "Стар Розес", "Роза эквадорская"),
    (("rose",), r"\bимпорт", "Импорт", "Роза эквадорская"),
    (("rose",), r"\bтерра\b", "Терра", "Роза эквадорская"),
    (("rose",), r"ан+и\s*роз|anni?\s*roses", "Аннирозес", "Роза эквадорская"),
    (("lily_asiatic", "lily_oriental", "lily_longiflorum"), r"азиат", "Азиатские", "Лилии"),
    (("lily_asiatic", "lily_oriental", "lily_longiflorum"), r"\bевро", "Евро", "Лилии"),
]


def category_path(species: str | None, text: str) -> tuple[str, str | None] | None:
    """(категория, родитель) для вида и текста строки прайса; None — вид неизвестен."""
    if not species:
        return None
    t = norm(text)
    for kinds, rx, name, parent in SUBCATEGORIES:
        if species in kinds and re.search(rx, t):
            return name, parent
    return SPECIES[species][1], None
