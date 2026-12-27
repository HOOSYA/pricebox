"""Разбор файлов прайса: CSV, кривые ячейки, защита от «бомб», цены, длины полей (без БД)."""
import io
import time
import zipfile

import openpyxl
import pytest

from app.pricing import parser
from app.pricing.service import _structure_out

HEAD = ["Код", "Номенклатура", "Кол-во в уп.", "Цена за шт.", "Цена за уп."]


def _items(rows):
    st = parser.detect_structure("S", rows)
    assert st.confident
    return parser.extract_items(rows, st)


def _xlsx(rows) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _rezip(extra: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(_xlsx([HEAD]))) as src, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for n in src.namelist():
            zf.writestr(n, src.read(n))
        for n, data in extra.items():
            zf.writestr(n, data)
    return buf.getvalue()


# ---------- числа ----------

def test_numbers_dirty_cells():
    assert parser.to_number("1 190,50 руб.") == 1190.5
    assert parser.to_number("\xa0350 ₽") == 350
    assert parser.to_number("nan") is None
    assert parser.to_number(float("inf")) is None
    assert parser.to_number(float("nan")) is None
    assert parser.to_number(True) is None
    assert parser.to_number("10-15") is None


# ---------- CSV ----------

def test_csv_cp1251_semicolon():
    text = ("Прайс от 08.12.2026\n" + ";".join(HEAD)
            + "\n;роза\n101;роза ATOMIC 50;25;128,00;3 200,00\n102;роза RED NAOMI 60;25;150;3750\n")
    (sheet, rows), = parser.read_workbook(text.encode("cp1251")).items()
    items = _items(rows)
    assert [(i.code, i.name, i.pack_qty, i.price_stem, i.group) for i in items] == [
        ("101", "роза ATOMIC 50", 25, 128.0, "роза"), ("102", "роза RED NAOMI 60", 25, 150.0, "роза")]
    assert parser.find_price_date(rows).isoformat() == "2026-12-08"


def test_csv_utf8_bom_comma_and_utf16_tab():
    text = ",".join(HEAD) + "\n001,тюльпан СТРОНГ ГОЛД,10,55,550\n"
    rows = next(iter(parser.read_workbook(text.encode("utf-8-sig")).values()))
    it, = _items(rows)
    assert it.code == "001" and it.name == "тюльпан СТРОНГ ГОЛД"  # ведущие нули кода в CSV сохраняются
    text = "\t".join(HEAD) + "\n7\tгербера мини\t20\t30\t600\n"
    rows = next(iter(parser.read_workbook(text.encode("utf-16")).values()))
    assert _items(rows)[0].price_pack == 600


def test_csv_rejects_non_table_and_binary():
    with pytest.raises(parser.PriceFileError):
        parser.read_workbook(b"%PDF-1.4 not excel")
    with pytest.raises(parser.PriceFileError):
        parser.read_workbook(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    with pytest.raises(parser.PriceFileError):
        parser.read_workbook(b"")
    assert parser.sniff(";".join(HEAD).encode() + b"\n1;a;1;1;1\n") == "csv"


# ---------- XLSX ----------

def test_xlsx_stray_far_cell_and_formula_errors():
    """Ячейка далеко справа-внизу (ложный размер листа) не раздувает чтение и не даёт «слишком много ячеек»."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(HEAD)
    ws.append([1, "роза ATOMIC 50", 25, 128, 3200])
    ws.append([2, "#DIV/0!", 25, 128, 3200])
    ws.cell(row=1500, column=16000, value="x")
    buf = io.BytesIO()
    wb.save(buf)
    t = time.monotonic()
    rows = next(iter(parser.read_workbook(buf.getvalue()).values()))
    assert time.monotonic() - t < 10
    assert [i.name for i in _items(rows)] == ["роза ATOMIC 50"]  # ошибка формулы — не название товара
    assert max(len(r) for r in rows[:3]) == 5  # пустые хвосты строк отрезаны


def test_xlsx_zip_bomb_rejected():
    with pytest.raises(parser.PriceFileError, match="распаковки"):
        parser.read_workbook(_rezip({"xl/media/bomb.bin": b"\0" * (parser.MAX_UNZIPPED + 1)}))


def test_xlsx_macro_rejected():
    with pytest.raises(parser.PriceFileError, match="макрос"):
        parser.read_workbook(_rezip({"xl/vbaProject.bin": b"x"}))


def test_long_empty_tail_stops_reading():
    rows = [HEAD, [1, "роза", 1, 10, 10]] + [[None]] * (parser.MAX_EMPTY_STREAK + 5) + [[2, "лишнее", 1, 10, 10]]
    got = next(iter(parser.read_workbook(_xlsx(rows)).values()))
    assert [i.name for i in _items(got)] == ["роза"]
    assert len(got) == 2  # пустой хвост не хранится


# ---------- строки ----------

def test_price_note_is_not_group():
    """«по запросу» в колонке цены — позиция без цены, а не заголовок группы для всех следующих строк."""
    rows = [HEAD, [None, "роза эквадор", None, None, None],
            [1, "роза ATOMIC 50", None, "по запросу", None],
            [2, "роза RED NAOMI 60", 25, 150, 3750],
            [None, "тюльпан", None, "Цена", None],  # повтор шапки в строке группы — всё ещё группа
            [3, "тюльпан СТРОНГ ГОЛД", 10, 55, 550]]
    assert [(i.name, i.group) for i in _items(rows)] == [
        ("роза RED NAOMI 60", "роза эквадор"), ("тюльпан СТРОНГ ГОЛД", "тюльпан")]


def test_bad_prices_and_pack():
    rows = [HEAD, [1, "ноль", 10, 0, 0], [2, "минус", 10, -5, None], [3, "огромная", 1, 1e12, None],
            [4, "дробная уп", 2.5, 10, None], [5, "отрицательная уп", -10, 10, None], [6, "норм", 10, 10, 100]]
    by = {i.name: i for i in _items(rows)}
    assert parser.PRICE_NOT_POSITIVE in by["ноль"].errors and parser.PRICE_NOT_POSITIVE in by["минус"].errors
    assert parser.PRICE_TOO_BIG in by["огромная"].errors
    assert by["дробная уп"].errors == ["Нецелая разбанчовка"] and by["дробная уп"].pack_qty is None
    assert by["отрицательная уп"].errors == ["Неверная разбанчовка"]
    assert by["норм"].errors == []
    assert not parser.price_ok(0, None) and not parser.price_ok(None, None) and not parser.price_ok(10, 1e12)
    assert parser.price_ok(10, None) and parser.price_ok(None, 100)


def test_long_cells_truncated_to_db_limits():
    head = HEAD + ["Страна", "Цвет", "Группа", "Длина"]
    rows = [head, ["9" * 100, "р" * 1000, 10, 10, 100, "с" * 200, "ц" * 200, "г" * 500, 1e15]]
    it, = _items(rows)
    assert len(it.code) <= 64 and len(it.name) <= 300 and len(it.country) <= 80 and len(it.color) <= 40
    assert len(it.group) <= 200 and it.length is None
    from app.pricing.normalize import parse_item
    p = parse_item(it)
    assert len(p.title) <= 300 and (p.variety is None or len(p.variety) <= 200)


def test_mapping_preview_padded():
    """Шапка ручной разметки: строки разной длины выровнены, иначе в выборе колонки была только «A»."""
    rows = [["ПРАЙС-ЛИСТ"], [], ["a", "b", "c", "d"]]
    out = _structure_out(parser.Structure("S", None, {}, []), rows)
    assert {len(r) for r in out["preview"]} == {4} and len(out["headers"]) == 4
