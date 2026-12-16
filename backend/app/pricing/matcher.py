"""Сопоставление строк прайса с карточками каталога.

Уровни уверенности (0–100):
  100  — решение из базы сопоставлений (ручное, «запомнить»)
  99   — тот же код поставщика, что у карточки в прошлом прайсе, и совпадает название (вид, сорт, цвет, длина)
Поставщик может переназначать коды между прайсами (код «статицы розовой» становится кодом «статицы синей»),
поэтому один код без совпадения названия ничего не решает: строка сопоставляется как обычно, по названию.
  ≤ 94 — эвристика, если не выполнены жёсткие условия автосопоставления
Автосопоставление (≥ порога auto) возможно, только если совпали вид, сорт и длина —
похожести названия недостаточно.
"""
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from app.catalog.text import norm, translit
from app.pricing.normalize import Parsed


@dataclass
class ProductRef:
    id: int
    title: str
    species: str | None
    variety_norm: str
    line: str
    name_norm: str
    stem_length_cm: int | None
    pack_qty: int | None
    supplier_code: str | None  # код в последнем опубликованном прайсе


@dataclass
class Match:
    product_id: int | None
    confidence: int
    reasons: dict = field(default_factory=dict)
    alternatives: list[tuple[int, int]] = field(default_factory=list)  # (product_id, score)


def product_ref(p, supplier_code: str | None) -> ProductRef:
    a = p.attributes or {}
    return ProductRef(
        id=p.id, title=p.title, species=a.get("species"),
        variety_norm=a.get("variety_norm") or translit(p.variety or ""), line=a.get("line") or "",
        name_norm=a.get("name_norm") or norm(p.title),
        stem_length_cm=p.stem_length_cm, pack_qty=p.pack_qty, supplier_code=supplier_code,
    )


def same_name(a: str, b: str) -> bool:
    """Одно и то же название с точностью до порядка слов, транслитерации и опечатки в слове
    («роза ред наоми» = «роза red naomi»). Сравниваются слова, а не строка целиком: в длинном названии
    одно другое слово («балтика белая» / «балтика желтая») — уже другой товар."""
    if not (a and b):
        return False
    ta, tb = sorted(translit(a).split()), sorted(translit(b).split())
    return len(ta) == len(tb) and all(x == y or fuzz.ratio(x, y) >= 90 for x, y in zip(ta, tb))


def score(parsed: Parsed, code: str | None, p: ProductRef) -> tuple[int, dict]:
    r: dict = {}
    species_ok = not parsed.species or not p.species or parsed.species == p.species
    length_ok = parsed.stem_length_cm == p.stem_length_cm
    r["species"] = "ok" if species_ok else "differs"
    r["length"] = "ok" if length_ok else f"{p.stem_length_cm} → {parsed.stem_length_cm}"

    if code and p.supplier_code and code == p.supplier_code:
        if species_ok and length_ok and same_name(parsed.name_norm, p.name_norm):
            r["code"] = "same"
            return 99, r
        r["code"] = "same, другое название"  # код переназначен поставщиком — решаем по названию
    if not species_ok:
        return 0, r

    a, b = parsed.variety_norm, p.variety_norm
    # token_sort, а не token_set: «стандартная» ≠ «стандартная белая»
    variety = fuzz.token_sort_ratio(a, b) if a and b else (50 if not a and not b else 30)
    line_ok = not parsed.line or not p.line or parsed.line == p.line
    r["line"] = "ok" if line_ok else f"{p.line} → {parsed.line}"
    name = fuzz.token_set_ratio(translit(parsed.name_norm), translit(p.name_norm))
    pack = 100 if parsed.pack_qty == p.pack_qty else 60
    r.update(variety=round(variety), name=round(name), pack="ok" if pack == 100 else f"{p.pack_qty} → {parsed.pack_qty}")

    s = 0.6 * variety + 0.25 * name + 0.15 * pack
    if not length_ok:
        # Разная длина — разные товары (50 см и 70 см одного сорта — отдельные позиции)
        s = min(s, 55)
    if not line_ok:
        s = min(s, 79)  # другая линейка поставщика («экуанрос» / «стар розес») — только ручное решение
    hard = species_ok and parsed.species and length_ok and line_ok and variety >= 95 and a
    # Название слово в слово, та же длина и фасовка — тот же товар и без справочника видов
    exact = parsed.name_norm and parsed.name_norm == p.name_norm and length_ok and line_ok and pack == 100
    if exact:
        r["name"] = "exact"
        return 98, r
    if not hard:
        s = min(s, 94)
    return int(round(min(s, 98))), r  # 100 — только запомненное решение, 99 — тот же код


def match_all(
    rows: list[tuple[str | None, Parsed]],
    products: list[ProductRef],
    memory: dict[str, int],
) -> list[Match]:
    """Сопоставить все строки. Одна карточка — не более одной строки (без дублей)."""
    by_species: dict[str | None, list[ProductRef]] = {}
    for p in products:
        by_species.setdefault(p.species, []).append(p)
    by_id = {p.id: p for p in products}

    proposals: list[list[tuple[int, int, dict]]] = []
    for code, parsed in rows:
        mem = memory.get(f"code:{code}") if code else None
        if mem and mem in by_id and not same_name(parsed.name_norm, by_id[mem].name_norm):
            mem = None  # запомненный код теперь у другого товара
        mem = mem or memory.get(f"name:{parsed.name_norm}")
        if mem and mem in by_id:
            proposals.append([(100, mem, {"memory": True})])
            continue
        pool = by_species.get(parsed.species, []) + (by_species.get(None, []) if parsed.species else products)
        scored = []
        for p in pool:
            sc, why = score(parsed, code, p)
            if sc >= 40:
                scored.append((sc, p.id, why))
        scored.sort(key=lambda x: (-x[0], x[1]))  # при равной уверенности — старшая карточка (меньший id)
        proposals.append(scored[:5])

    # Жадное назначение по убыванию уверенности: карточка достаётся лучшей строке
    order = sorted(range(len(rows)), key=lambda i: -(proposals[i][0][0] if proposals[i] else 0))
    taken: set[int] = set()
    result: list[Match | None] = [None] * len(rows)
    for i in order:
        chosen = None
        for sc, pid, why in proposals[i]:
            if pid not in taken:
                chosen = (sc, pid, why)
                break
        alts = [(pid, sc) for sc, pid, _ in proposals[i]]
        if chosen:
            sc, pid, why = chosen
            if proposals[i] and proposals[i][0][1] != pid:
                why = {**why, "note": "лучшая карточка уже занята другой строкой"}
                sc = min(sc, 79)
            taken.add(pid)
            result[i] = Match(pid, sc, why, alts)
        else:
            result[i] = Match(None, 0, {}, alts)
    return result  # type: ignore[return-value]


def decide(confidence: int, product_id: int | None, auto: int, review: int) -> str:
    """Решение по умолчанию: auto | new.

    Правило магазина: карточка обновляется только при полном совпадении (вид, линейка/плантация, сорт, длина,
    либо тот же код поставщика, либо запомненное решение). Похожие, но не совпавшие строки — новые карточки;
    старая карточка просто скрывается, если её нет в новом прайсе. Похожая карточка остаётся подсказкой
    (match_product_id) — менеджер может вручную привязать строку к ней."""
    if product_id and confidence >= auto:
        return "auto"
    return "new"
