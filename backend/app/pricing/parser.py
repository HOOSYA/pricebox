"""Чтение XLS/XLSX прайса в табличный вид и поиск структуры (шапка, колонки, группы).

Ничего не знает о БД: на входе байты файла, на выходе ParsedSheet со строками.
"""
import csv
import hashlib
import io
import math
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date

from app.catalog.text import norm

MAX_CELLS = 200_000  # непустых ячеек на книгу
MAX_UNZIPPED = 80 * 1024 * 1024  # защита от zip-бомб в XLSX
MAX_EMPTY_STREAK = 2000  # столько пустых строк подряд — дальше лист не читаем (мусорная ячейка в строке 1 000 000)
MAX_PRICE = 10_000_000  # цена единицы больше — ошибка в файле (и так корзина не примет)
MAX_PACK = 100_000
# Длины полей в БД (price_rows / products): длинная ячейка не должна ронять разбор или публикацию
LEN_NAME, LEN_GROUP, LEN_CODE, LEN_COUNTRY, LEN_COLOR, LEN_VARIETY = 300, 200, 64, 80, 40, 200


class PriceFileError(ValueError):
    pass


# ---------- чтение файла ----------

def sniff(data: bytes) -> str:
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "xls"
    if data[:4] == b"PK\x03\x04":
        return "xlsx"
    if _csv_text(data) is not None:
        return "csv"
    raise PriceFileError("Файл не похож на прайс (XLS, XLSX или CSV)")


def _csv_text(data: bytes) -> str | None:
    """Текст CSV: UTF-8 (с BOM или без), UTF-16 с BOM (выгрузка Excel «Юникод»), иначе Windows-1251.
    None — это не текст (двоичный файл, PDF, картинка)."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    head = data[:8192]
    if b"\x00" in head or not head.strip():
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1251", errors="replace")
    # двоичный мусор: управляющие символы (кроме табуляции и переводов строк)
    sample = text[:8192]
    if sum(1 for ch in sample if ord(ch) < 32 and ch not in "\t\r\n") > len(sample) // 100:
        return None
    return text


def _read_csv(data: bytes) -> list[list]:
    text = _csv_text(data)
    if text is None:
        raise PriceFileError("Не удалось прочитать CSV")
    sample = text[:16384]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        class dialect(csv.excel):  # noqa: N801 — свой класс, общий csv.excel не трогаем
            delimiter = max(";,\t", key=sample.count)
    rows, cells = [], 0
    for r in csv.reader(io.StringIO(text), dialect):
        row = [(v.strip() or None) for v in r]
        while row and row[-1] is None:
            row.pop()
        rows.append(row)
        cells += sum(v is not None for v in row)
        if cells > MAX_CELLS:
            raise PriceFileError("Слишком много ячеек в файле")
    if sum(1 for r in rows if len(r) >= 2) < 2:
        raise PriceFileError("CSV без таблицы: нужны строки с колонками через «;», «,» или табуляцию")
    return rows


class _Rows:
    """Сбор строк листа: пустые хвосты строк не храним, длинную пустоту в конце листа не читаем."""

    def __init__(self, counter: list[int]):
        self.rows: list[list] = []
        self.empty = 0
        self.counter = counter

    def add(self, row: list) -> bool:
        """False — дальше лист читать не нужно."""
        while row and row[-1] is None:
            row.pop()
        if not row:
            self.empty += 1
            if self.empty > MAX_EMPTY_STREAK:
                return False
        else:
            self.empty = 0
        self.rows.append(row)
        self.counter[0] += sum(v is not None for v in row)
        if self.counter[0] > MAX_CELLS:
            raise PriceFileError("Слишком много ячеек в файле")
        return True

    def done(self) -> list[list]:
        while self.rows and not self.rows[-1]:
            self.rows.pop()
        return self.rows


def _xlsx_safety(data: bytes) -> None:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PriceFileError("Повреждённый XLSX")
    names = zf.namelist()
    if "[Content_Types].xml" not in names or not any(n.startswith("xl/") for n in names):
        raise PriceFileError("Это не XLSX-книга")
    if any(n.startswith("xl/vbaProject") for n in names):
        raise PriceFileError("Файлы с макросами не принимаются")
    total = sum(i.file_size for i in zf.infolist())
    if total > MAX_UNZIPPED:
        raise PriceFileError("Файл слишком большой после распаковки")


def read_workbook(data: bytes) -> dict[str, list[list]]:
    """{имя листа: строки (списки значений ячеек)}. Значения: str | float | None."""
    kind = sniff(data)
    sheets: dict[str, list[list]] = {}
    cells = [0]
    if kind == "csv":
        return {"CSV": _read_csv(data)}
    if kind == "xls":
        import xlrd

        try:
            book = xlrd.open_workbook(file_contents=data, on_demand=True)
        except Exception as e:  # noqa: BLE001
            raise PriceFileError(f"Не удалось прочитать XLS: {e}")
        for sh in book.sheets():
            acc = _Rows(cells)
            for r in range(sh.nrows):
                row = []
                for v, t in zip(sh.row_values(r), sh.row_types(r)):
                    if t in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                        row.append(None)
                    elif t == xlrd.XL_CELL_TEXT:
                        row.append(str(v).strip() or None)
                    elif t == xlrd.XL_CELL_BOOLEAN:
                        row.append(None)
                    else:
                        row.append(v)
                if not acc.add(row):
                    break
            sheets[sh.name] = acc.done()
    else:
        _xlsx_safety(data)
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:  # noqa: BLE001
            raise PriceFileError(f"Не удалось прочитать XLSX: {e}")
        for ws in wb.worksheets:
            if not hasattr(ws, "iter_rows"):  # лист-диаграмма
                continue
            # Размер листа из файла бывает ложным (A1:XFD1048576) — тогда каждая строка раздувалась
            # до 16 384 пустых ячеек. Считаем по реальным ячейкам.
            if hasattr(ws, "reset_dimensions"):
                ws.reset_dimensions()
            acc = _Rows(cells)
            for r in ws.iter_rows(values_only=True):
                row = [_xlsx_value(v) for v in r]
                if not acc.add(row):
                    break
            sheets[ws.title] = acc.done()
        wb.close()
    return sheets


def _xlsx_value(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, str):
        v = v.strip()
        # ошибки формул (#DIV/0!, #N/A, #REF!) — пустая ячейка, а не название
        return None if not v or (v.startswith("#") and v.upper().rstrip("!?").lstrip("#") in _XL_ERRORS) else v
    if isinstance(v, (int, float)):
        return float(v)
    return str(v)


_XL_ERRORS = {"DIV/0", "N/A", "NAME", "NULL", "NUM", "REF", "VALUE", "GETTING_DATA"}


# ---------- числа и даты ----------

def to_number(v) -> float | None:
    """'1 190,50 ₽' → 1190.5; пустое/текст → None."""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).replace("\xa0", " ").strip()
    # «1 190,50 руб.» — точка сокращения «руб.»/«р.» не десятичная (раньше выходило 119 050)
    s = re.sub(r"[^\d,.\-]", "", s).strip(".,")
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        f = float(s)
    except ValueError:
        return None
    return f if math.isfinite(f) else None


MONTHS = {"январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6, "июл": 7, "август": 8,
          "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12}


def find_price_date(rows: list[list]) -> date | None:
    """Дата из шапки вида «ПРАЙС - ЛИСТ от 8 декабря 2026 г.» или «от 08.12.2026»."""
    for row in rows[:15]:
        for v in row:
            if not isinstance(v, str):
                continue
            t = v.lower()
            m = re.search(r"(\d{1,2})\s+([а-я]+)\s+(\d{4})", t)
            if m:
                mon = next((n for k, n in MONTHS.items() if m.group(2).startswith(k)), None)
                if mon:
                    try:
                        return date(int(m.group(3)), mon, int(m.group(1)))
                    except ValueError:
                        pass
            m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})", t)
            if m:
                y = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
                try:
                    return date(y, int(m.group(2)), int(m.group(1)))
                except ValueError:
                    pass
    return None


# ---------- шапка и колонки ----------

# поле → синонимы заголовка (нормализованные подстроки). Порядок полей важен: цены проверяются до qty.
FIELD_ALIASES: dict[str, list[str]] = {
    "price_pack": ["цена за уп", "цена уп", "цена за упаковку", "цена за банч", "цена банча", "цена за пачку", "стоимость уп"],
    "price_stem": ["цена за шт", "цена за стебель", "цена шт", "цена стебля", "цена за 1 шт", "цена"],
    "pack_qty": ["кол во в уп", "в упаковке", "в уп ке", "в уп", "шт в уп", "разбанчовка", "кратность", "в банче", "шт в банче", "упаковка шт"],
    "code": ["код", "артикул", "арт"],
    "name": ["номенклатура", "наименование", "название", "товар", "позиция"],
    "variety": ["сорт"],
    "length": ["длина", "рост", "высота"],
    "country": ["страна", "производитель"],
    "color": ["цвет"],
    "group": ["группа", "категория", "вид"],
}
FIELDS = list(FIELD_ALIASES)
# колонки заказа в бланке прайса — это не данные товара
IGNORE_HEADERS = ["кол во", "сумма", "заказ", "итого"]


def _match_field(header: str) -> str | None:
    h = norm(header)
    if not h:
        return None
    for f in FIELDS:
        for a in FIELD_ALIASES[f]:
            if h == a or h.startswith(a + " ") or (len(a) > 4 and a in h):
                return f
    return None


@dataclass
class Structure:
    sheet: str
    header_row: int | None
    column_map: dict[str, int]  # поле → индекс колонки
    headers: list[str] = field(default_factory=list)
    signature: str = ""
    confident: bool = False  # найдены обязательные колонки name + (price_stem | price_pack)


def header_signature(headers: list[str]) -> str:
    return hashlib.sha256("|".join(norm(h) for h in headers if norm(h)).encode()).hexdigest()[:32]


def detect_structure(sheet: str, rows: list[list]) -> Structure:
    best: Structure | None = None
    for i, row in enumerate(rows[:40]):
        texts = [v if isinstance(v, str) else "" for v in row]
        cmap: dict[str, int] = {}
        for j, t in enumerate(texts):
            f = _match_field(t)
            if f and f not in cmap and not any(norm(t) == x for x in IGNORE_HEADERS):
                cmap[f] = j
        score = len(cmap) + (3 if "name" in cmap else 0) + (2 if ("price_stem" in cmap or "price_pack" in cmap) else 0)
        if cmap and (best is None or score > (len(best.column_map) + (3 if "name" in best.column_map else 0)
                                              + (2 if ("price_stem" in best.column_map or "price_pack" in best.column_map) else 0))):
            best = Structure(sheet, i, cmap, [str(v or "") for v in row], header_signature([str(v or "") for v in row]))
    if not best:
        return Structure(sheet, None, {})
    best.confident = "name" in best.column_map and ("price_stem" in best.column_map or "price_pack" in best.column_map)
    return best


# ---------- строки данных ----------

@dataclass
class RawItem:
    sheet: str
    row_index: int
    raw: dict  # {"cells": [...], "headers": [...]} — исходная строка для показа в админке
    code: str | None
    name: str
    group: str | None
    pack_qty: int | None
    price_stem: float | None
    price_pack: float | None
    length: int | None
    country: str | None
    color: str | None
    variety: str | None
    errors: list[str] = field(default_factory=list)


def _cell(row: list, idx: int | None):
    return row[idx] if idx is not None and idx < len(row) else None


def _code(v) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, float):
        return (str(int(v)) if v.is_integer() else str(v))[:LEN_CODE]
    return str(v).strip()[:LEN_CODE] or None


def _text(v, n: int) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split())[:n] or None


def _price_note(v) -> bool:
    """В колонке цены — пометка вместо числа («по запросу», «нет», «—»). Повтор шапки («цена», «руб.») — не пометка."""
    if not isinstance(v, str) or not v.strip():
        return False
    h = norm(v)
    return not h or not (_match_field(v) in ("price_stem", "price_pack") or h.startswith(("руб", "р ", "стоимость")) or h == "р")


def extract_items(rows: list[list], st: Structure) -> list[RawItem]:
    """Строки товаров. Строка с названием без цен и разбанчовки — заголовок группы (например «альстрамерия»).
    Код в такой строке не мешает: у поставщика бывает сдвиг колонки кодов, и код соседней строки попадает
    в заголовок (прайс 16.12: «хризантема стандартная» с кодом) — иначе все следующие группы терялись.
    Строка, где в колонке цены текст («по запросу», «нет»), — товар без цены, а не группа: иначе её название
    становилось группой (линейкой) всех следующих позиций и ломало их сопоставление."""
    c = st.column_map
    items: list[RawItem] = []
    group = None
    start = (st.header_row or 0) + 1
    for i in range(start, len(rows)):
        row = rows[i]
        if not any(v not in (None, "") for v in row):
            continue
        name = _text(_cell(row, c.get("name")), 10_000) or ""
        cps, cpp = _cell(row, c.get("price_stem")), _cell(row, c.get("price_pack"))
        ps, pp = to_number(cps), to_number(cpp)
        code = _code(_cell(row, c.get("code")))
        qty = to_number(_cell(row, c.get("pack_qty")))
        if name and ps is None and pp is None and qty is None and not (_price_note(cps) or _price_note(cpp)):
            group = name[:LEN_GROUP]
            continue
        if not name or (ps is None and pp is None):
            continue  # служебная строка (итоги, примечания) или товар без цены
        length = to_number(_cell(row, c.get("length")))
        it = RawItem(
            sheet=st.sheet, row_index=i, raw={"cells": [v for v in row], "headers": st.headers},
            code=code, name=name[:LEN_NAME], group=_text(_cell(row, c.get("group")), LEN_GROUP) or group,
            pack_qty=int(qty) if qty and 0 < qty <= MAX_PACK and qty.is_integer() else None,
            price_stem=ps, price_pack=pp, length=int(length) if length and 0 < length < 10_000 else None,
            country=_text(_cell(row, c.get("country")), LEN_COUNTRY),
            color=_text(_cell(row, c.get("color")), LEN_COLOR),
            variety=_text(_cell(row, c.get("variety")), LEN_VARIETY),
        )
        if qty is not None and it.pack_qty is None:
            it.errors.append("Неверная разбанчовка" if qty <= 0 or qty > MAX_PACK else "Нецелая разбанчовка")
        if ps is not None and ps <= 0 or pp is not None and pp <= 0:
            it.errors.append(PRICE_NOT_POSITIVE)
        elif (ps or 0) > MAX_PRICE or (pp or 0) > MAX_PRICE:
            it.errors.append(PRICE_TOO_BIG)
        elif ps and pp and it.pack_qty and abs(ps * it.pack_qty - pp) > max(1.0, pp * 0.02):
            it.errors.append("Цена за упаковку не равна цене за штуку × разбанчовку")
        items.append(it)
    return items


PRICE_NOT_POSITIVE = "Цена должна быть больше нуля"
PRICE_TOO_BIG = "Слишком большая цена — проверьте ячейку"
BLOCKING = (PRICE_NOT_POSITIVE, PRICE_TOO_BIG)  # с такими ошибками позиция не публикуется


def price_ok(ps: float | None, pp: float | None) -> bool:
    """Цена, по которой можно продавать: хотя бы одна есть, и все указанные — от 0 до MAX_PRICE."""
    vals = [x for x in (ps, pp) if x is not None]
    return bool(vals) and all(0 < x <= MAX_PRICE for x in vals)
