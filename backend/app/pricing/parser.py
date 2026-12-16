"""Чтение XLS/XLSX прайса в табличный вид и поиск структуры (шапка, колонки, группы).

Ничего не знает о БД: на входе байты файла, на выходе ParsedSheet со строками.
"""
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date

from app.catalog.text import norm

MAX_CELLS = 200_000
MAX_UNZIPPED = 80 * 1024 * 1024  # защита от zip-бомб в XLSX


class PriceFileError(ValueError):
    pass


# ---------- чтение файла ----------

def sniff(data: bytes) -> str:
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "xls"
    if data[:4] == b"PK\x03\x04":
        return "xlsx"
    raise PriceFileError("Файл не похож на Excel (XLS/XLSX)")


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
    cells = 0
    if kind == "xls":
        import xlrd

        try:
            book = xlrd.open_workbook(file_contents=data, on_demand=True)
        except Exception as e:  # noqa: BLE001
            raise PriceFileError(f"Не удалось прочитать XLS: {e}")
        for sh in book.sheets():
            rows = []
            for r in range(sh.nrows):
                row = []
                for v, t in zip(sh.row_values(r), sh.row_types(r)):
                    row.append(None if t in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK) else
                               (str(v).strip() if t == xlrd.XL_CELL_TEXT else v))
                rows.append(row)
                cells += len(row)
                if cells > MAX_CELLS:
                    raise PriceFileError("Слишком много ячеек в файле")
            sheets[sh.name] = rows
    else:
        _xlsx_safety(data)
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception as e:  # noqa: BLE001
            raise PriceFileError(f"Не удалось прочитать XLSX: {e}")
        for ws in wb.worksheets:
            rows = []
            for r in ws.iter_rows(values_only=True):
                row = [(v.strip() if isinstance(v, str) else (float(v) if isinstance(v, (int, float)) else
                        (str(v) if v is not None else None))) for v in r]
                rows.append(row)
                cells += len(row)
                if cells > MAX_CELLS:
                    raise PriceFileError("Слишком много ячеек в файле")
            sheets[ws.title] = rows
        wb.close()
    return sheets


# ---------- числа и даты ----------

def to_number(v) -> float | None:
    """'1 190,50 ₽' → 1190.5; пустое/текст → None."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace("\xa0", " ").strip()
    s = re.sub(r"[^\d,.\-]", "", s)
    if not s or not re.search(r"\d", s):
        return None
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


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
        return str(int(v)) if v.is_integer() else str(v)
    return str(v).strip() or None


def extract_items(rows: list[list], st: Structure) -> list[RawItem]:
    """Строки товаров. Строка с названием без цен и разбанчовки — заголовок группы (например «альстрамерия»).
    Код в такой строке не мешает: у поставщика бывает сдвиг колонки кодов, и код соседней строки попадает
    в заголовок (прайс 16.12: «хризантема стандартная» с кодом) — иначе все следующие группы терялись."""
    c = st.column_map
    items: list[RawItem] = []
    group = None
    start = (st.header_row or 0) + 1
    for i in range(start, len(rows)):
        row = rows[i]
        if not any(v not in (None, "") for v in row):
            continue
        name = _cell(row, c.get("name"))
        name = " ".join(str(name).split()) if name not in (None, "") else ""
        ps, pp = to_number(_cell(row, c.get("price_stem"))), to_number(_cell(row, c.get("price_pack")))
        code = _code(_cell(row, c.get("code")))
        qty = to_number(_cell(row, c.get("pack_qty")))
        if name and ps is None and pp is None and qty is None:
            group = name
            continue
        if not name or (ps is None and pp is None):
            continue  # служебная строка (итоги, примечания)
        length = to_number(_cell(row, c.get("length")))
        it = RawItem(
            sheet=st.sheet, row_index=i, raw={"cells": [v for v in row], "headers": st.headers},
            code=code, name=name, group=_cell(row, c.get("group")) or group,
            pack_qty=int(qty) if qty and qty > 0 and qty.is_integer() else None,
            price_stem=ps, price_pack=pp, length=int(length) if length else None,
            country=(str(_cell(row, c.get("country"))).strip() or None) if _cell(row, c.get("country")) else None,
            color=(str(_cell(row, c.get("color"))).strip() or None) if _cell(row, c.get("color")) else None,
            variety=(str(_cell(row, c.get("variety"))).strip() or None) if _cell(row, c.get("variety")) else None,
        )
        if qty is not None and it.pack_qty is None:
            it.errors.append("Нецелая разбанчовка")
        if ps is not None and ps <= 0 or pp is not None and pp <= 0:
            it.errors.append("Цена должна быть больше нуля")
        if ps and pp and it.pack_qty and abs(ps * it.pack_qty - pp) > max(1.0, pp * 0.02):
            it.errors.append("Цена за упаковку не равна цене за штуку × разбанчовку")
        items.append(it)
    return items
