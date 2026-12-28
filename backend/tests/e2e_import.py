"""Сквозной тест импорта через API + воркер на отдельном тестовом арендаторе (удаляется в конце).

docker compose exec api python tests/e2e_import.py /tmp/price.xls
Сценарий: загрузка → все позиции новые → публикация → тот же прайс ещё раз (без дублей) →
изменённый XLSX (цены, удалённые, новые, сменённый код, ручная правка карточки) → публикация → проверки.
"""
import asyncio
import io
import os
import secrets
import sys
import time

import httpx
import openpyxl
from sqlalchemy import delete, select

from app.cli import DEFAULT_CATEGORIES, ensure_default_tree, slugify
from tests.staff_session import staff_token
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import Category, Product, ProductImage, StaffUser, Tenant
from app.pricing import parser

API = "http://localhost:8000/api"
SLUG = "e2e-test"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def setup() -> str:
    pw = secrets.token_urlsafe(16)
    async with SessionLocal() as db:
        await db.execute(delete(Tenant).where(Tenant.slug == SLUG))
        t = Tenant(slug=SLUG, name="E2E", title="Тест", manager_name="Тест", settings={"modules": {"flowers": True}})
        db.add(t)
        await db.flush()
        await ensure_default_tree(db, t, [], log=lambda *_: None)  # стартовое дерево модуля «Цветы»
        db.add(StaffUser(tenant_id=t.id, email="e2e@example.com", password_hash=hash_password(pw), role="owner"))
        await db.commit()
    return pw


async def teardown():
    async with SessionLocal() as db:
        await db.execute(delete(Tenant).where(Tenant.slug == SLUG))
        await db.commit()


def wait_ready(c, vid):
    for _ in range(120):
        v = c.get(f"/admin/prices/{vid}").json()
        if v["status"] not in ("parsing",):
            return v
        time.sleep(0.5)
    raise TimeoutError("воркер не обработал прайс")


def upload(c, name, data):
    r = c.post("/admin/prices/upload", files={"file": (name, data, "application/octet-stream")})
    r.raise_for_status()
    return wait_ready(c, r.json()["id"])


def modified_xlsx(src: bytes) -> tuple[bytes, dict]:
    (sheet, rows), = parser.read_workbook(src).items()
    st = parser.detect_structure(sheet, rows)
    c = st.column_map
    items = [i for i in parser.extract_items(rows, st)]
    by_row = {i.row_index: i for i in items}
    drop = {items[k].row_index for k in range(5, 15)}  # 10 позиций исчезают
    reprice = {items[k].row_index for k in range(20, 40)}  # 20 позиций меняют цену
    recode = items[50].row_index  # новый код у той же позиции — должна сопоставиться по названию
    out = []
    for i, row in enumerate(rows):
        if i in drop:
            continue
        row = list(row)
        if i in reprice:
            row[c["price_stem"]] = row[c["price_stem"]] + 7
            row[c["price_pack"]] = row[c["price_stem"]] * row[c["pack_qty"]]
        if i == recode:
            row[c["code"]] = 999000001.0
        out.append(row)
    for k, (name, qty, price) in enumerate([("роза экуанрос NEW TEST 60", 25, 150.0), ("пион экстра тестовый", 5, 300.0),
                                            ("тюльпан тест желтый", 10, 70.0)]):
        out.append([None, 999100000.0 + k, name, float(qty), price, price * qty])
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in out:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), {"dropped": len(drop), "repriced": len(reprice), "recoded_name": by_row[recode].name}


async def main(path):
    src = open(path, "rb").read()
    pw = await setup()
    try:
        c = httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=60)
        tok = await staff_token(SLUG, "e2e@example.com")
        c.headers["Authorization"] = f"Bearer {tok}"

        print("1. Первая загрузка в пустой каталог")
        v = upload(c, "price.xls", src)
        s = v["stats"]
        check(v["status"] == "review", f"статус review ({v['status']} {v.get('error')})")
        check(s["total"] == 366 and s["new"] == 366, f"366 новых позиций ({s})")
        check(c.get("/public/info").json()["price"] is None, "до публикации каталог не изменился")
        v = c.post(f"/admin/prices/{v['id']}/publish").json()
        info = c.get("/public/info").json()
        check(info["price"]["items"] == 366, "опубликовано 366 позиций")
        check(info["price"]["arrival_date"] is not None, f"дата поступления: {info['price']['arrival_date']}")
        cat = c.get("/catalog/products", params={"q": "атомик"}).json()
        check(cat["total"] >= 2, f"поиск по транслиту «атомик» находит ATOMIC ({cat['total']})")
        with_img = c.get("/catalog/products", params={"limit": 100}).json()["items"]
        check(all(p["image"] for p in with_img), "у новых карточек есть фото из фото-базы")
        cats = {x["name"]: x["count"] for x in c.get("/catalog/categories").json()}
        check(cats.get("Роза кустовая", 0) >= 10 and cats.get("Роза эквадорская", 0) >= 90 and cats.get("Роза кенийская", 0) >= 10,
              f"категории определены (эквадорская {cats.get('Роза эквадорская')}, кустовая {cats.get('Роза кустовая')}, кенийская {cats.get('Роза кенийская')})")

        # Ручная правка карточки: замок на поле и своё фото — импорт не должен их тронуть
        async with SessionLocal() as db:
            t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one()
            p = (await db.execute(select(Product).where(Product.tenant_id == t.id, Product.title.ilike("%atomic 50%")))).scalar_one()
            p.title, p.pack_qty, p.locked_fields = "Роза Atomic (ручное название)", 20, ["title", "pack_qty"]
            db.add(ProductImage(tenant_id=t.id, product_id=p.id, storage_key="manual/atomic.jpg", is_main=True))
            await db.commit()
            manual_id = p.id

        print("2. Тот же прайс ещё раз")
        v = upload(c, "price.xls", src)
        s = v["stats"]
        check(s["auto"] == 366 and s["new"] == 0 and s["pending"] == 0 and s["hidden"] == 0,
              f"366 автосовпадений, 0 новых, 0 скрытых ({s})")
        c.post(f"/admin/prices/{v['id']}/publish").raise_for_status()

        print("3. Изменённый прайс (XLSX)")
        data, meta = modified_xlsx(src)
        v = upload(c, "price.xlsx", data)
        s = v["stats"]
        check(s["hidden"] == meta["dropped"], f"скрываются {meta['dropped']} ({s['hidden']})")
        check(s["price_changed"] == meta["repriced"], f"изменение цен {meta['repriced']} ({s['price_changed']})")
        rows = c.get(f"/admin/prices/{v['id']}/rows", params={"q": meta["recoded_name"]}).json()["items"]
        check(rows and rows[0]["decision"] == "auto", f"позиция со сменённым кодом сопоставилась по названию ({rows[0]['decision'] if rows else '-'}, {rows[0]['confidence'] if rows else '-'})")
        new_rows = c.get(f"/admin/prices/{v['id']}/rows", params={"filter": "new"}).json()
        pend = c.get(f"/admin/prices/{v['id']}/rows", params={"filter": "pending"}).json()
        check(new_rows["total"] + pend["total"] == 3, f"3 новые позиции (new {new_rows['total']}, на проверку {pend['total']})")
        r = c.post(f"/admin/prices/{v['id']}/publish")
        if pend["total"]:
            check(r.status_code == 409, "публикация блокируется, пока есть спорные совпадения")
            for row in pend["items"]:
                c.patch(f"/admin/prices/{v['id']}/rows/{row['id']}", json={"decision": "new"}).raise_for_status()
            r = c.post(f"/admin/prices/{v['id']}/publish")
        check(r.status_code == 200, f"публикация ({r.status_code} {r.text[:120]})")
        info = c.get("/public/info").json()
        check(info["price"]["items"] == 366 - meta["dropped"] + 3, f"в каталоге {366 - meta['dropped'] + 3} позиций ({info['price']['items']})")
        prod = c.get(f"/catalog/products/{manual_id}").json()
        check(prod["title"] == "Роза Atomic (ручное название)" and prod["pack_qty"] == 25,
              f"ручное название сохранено, разбанчовка в цене — из прайса ({prod['title']}, {prod['pack_qty']})")
        check(any("manual/atomic.jpg" in (g["card"] or "") for g in prod["gallery"]), "ручное фото карточки сохранено")
        newp = c.get("/catalog/products", params={"q": "new test"}).json()
        check(newp["total"] == 1 and newp["items"][0]["is_new"], "новая позиция в каталоге с отметкой «новинка»")

        print("4. Повтор изменённого прайса — без дублей")
        v = upload(c, "price.xlsx", data)
        check(v["stats"]["new"] == 0 and v["stats"]["auto"] == 359, f"0 новых, 359 авто ({v['stats']})")
        async with SessionLocal() as db:
            t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one()
            n = len((await db.execute(select(Product.id).where(Product.tenant_id == t.id))).all())
            check(n == 369, f"всего карточек 366 + 3 = 369 ({n}), дублей нет")

        print("5. Статусы, CSV, позиции без цены")
        pub = c.get("/admin/prices").json()["current_id"]
        r = c.post(f"/admin/prices/{pub}/mapping",
                   json={"column_map": {"x": {"header_row": 0, "map": {"name": 1, "price_stem": 2}}}})
        check(r.status_code == 409, f"переразметка опубликованной версии запрещена ({r.status_code})")
        check(c.post(f"/admin/prices/{pub}/discard").status_code == 409, "опубликованную версию нельзя отменить")
        csv_text = ("Код;Номенклатура;Кол-во в уп.;Цена за шт.;Цена за уп.\n"
                    "999100000;роза экуанрос NEW TEST 60;25;6;150\n"
                    "777;пион нулевой тест;5;0;0\n"
                    "778;ваза тестовая упаковка;;;1 500 руб.\n")
        v = upload(c, "price.csv", csv_text.encode("cp1251"))
        check(v["status"] == "review" and v["stats"]["total"] == 3, f"CSV в cp1251 разобран ({v['status']} {v['stats']})")
        zero = c.get(f"/admin/prices/{v['id']}/rows", params={"q": "нулевой"}).json()["items"]
        check(zero and zero[0]["decision"] == "skip" and zero[0]["errors"], "строка с нулевой ценой по умолчанию пропущена")
        r = c.patch(f"/admin/prices/{v['id']}/rows/{zero[0]['id']}", json={"decision": "new"})
        check(r.status_code == 422, f"строку без цены нельзя опубликовать ({r.status_code})")
        r = c.post(f"/admin/prices/{v['id']}/publish")
        check(r.status_code == 200, f"публикация CSV ({r.status_code} {r.text[:120]})")
        vase = c.get("/catalog/products", params={"price_max": 2000, "sort": "price_desc"}).json()
        check(vase["total"] == 2 and "Ваза" in vase["items"][0]["title"],
              f"позиция только с ценой упаковки — в фильтре и сортировке по цене ({vase['total']})")
        check(c.get("/catalog/products", params={"price_min": -1}).status_code == 422, "отрицательная цена в фильтре — 422")

        # Две загрузки подряд: первая отменена второй, пока ждала воркер, — воркер не должен вернуть её в «review»
        first = c.post("/admin/prices/upload", files={"file": ("a.xls", src, "application/octet-stream")}).json()["id"]
        second = upload(c, "b.csv", csv_text.encode("cp1251"))
        wait_ready(c, first)
        st1 = c.get(f"/admin/prices/{first}").json()["status"]
        drafts = [x for x in c.get("/admin/prices").json()["items"] if x["status"] in ("review", "parsing", "mapping")]
        check(st1 == "discarded" and [x["id"] for x in drafts] == [second["id"]],
              f"отменённый черновик остаётся отменённым, черновик один ({st1}, {[x['id'] for x in drafts]})")

        print("6. Изоляция арендаторов")
        main_info = httpx.get(f"{API}/public/info").json()
        check(main_info["org_name"] == "Цветомания", "основной арендатор не видит тестовые данные")
    finally:
        await teardown()
    print("ИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
