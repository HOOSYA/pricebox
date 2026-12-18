"""Память ручных категорий. Менеджер поправил категорию карточки — запоминаем это для сорта (вид + сорт без чисел;
без вида — название без чисел). Новые позиции того же сорта в следующих прайсах сразу попадают туда же,
а соседние карточки этого сорта (другая длина), которые руками не трогали, переезжают вместе с исправленной."""
import re

from app.catalog.text import norm

KEY = "category_memory"
LIMIT = 2000


def _strip(s: str | None) -> str:
    return " ".join(w for w in re.sub(r"\d+", " ", norm(s or "")).split() if w not in ("см", "cm"))


def key_of(species: str | None, variety_norm: str | None, name_norm: str | None) -> str | None:
    if species:
        return f"{species}|{_strip(variety_norm)}"
    n = _strip(name_norm)
    return f"n|{n}" if n else None


def key_of_product(p) -> str | None:
    a = p.attributes or {}
    return key_of(a.get("species"), a.get("variety_norm"), a.get("name_norm") or (p.aliases or [p.title])[0])


def recall(tenant, key: str | None, valid: set[int]) -> list[int]:
    if not key:
        return []
    ids = ((tenant.settings or {}).get(KEY) or {}).get(key) or []
    return [i for i in ids if i in valid]


def remember(tenant, key: str | None, ids: list[int]) -> None:
    if not key:
        return
    s = dict(tenant.settings or {})
    mem = dict(s.get(KEY) or {})
    mem.pop(key, None)
    mem[key] = list(ids)
    while len(mem) > LIMIT:
        mem.pop(next(iter(mem)))
    s[KEY] = mem
    tenant.settings = s
