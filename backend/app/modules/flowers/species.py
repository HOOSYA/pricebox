"""Справочник видов для фото-базы каталога.

key -> (название для карточки, категория каталога, поисковый запрос Commons)
COLORS: для каких видов подбираем отдельные фото по цвету.
RULES: правила привязки строки прайса к виду (первое совпадение побеждает).
"""
import re

SPECIES = {
    # --- основные цветы ---
    "rose":               ("Роза", "Роза эквадорская", "Rosa cut flower bouquet roses"),
    "rose_spray":         ("Роза кустовая", "Роза кустовая", "spray rose Rosa multiflora flowers bunch"),
    "carnation":          ("Гвоздика", "Гвоздики стандартные", "Dianthus caryophyllus flower"),
    "carnation_spray":    ("Гвоздика кустовая", "Гвоздики кустовые", "spray carnation Dianthus"),
    "dianthus_barbatus":  ("Гвоздика бородатая", "Гвоздики стандартные", "Dianthus barbatus green ball"),
    "alstroemeria":       ("Альстромерия", "Альстромерии", "Alstroemeria flower"),
    "amaryllis":          ("Амариллис", "Амариллисы", "Hippeastrum flower"),
    "astilbe":            ("Астильба", "Экзотические цветы", "Astilbe flowers"),
    "brassica":           ("Брассика", "Экзотические цветы", "ornamental kale Brassica oleracea flowering"),
    "gerbera":            ("Гербера", "Герберы", "Gerbera jamesonii flower"),
    "gerbera_mini":       ("Гербера мини", "Герберы", "Gerbera flower pink"),
    "hyacinth":           ("Гиацинт", "Тюльпаны / Гиацинты", "Hyacinthus orientalis flower"),
    "hypericum":          ("Гиперикум", "Экзотические цветы", "Hypericum androsaemum berries"),
    "gypsophila":         ("Гипсофила", "Гипсофила", "Gypsophila paniculata"),
    "hydrangea":          ("Гортензия", "Гортензии", "Hydrangea macrophylla flower head"),
    "delphinium":         ("Дельфиниум", "Экзотические цветы", "Delphinium flowers blue"),
    "iris":               ("Ирис", "Ирисы", "Iris hollandica"),
    "calla":              ("Калла", "Каллы", "Zantedeschia flower"),
    "kalanchoe":          ("Каланхое", "Экзотические цветы", "Kalanchoe blossfeldiana flowers"),
    "sunflower":          ("Подсолнух", "Подсолнухи", "Helianthus annuus sunflower"),
    "lily_asiatic":       ("Лилия азиатская", "Лилии", "Asiatic lily flower Lilium"),
    "lily_oriental":      ("Лилия восточная", "Лилии", "Lilium oriental hybrid flower"),
    "lily_longiflorum":   ("Лилия лонгифлорум", "Лилии", "Lilium longiflorum"),
    "limonium":           ("Лимониум", "Статица и лимониум", "Limonium flowers"),
    "statice":            ("Статица", "Статица и лимониум", "Limonium sinuatum"),
    "matricaria":         ("Матрикария", "Матрикария", "Tanacetum parthenium flowers"),
    "matthiola":          ("Маттиола", "Маттиола", "Matthiola incana"),
    "orchid":             ("Орхидея цимбидиум", "Орхидеи", "Cymbidium flowers"),
    "peony":              ("Пион", "Пионы", "Paeonia lactiflora flower"),
    "ranunculus":         ("Ранункулюс", "Ранункулюсы", "Ranunculus asiaticus flower"),
    "solidago":           ("Солидаго", "Зелень и декоративные растения", "Solidago canadensis"),
    "trachelium":         ("Трахелиум", "Экзотические цветы", "Trachelium caeruleum"),
    "tulip":              ("Тюльпан", "Тюльпаны / Гиацинты", "Tulipa flower red"),
    "freesia":            ("Фрезия", "Экзотические цветы", "Freesia flowers"),
    "chamelaucium":       ("Хамелациум", "Экзотические цветы", "Chamelaucium uncinatum"),
    "chrysanthemum_spray":   ("Хризантема кустовая", "Хризантемы кустовые", "Chrysanthemum spray flowers"),
    "chrysanthemum_santini": ("Хризантема сантини", "Сантини", "pompon chrysanthemum small"),
    "chrysanthemum_single":  ("Хризантема одноголовая", "Хризантемы одноголовые", "Chrysanthemum morifolium large flower"),
    "eustoma":            ("Эустома", "Эустомы", "Eustoma grandiflorum"),
    # --- экзотика ---
    "agapanthus":   ("Агапантус", "Экзотические цветы", "Agapanthus flower"),
    "ammi":         ("Амми", "Экзотические цветы", "Ammi majus"),
    "aster":        ("Астра", "Экзотические цветы", "Callistephus chinensis"),
    "banksia":      ("Банксия", "Экзотические цветы", "Banksia flower"),
    "bupleurum":    ("Буплерум", "Экзотические цветы", "Bupleurum rotundifolium"),
    "viburnum_berry":  ("Вибурнум с ягодами", "Экзотические цветы", "Viburnum opulus berries"),
    "viburnum_roseum": ("Вибурнум розеум", "Экзотические цветы", "Viburnum opulus Roseum"),
    "ilex":         ("Илекс", "Экзотические цветы", "Ilex verticillata berries"),
    "quercus":      ("Кверкус", "Зелень и декоративные растения", "Quercus leaves branch autumn"),
    "corylus":      ("Корилус", "Зелень и декоративные растения", "Corylus avellana Contorta"),
    "craspedia":    ("Краспедия", "Экзотические цветы", "Craspedia globosa"),
    "crocosmia":    ("Крокосмия", "Экзотические цветы", "Crocosmia flowers"),
    "leucospermum": ("Леукоспермум", "Экзотические цветы", "Leucospermum flower"),
    "moluccella":   ("Молюцелла", "Экзотические цветы", "Moluccella laevis"),
    "nerine":       ("Нерине", "Экзотические цветы", "Nerine bowdenii"),
    "oxypetalum":   ("Оксипеталум", "Экзотические цветы", "Oxypetalum coeruleum"),
    "ornithogalum": ("Орнитогалум", "Экзотические цветы", "Ornithogalum thyrsoides"),
    "panicum":      ("Паникум", "Зелень и декоративные растения", "Panicum virgatum"),
    "protea":       ("Протея", "Экзотические цветы", "Protea flower"),
    "salix":        ("Саликс", "Зелень и декоративные растения", "Salix catkins branch"),
    "sanguisorba":  ("Сангвисорба", "Экзотические цветы", "Sanguisorba officinalis"),
    "leucadendron": ("Леукадендрон «Сафари»", "Экзотические цветы", "Leucadendron Safari Sunset"),
    "skimmia":      ("Скиммия", "Экзотические цветы", "Skimmia japonica Rubella"),
    "strelitzia":   ("Стрелиция", "Экзотические цветы", "Strelitzia reginae flower"),
    "thlaspi":      ("Тласпи", "Зелень и декоративные растения", "Thlaspi arvense seed pods"),
    "helleborus":   ("Хеллеборус", "Экзотические цветы", "Helleborus niger flower"),
    "eryngium":     ("Эрингиум", "Экзотические цветы", "Eryngium planum blue"),
    "jatropha":     ("Ятрофа", "Экзотические цветы", "Jatropha integerrima flowers"),
    # --- зелень ---
    "asparagus":    ("Аспарагус", "Зелень и декоративные растения", "Asparagus setaceus"),
    "aspidistra":   ("Аспидистра", "Зелень и декоративные растения", "Aspidistra elatior leaves"),
    "beargrass":    ("Берграс", "Зелень и декоративные растения", "Xerophyllum tenax"),
    "nobilis":      ("Нобилис", "Зелень и декоративные растения", "Abies procera branch"),
    "fern":         ("Папоротник амбрелла", "Зелень и декоративные растения", "Sticherus fern"),
    "pistacia":     ("Писташ", "Зелень и декоративные растения", "Pistacia lentiscus leaves"),
    "phoenix":      ("Робелини", "Зелень и декоративные растения", "Phoenix roebelenii leaves"),
    "salal":        ("Салал", "Зелень и декоративные растения", "Gaultheria shallon leaves"),
    "thuja":        ("Туя", "Зелень и декоративные растения", "Thuja occidentalis branch"),
    "eucalyptus":   ("Эвкалипт", "Зелень и декоративные растения", "Eucalyptus cinerea leaves"),
    "eucalyptus_gunnii": ("Эвкалипт гунни", "Зелень и декоративные растения", "Eucalyptus gunnii leaves"),
    "eucalyptus_populus": ("Эвкалипт популюс", "Зелень и декоративные растения", "Eucalyptus populnea"),
}

# Цветовые варианты: color -> английское слово для поиска
COLOR_WORDS = {
    "white": ("белый", "white"), "red": ("красный", "red"), "pink": ("розовый", "pink"),
    "yellow": ("жёлтый", "yellow"), "green": ("зелёный", "green"), "blue": ("синий", "blue"),
    "lilac": ("сиреневый", "purple"), "peach": ("персиковый", "peach"), "orange": ("оранжевый", "orange"),
}
COLORS = {
    "carnation": ["white", "red", "pink", "green"],
    "hydrangea": ["white", "blue", "pink", "green"],
    "matthiola": ["white", "yellow", "pink", "lilac", "peach"],
    "statice":   ["white", "yellow", "pink", "blue", "lilac"],
    "eustoma":   ["white", "red", "pink", "green", "lilac"],
    "chrysanthemum_spray": ["white", "yellow", "pink", "green", "orange", "lilac"],
    "chrysanthemum_santini": ["white", "pink", "red", "peach"],
    "chrysanthemum_single": ["white", "yellow", "pink", "red", "lilac"],
    "rose":      ["white", "red", "pink", "orange", "yellow"],
    "gerbera_mini": ["white", "yellow"],
    "limonium":  ["white", "yellow", "blue", "pink"],
    "ilex":      ["yellow", "orange"],
    "nerine":    ["red"],
    "oxypetalum": ["white"],
    "tulip":     ["yellow"],
}

# Слова в названии позиции, явно указывающие цвет (рус. и транслит).
COLOR_PATTERNS = [
    ("white",  r"бел|вайт|white|бланка|blanca|крем"),
    ("red",    r"красн|\bред\b|\bred\b|рохо|\brojo\b"),
    ("pink",   r"розов|пинк|pink|\bроз\b"),
    ("yellow", r"желт|жёлт|еллоу|yellow|лемон|\bголд\b|gold|лимонч"),
    ("green",  r"зелен|зелён|\bгрин\b|green"),
    ("blue",   r"голуб|синя|синий|\bблю\b|blue"),
    ("lilac",  r"сирен|лавандер|пурпл|purple"),
    ("peach",  r"персик|\bпич\b|салмон|salmon"),
    ("orange", r"оранж|orange"),
]

def detect_color(name):
    n = name.lower()
    for c, pat in COLOR_PATTERNS:
        if re.search(pat, n):
            return c
    return None

# (regex по названию позиции или группы, key)
RULES = [
    (r"кустов\w* роз", "rose_spray"),
    (r"кустов\w* гвоздик", "carnation_spray"),
    (r"кустов\w* хризантем", "chrysanthemum_spray"),
    (r"гвоздика.*барбатус", "dianthus_barbatus"),
    (r"гвоздика кустовая", "carnation_spray"),
    (r"гвоздика", "carnation"),
    (r"роза.*куст", "rose_spray"),
    (r"роза", "rose"),
    (r"альстр", "alstroemeria"),
    (r"амарил", "amaryllis"),
    (r"астильб", "astilbe"),
    (r"брасик", "brassica"),
    (r"гербера.*мини", "gerbera_mini"),
    (r"гербера", "gerbera"),
    (r"гиацинт", "hyacinth"),
    (r"гиперикум", "hypericum"),
    (r"гипсофил", "gypsophila"),
    (r"гортенз", "hydrangea"),
    (r"дельфиниум", "delphinium"),
    (r"ирис", "iris"),
    (r"калл", "calla"),
    (r"каланх", "kalanchoe"),
    (r"подсолн", "sunflower"),
    (r"лилия азиат", "lily_asiatic"),
    (r"лилия лонги", "lily_longiflorum"),
    (r"лилия", "lily_oriental"),
    (r"лимониум", "limonium"),
    (r"статиц", "statice"),
    (r"матрикар", "matricaria"),
    (r"маттиол", "matthiola"),
    (r"орхиде", "orchid"),
    (r"пион", "peony"),
    (r"ранункул", "ranunculus"),
    (r"солидаго", "solidago"),
    (r"трахелиум", "trachelium"),
    (r"тюльпан", "tulip"),
    (r"фрези", "freesia"),
    (r"хамелац", "chamelaucium"),
    (r"хризантема кустовая", "chrysanthemum_spray"),
    (r"хризантема сантини", "chrysanthemum_santini"),
    (r"хризантема", "chrysanthemum_single"),
    (r"эустом", "eustoma"),
    (r"агапантус", "agapanthus"),
    (r"\bамми\b", "ammi"),
    (r"\bастра\b", "aster"),
    (r"банкси", "banksia"),
    (r"буплерум", "bupleurum"),
    (r"вибурнум розеум", "viburnum_roseum"),
    (r"вибурнум", "viburnum_berry"),
    (r"илекс", "ilex"),
    (r"кверкус", "quercus"),
    (r"корилиус", "corylus"),
    (r"краспеди", "craspedia"),
    (r"крокосми", "crocosmia"),
    (r"леукоспермум", "leucospermum"),
    (r"молюцел", "moluccella"),
    (r"нерине", "nerine"),
    (r"оксипиталум", "oxypetalum"),
    (r"орнитогалум", "ornithogalum"),
    (r"паникум", "panicum"),
    (r"протея", "protea"),
    (r"саликс", "salix"),
    (r"сангвисорб", "sanguisorba"),
    (r"сафари", "leucadendron"),
    (r"скимми", "skimmia"),
    (r"стрелиц", "strelitzia"),
    (r"тиласпи", "thlaspi"),
    (r"хелеборус", "helleborus"),
    (r"эрингиум", "eryngium"),
    (r"ятроф", "jatropha"),
    (r"аспарагус", "asparagus"),
    (r"аспидистр", "aspidistra"),
    (r"берграс", "beargrass"),
    (r"нобилис", "nobilis"),
    (r"папоротник", "fern"),
    (r"пистач", "pistacia"),
    (r"робелини", "phoenix"),
    (r"салал", "salal"),
    (r"\bтуя\b", "thuja"),
    (r"эвкалипт гунни", "eucalyptus_gunnii"),
    (r"эвкалипт популюс", "eucalyptus_populus"),
    (r"эвкалипт", "eucalyptus"),
]

_RULES_RX = [(re.compile(r"(?<![а-яёa-z])" + pat), key) for pat, key in RULES]


def classify(name):
    """Вид по названию. Побеждает вид, названный раньше в строке и с начала слова:
    «Гербера сухая пастини розата» — гербера, а не роза; «Лилия евро розали» — лилия.
    При равной позиции — порядок RULES (более точные правила стоят выше)."""
    n = (name or "").lower()
    best, pos = None, None
    for rx, key in _RULES_RX:
        m = rx.search(n)
        if m and (pos is None or m.start() < pos):
            best, pos = key, m.start()
    return best

def image_key(name):
    """Ключ фото для позиции: 'species' или 'species__color'."""
    sp = classify(name)
    if not sp:
        return None, None, None
    color = detect_color(name)
    if color and color in COLORS.get(sp, []):
        return sp, color, f"{sp}__{color}"
    return sp, None, sp
