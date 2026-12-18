"""Тесты разбора и сопоставления прайса (без БД). Реальный прайс: PRICE_FILE=/путь/к/файлу.xls."""
import io
import os

import pytest

from app.pricing import parser
from app.pricing.matcher import ProductRef, decide, match_all
from functools import partial

from app.modules.flowers.hooks import PARSE as FLOWERS
from app.pricing.normalize import parse_item as _parse_item

parse_item = partial(_parse_item, ext=FLOWERS)  # эти тесты — про модуль «Цветы»

PRICE = os.environ.get("PRICE_FILE", "/tmp/price.xls")
need_price = pytest.mark.skipif(not os.path.exists(PRICE), reason="нет файла прайса")


def raw(name, group=None, code=None, qty=10, ps=100.0, pp=None):
    return parser.RawItem("S", 0, {}, code, name, group, qty, ps, pp, None, None, None, None)


def ref_from(pid, item, code=None):
    p = parse_item(item)
    return ProductRef(pid, p.title, p.species, p.variety_norm, p.line, p.name_norm, p.stem_length_cm, p.pack_qty, code)


def test_numbers():
    assert parser.to_number("1 190,50 ₽") == 1190.5
    assert parser.to_number("1,190.50") == 1190.5
    assert parser.to_number("12.5") == 12.5
    assert parser.to_number("—") is None
    assert parser.to_number(None) is None


def test_parse_fields():
    p = parse_item(raw("роза экуанрос ATOMIC 50", "роза экуанрос", qty=25, ps=128.0, pp=3200.0))
    assert (p.title, p.species, p.stem_length_cm, p.pack_qty, p.price_unit) == ("Роза экуанрос Atomic 50 см", "rose", 50, 25, "pack")
    assert p.variety_norm == "атомик" and p.line == "роза экуанрос"
    assert parse_item(raw("экзотика нерине", "экзотика")).title == "Нерине"
    assert parse_item(raw("альстрамерия альстрамерия экуанроз 60", "альстрамерия")).title == "Альстрамерия экуанроз 60 см"
    # цифра — не всегда длина
    assert parse_item(raw("орхидея цимбидиум 13", "орхидея")).stem_length_cm is None
    # цена за упаковку считается из цены за стебель, если её нет
    assert parse_item(raw("тюльпан стронг голд", "тюльпан", qty=10, ps=55.0)).price_per_pack == 550.0


def test_spec_example_red_piano():
    """«Роза кустовая Red Piano 50 см» ↔ «RED PIANO куст. 50 10шт» — предлагается к проверке, а не создаётся дубль."""
    catalog = ref_from(1, raw("Роза кустовая Red Piano 50", "роза кустовая"))
    other = ref_from(2, raw("Роза кустовая Red Piano 70", "роза кустовая"))
    new = parse_item(raw("RED PIANO куст. 50 10шт", "роза кустовая"))
    m = match_all([(None, new)], [catalog, other], {})[0]
    assert m.product_id == 1
    assert decide(m.confidence, m.product_id, 95, 80) == "auto"


def test_only_full_match_updates_card():
    """Похожий, но другой сорт — новая карточка (старая скроется), а не перезапись чужой карточки."""
    blues = ref_from(1, raw("роза экуанрос COUNTRY CANDY 40", "роза экуанрос"))
    m = match_all([(None, parse_item(raw("роза экуанрос COUNTRY BLUES 40", "роза экуанрос")))], [blues], {})[0]
    assert decide(m.confidence, m.product_id, 95, 80) == "new"
    star = ref_from(2, raw("роза стар розес NINA 50", "роза стар розес"))
    m = match_all([(None, parse_item(raw("роза аннирозес NINA 50", "роза аннирозес")))], [star], {})[0]
    assert decide(m.confidence, m.product_id, 95, 80) == "new"  # другая плантация — другой товар


def test_subcategories():
    from app.modules.flowers.names import category_path
    assert category_path("rose", "роза экуанрос премиум ATOMIC 50") == ("Экуанрос", "Роза эквадорская")
    assert category_path("rose", "роза стар розес NINA 50") == ("Стар Розес", "Роза эквадорская")
    assert category_path("rose", "роза терра Proud 50") == ("Терра", "Роза эквадорская")
    assert category_path("rose", "роза импорт Mix 50") == ("Импорт", "Роза эквадорская")
    assert category_path("rose_spray", "роза кустовая жизель субати 60") == ("Субати", "Роза кенийская")
    assert category_path("rose_spray", "роза кустовая микс голден тулип 60") == ("Голден Тулип", "Роза кенийская")
    assert category_path("rose", "роза ред ленс Explorer 50") == ("Ред Ленс", "Роза кенийская")
    assert category_path("rose", "роза кения белая 40") == ("Роза кенийская", "Розы")
    assert category_path("rose_spray", "роза голландия кустовая софи 70") == ("Голландская", "Роза кустовая")
    assert category_path("rose_spray", "роза кустовая Giselle 60") == ("Роза кустовая", None)
    assert category_path("rose_spray", "роза кустовая экуанрос Wink Allure 60") == ("Экуанрос", "Роза кустовая")


def test_length_and_line_are_identity():
    a50 = ref_from(1, raw("роза экуанрос NINA 50", "роза экуанрос"))
    star = ref_from(2, raw("роза стар розес NINA 50", "роза стар розес"))
    m = match_all([(None, parse_item(raw("роза экуанрос NINA 70", "роза экуанрос")))], [a50, star], {})[0]
    assert m.product_id is None or m.confidence < 60  # другая длина — новая позиция
    m = match_all([(None, parse_item(raw("роза стар розес NINA 50", "роза стар розес")))], [a50, star], {})[0]
    assert m.product_id == 2 and m.confidence >= 95


def test_similar_names_never_auto():
    base = ref_from(1, raw("гвоздика стандартная", "гвоздика"))
    m = match_all([(None, parse_item(raw("гвоздика стандартная белая", "гвоздика")))], [base], {})[0]
    assert decide(m.confidence, m.product_id, 95, 80) != "auto"


def test_code_and_memory():
    p = ref_from(1, raw("эустома розита вайт", "эустома"), code="C1")
    m = match_all([("C1", parse_item(raw("эустома розита вайт", "эустома")))], [p], {})[0]
    assert (m.product_id, m.confidence) == (1, 99)
    m = match_all([(None, parse_item(raw("совсем другое название", "эустома")))], [p],
                  {"name:совсем другое название": 1})[0]
    assert (m.product_id, m.confidence) == (1, 100)


def test_reassigned_supplier_code():
    """Поставщик отдал код «статицы розовой» «статице синей» (прайс 16.12): карточка розовой не должна
    получить цену синей, а розовая с новым кодом — стать дублем."""
    pink = ref_from(1, raw("статица розовая"), code="C1")
    rows = [("C1", parse_item(raw("статица синяя"))), ("C2", parse_item(raw("статица розовая")))]
    blue, new_pink = match_all(rows, [pink], {})
    assert blue.product_id is None or decide(blue.confidence, blue.product_id, 95, 60) == "new"
    assert (new_pink.product_id, decide(new_pink.confidence, new_pink.product_id, 95, 60)) == (1, "auto")
    # длинное название с одним другим словом — другой товар (прайс 16.12: «балтика желтая» на карточке «белой»)
    white = ref_from(2, raw("хризантема кустовая балтика белая", "хризантема кустовая"), code="868")
    yellow = ref_from(3, raw("хризантема кустовая балтика желтая", "хризантема кустовая"))
    ms = match_all([("868", parse_item(raw("хризантема кустовая балтика желтая", "хризантема кустовая"))),
                    (None, parse_item(raw("хризантема кустовая балтика белая", "хризантема кустовая")))], [white, yellow], {})
    assert [m.product_id for m in ms] == [3, 2]
    # запомненный код тоже не решает, если название другое
    m = match_all([("C1", parse_item(raw("статица синяя")))], [pink], {"code:C1": 1})[0]
    assert m.confidence < 95


def test_one_card_one_row():
    p = ref_from(1, raw("роза экуанрос MONDIAL 50", "роза экуанрос"))
    rows = [(None, parse_item(raw("роза экуанрос MONDIAL 50", "роза экуанрос"))),
            (None, parse_item(raw("роза экуанрос MONDIAL 50", "роза экуанрос")))]
    ms = match_all(rows, [p], {})
    assert sorted([m.product_id for m in ms], key=str) == [1, None]


@need_price
def test_real_price_xls_and_xlsx_same():
    data = open(PRICE, "rb").read()
    book = parser.read_workbook(data)
    (sheet, rows), = book.items()
    st = parser.detect_structure(sheet, rows)
    items = parser.extract_items(rows, st)
    assert st.confident and len(items) == 366
    assert parser.find_price_date(rows).isoformat() == "2026-12-08"
    assert all(parse_item(i).species for i in items)
    # Тот же прайс в XLSX
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    book2 = parser.read_workbook(buf.getvalue())
    rows2 = next(iter(book2.values()))
    items2 = parser.extract_items(rows2, parser.detect_structure("x", rows2))
    assert [(i.code, i.name, i.price_stem, i.pack_qty) for i in items2] == [(i.code, i.name, i.price_stem, i.pack_qty) for i in items]


@need_price
def test_real_price_self_match_no_duplicates():
    """Прайс, сопоставленный сам с собой по названиям (без кодов), даёт 366 автосовпадений без дублей."""
    data = open(PRICE, "rb").read()
    (sheet, rows), = parser.read_workbook(data).items()
    items = parser.extract_items(rows, parser.detect_structure(sheet, rows))
    refs = [ref_from(i + 1, it) for i, it in enumerate(items)]
    ms = match_all([(None, parse_item(it)) for it in items], refs, {})
    assert [m.product_id for m in ms] == [r.id for r in refs]
    assert sum(decide(m.confidence, m.product_id, 95, 80) == "auto" for m in ms) == 366


def test_rejects_non_excel():
    with pytest.raises(parser.PriceFileError):
        parser.read_workbook(b"%PDF-1.4 not excel")
    with pytest.raises(parser.PriceFileError):
        parser.read_workbook(b"PK\x03\x04garbage")


def test_generic_without_flowers():
    """Без модуля «Цветы»: название как в прайсе, цифры — не длина, единица — штука."""
    p = _parse_item(raw("Кабель ВВГ 3x2.5 100", "Кабель", qty=None))
    assert (p.title, p.stem_length_cm, p.species, p.price_unit) == ("Кабель ВВГ 3x2.5 100", None, None, "piece")
    p = _parse_item(raw("Саморез 4.2x75 200шт", "Крепёж", qty=None, ps=2.5))
    assert (p.pack_qty, p.price_unit, p.price_per_pack) == (200, "pack", 500.0)


def test_own_group_and_new_species():
    """«экзотика каланхое» под заголовком розы — не роза; ягоды и каллы — в свои категории."""
    from app.modules.flowers.hooks import PARSE
    from app.modules.flowers.names import category_path
    assert PARSE.classify("экзотика каланхое", "роза экуанрос премиум экзотика каланхое")[0] == "kalanchoe"
    assert PARSE.classify("экзотика подсолнух", "роза экуанрос премиум экзотика подсолнух")[0] == "sunflower"
    assert category_path("calla", "каллы одесса 70") == ("Каллы", None)
    for sp in ("hypericum", "ilex", "brassica", "moluccella", "skimmia", "bupleurum", "viburnum_berry"):
        assert category_path(sp, "экзотика")[0] == "Экзотические цветы", sp


def test_category_memory_key():
    from app.catalog import catmemory
    assert catmemory.key_of("rose", "explorer 50", None) == catmemory.key_of("rose", "explorer 70", None) == "rose|explorer"
    assert catmemory.key_of(None, None, "экзотика каланхое 40 см") == "n|экзотика каланхое"


def test_foreign_group_is_not_line():
    # статица под заголовком роз — ошибка прайса: заголовок не становится «линейкой» (иначе дубль в след. прайсе)
    wrong = parse_item(raw("статица розовая", group="роза экуанрос премиум", qty=5, ps=50))
    right = parse_item(raw("статица розовая", group="статица", qty=5, ps=50))
    assert wrong.species == "statice" and wrong.line == ""
    assert right.line == "статица"
    rose = parse_item(raw("роза аннирозес Explorer 50", group="роза аннирозес", qty=25, ps=90))
    assert rose.line == "роза аннирозес"


def test_photo_family_typo():
    from app.catalog.photos import same_family
    assert same_family(("v", "rose", "", "канделигхт"), ("v", "rose", "", "кандлелигхт"))
    assert not same_family(("v", "rose", "", "мандала"), ("v", "rose", "", "пинк мандала"))
    assert not same_family(("v", "rose", "", "ред"), ("v", "rose", "", "рэд"))  # короткие слова — только точно
    assert not same_family(("v", "rose", "", "мандала"), ("v", "tulip", "", "мандала"))


def test_anniroses_subcategory():
    from app.modules.flowers.names import category_path
    assert category_path("rose", "роза аннирозес премиум Mandala 50") == ("Аннирозес", "Роза эквадорская")
