"""Эталон разбора прайса: python - out.json file1 [file2 ...] < tools/parse_snapshot.py (в контейнере api).
Каждая строка прайса — с модулем «Цветы» и без, плюс угаданная категория по стартовому дереву «Цветов».
Нужен, чтобы перенос кода между ядром и модулем не менял результат разбора."""
import json
import sys
from types import SimpleNamespace

from app.pricing import parser
from app.pricing.normalize import guess_categories, parse_item

try:  # после переноса дерево лежит в модуле, вызов тот же
    from app.modules.flowers.catalog import DEFAULT_CATEGORIES, DEFAULT_SUBCATEGORIES
except ImportError:  # pragma: no cover
    DEFAULT_CATEGORIES, DEFAULT_SUBCATEGORIES = [], {}

cats, i = [], 0
for name, kws in DEFAULT_CATEGORIES:
    i += 1
    cats.append(SimpleNamespace(id=i, name=name, parent_id=None, match_keywords=kws))
for parent, subs in DEFAULT_SUBCATEGORIES.items():
    pid = next((c.id for c in cats if c.name == parent), None)
    for name, kws in subs:
        i += 1
        cats.append(SimpleNamespace(id=i, name=name, parent_id=pid, match_keywords=kws))

out = {}
for path in sys.argv[2:]:
    book = parser.read_workbook(open(path, "rb").read())
    items = []
    for sheet, rows in book.items():
        st = parser.detect_structure(sheet, rows)
        if st.confident:
            items += parser.extract_items(rows, st)
    res = []
    for it in items:
        row = {}
        for fl in (True, False):
            try:
                from app.modules.flowers.hooks import PARSE
                p = parse_item(it, PARSE if fl else None)
                ids, sure = guess_categories(p, it.group, it.name, cats, PARSE if fl else None)
            except ImportError:
                p = parse_item(it, flowers=fl)
                ids, sure = guess_categories(p, it.group, it.name, cats)
            row["fl" if fl else "core"] = {**p.dict(), "cats": [next(c.name for c in cats if c.id == x) for x in ids], "sure": sure}
        res.append(row)
    out[path] = res
json.dump(out, open(sys.argv[1], "w"), ensure_ascii=False, indent=0, sort_keys=True)
print({k: len(v) for k, v in out.items()})
