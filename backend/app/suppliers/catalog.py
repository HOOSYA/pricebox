"""Нормализация каталога поставщика: своя категория по роду растения, отсев не-срезки, склейка партий.

Почему не группы сайта: у Crocus группа берётся из отдельного вида списка и местами съезжает
(гербера в «Эустоме», комнатная Hoya в «Калле»), часть групп по-голландски, а у Floriday почти всё
лежит в общей «Различные Цветущие Растения». Стандартное название VBN (``name_en``: «Gerbera …»,
«Rosa Spray …») или торговое сокращение (``Ge``, ``R Tr``, ``Chr G``) надёжно говорит, что это за цветок.
"""
import json
import re

# род (первое слово латинского названия, в нижнем регистре) → категория
_GENUS: dict[str, str] = {}


def _add(cat: str, *names: str) -> None:
    for n in names:
        _GENUS[n.lower()] = cat


_add("Роза", "rosa", "r")
_add("Хризантема", "chrysanthemum", "chr")
_add("Гербера", "gerbera", "ge", "gebera")
_add("Гвоздика", "dianthus", "di")
_add("Эустома", "eustoma", "eus", "lisianthus")
_add("Гипсофила", "gypsophila")
_add("Лимониум", "limonium", "lim", "goniolimon")
_add("Альстромерия", "alstroemeria", "alst", "alstr")
_add("Лилия", "lilium", "li")
_add("Тюльпан", "tulipa")
_add("Ранункулюс", "ranunculus", "ran", "ran...")
_add("Фрезия", "freesia", "fr")
_add("Калла", "zantedeschia", "zant")
_add("Цимбидиум", "cymbidium", "cymb")
_add("Орхидеи", "phalaenopsis", "phal", "vanda")
_add("Антуриум", "anthurium", "anth", "anth.")
_add("Гиппеаструм", "hippeastrum", "hipp")
_add("Хамелациум", "chamelaucium")
_add("Солидаго", "solidago")
_add("Краспедия", "craspedia")
_add("Эрингиум", "eryngium")
_add("Гиперикум", "hypericum", "hyp")
_add("Маттиола", "matthiola", "matth")
_add("Антирринум", "antirrhinum")
_add("Дельфиниум", "delphinium", "delph")
_add("Гортензия", "hydrangea")
_add("Пион", "paeonia")
_add("Гиацинт", "hyacinthus")
_add("Нарцисс", "narcissus")
_add("Ирис", "iris")
_add("Анемона", "anemone")
_add("Астильба", "astilbe")
_add("Астранция", "astrantia", "astr")
_add("Астра", "aster", "ast")
_add("Протея", "protea", "leucospermum", "leucadendron", "leucad", "leuco", "banksia", "brunia",
     "grevillea", "nutans", "phaenocoma")
_add("Клематис", "clematis", "clem")
_add("Морозник", "helleborus", "hell")
_add("Вероника", "veronica", "veron")
_add("Анигозантос", "anigozanthos")
_add("Скиммия", "skimmia", "pieris", "leucothoe")
_add("Озотамнус", "ozothamnus")
_add("Другие цветы", "trachelium", "bouvardia", "oxypetalum", "amaranthus", "scabiosa", "gloriosa", "nerine",
     "strelitzia", "gentiana", "moluccella", "tanacetum", "tana", "brassica", "brass", "ornithogalum", "agapanthus",
     "helianthus", "gladiolus", "leucanthemum", "sanguisorba", "campanula", "ammi", "daucus", "phlox", "achillea",
     "ageratum", "calendula", "celosia", "convallaria", "leucojum", "myos", "lepidium", "papaver", "euphorbia",
     "acacia", "genista", "lunaria", "gomphocarpus", "glycyrrhiza", "capsicum", "kochia", "thymus", "erica",
     "gossypium", "gos", "summer", "cut", "cutflowers", "lotus", "setaria")
_add("Эвкалипт", "eucalyptus")
_add("Зелень", "asparagus", "ruscus", "pistacia", "decoratiegroen", "greenery", "pittosporum", "danae", "hedera",
     "myrtus", "olea", "laurus", "senecio", "schinus", "photinia", "heteromeles", "myrica", "viscum", "cocculus",
     "kaaps", "corta", "cortaderia", "siergras", "miscanthus", "panicum", "chasmanthium", "chasmanth", "briza",
     "bamboe", "vaccinium", "ilex", "celas", "ornamental")
_add("Ветки", "betula", "salix", "corylus", "cornus", "magnolia", "prunus", "cherry", "syringa", "viburnum",
     "chaenomeles", "larix", "pinus", "alnus", "populus", "quercus", "fagus", "abies", "taxus", "juniperus",
     "cupressus", "chamaecyparis", "cryptomeria", "araucaria", "conifers", "ligustrum", "kastanje-tak",
     "grape-wood", "moss")
_add("Сухоцветы", "dried")
_add("Букеты", "mixed")

# не срезка: комнатные/горшечные растения, декор, услуги
_NOT_CUT = {
    "hoya", "alocasia", "peperomia", "livium", "philodendron", "phil", "calathea", "sansevieria", "syngonium",
    "dieffenbachia", "ctenanthe", "selaginella", "sarracenia", "cycas", "kalanchoe", "bromelia", "dracaena",
    "christmas", "heart", "sundries", "transportation", "bird", "showfruits", "lilacstump", "waxed", "date",
    "cucumis",
}
# метка горшка в названии: P24, Tp6, Kal16
_POT = re.compile(r"\b(?:p|tp|kal)\s?\d{1,2}\b", re.I)
_WORD = re.compile(r"[a-zа-яё.\-]+", re.I)


def _genus(it: dict) -> str:
    for src in (it.get("name_en"), it.get("name")):
        m = _WORD.search(src or "")
        if m:
            g = m.group(0).lower().rstrip(".")
            if g + "." in _GENUS:
                return g + "."
            return g
    return ""


def _sub(cat: str, it: dict) -> str:
    """Уточнение для роз, хризантем и гвоздик: одноголовые / кустовые."""
    s = f" {it.get('name_en') or ''} | {it.get('name') or ''} ".lower()
    if cat == "Роза":
        return "Роза кустовая" if (" spray" in s or " r tr " in s or s.lstrip().startswith("r tr ")) else "Роза"
    if cat == "Хризантема":
        if "santini" in s or re.search(r"\bchr s\b", s):
            return "Хризантема сантини"
        if "disbud" in s or re.search(r"\bchr g\b", s):
            return "Хризантема одноголовая"
        if "spray" in s or re.search(r"\bchr t\b", s):
            return "Хризантема кустовая"
        return "Хризантема"
    if cat == "Гвоздика":
        if "barbatus" in s or re.search(r"\bdi barb\b", s):
            return "Гвоздика барбатус"
        if "spray" in s or re.search(r"\bdi tr\b", s):
            return "Гвоздика кустовая"
    return cat


def categorize(it: dict) -> str | None:
    """Категория позиции по-русски; None — не срезка (горшечное, декор, услуга)."""
    g = _genus(it)
    if g in _NOT_CUT:
        return None
    if _POT.search(f"{it.get('name_en') or ''} {it.get('name') or ''}"):
        return None
    cat = _GENUS.get(g)
    if cat is None:
        return "Другое"
    return _sub(cat, it)


_LOT_FIELDS = ("id", "url", "packs", "stems", "group_site", "group_src", "group_code", "artgrps")  # группа сайта местами врёт


def _lot_key(it: dict) -> str:
    return json.dumps({k: v for k, v in it.items() if k not in _LOT_FIELDS}, sort_keys=True, ensure_ascii=False)


def normalize(items: list[dict]) -> list[dict]:
    """Категория вместо группы сайта, отсев не-срезки, склейка партий одного и того же товара.

    Партии склеиваются, только если совпадает ВСЁ, кроме кода партии и количества (название, фото, производитель,
    длина, цена, качество, характеристики, раздел): остаток складывается, коды партий — в ``lots``.
    Похожие, но не одинаковые позиции (другой сорт, фото, цена, длина) остаются отдельными.
    """
    out: list[dict] = []
    seen: dict[str, dict] = {}
    for src in items:
        cat = categorize(src)
        if cat is None:
            continue
        it = {**src, "group_site": src.get("group"), "group": cat}
        it.pop("lots", None)
        k = _lot_key(it)
        prev = seen.get(k)
        if prev is None:
            it["lots"] = [it["id"]]
            seen[k] = it
            out.append(it)
            continue
        if it["id"] in prev["lots"]:
            continue  # ровно та же партия второй раз
        prev["lots"].append(it["id"])
        for f in ("packs", "stems"):
            if prev.get(f) is not None and it.get(f) is not None:
                prev[f] += it[f]
            else:
                prev[f] = prev.get(f) if prev.get(f) is not None else it.get(f)
    return out
