"""Нормализация текста для поиска и сопоставления: регистр, ё, пунктуация, транслитерация латиницы в кириллицу."""
import re

_LAT2CYR = [
    ("shch", "щ"), ("sch", "щ"), ("ch", "ч"), ("sh", "ш"), ("zh", "ж"), ("kh", "х"), ("ts", "ц"),
    ("yu", "ю"), ("ya", "я"), ("yo", "ё"), ("ee", "и"), ("oo", "у"), ("ph", "ф"), ("th", "т"),
    ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "х"),
    ("i", "и"), ("j", "дж"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"),
    ("q", "к"), ("r", "р"), ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "кс"),
    ("y", "и"), ("z", "з"),
]


def norm(s: str | None) -> str:
    s = (s or "").lower().replace("ё", "е")
    s = re.sub(r"[´`'’\"«»]", "", s)
    s = re.sub(r"[^0-9a-zа-я]+", " ", s)
    return " ".join(s.split())


def translit(s: str) -> str:
    """Грубая фонетическая транслитерация латиницы: RED PIANO → ред пиано. Для поиска и fuzzy-сравнения."""
    out = norm(s)
    for lat, cyr in _LAT2CYR:
        out = out.replace(lat, cyr)
    return out


def search_text(*parts: str | None) -> str:
    base = " ".join(norm(p) for p in parts if p)
    tl = translit(base)
    return base if tl == base else f"{base} {tl}"
