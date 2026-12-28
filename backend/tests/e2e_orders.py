"""Сквозной тест заказов и CRM на отдельном тестовом арендаторе (удаляется в конце).

docker compose exec -T -e PYTHONPATH=/srv api python tests/e2e_orders.py /tmp/price.xls
Telegram подменяется заглушкой: проверяется текст, кнопки, защита от дублей и обработка нажатий.
"""
import asyncio
import io
import secrets
import sys
import time
import uuid
from datetime import date, timedelta

import httpx
import openpyxl
from sqlalchemy import delete, func, select

from app.cli import DEFAULT_CATEGORIES, slugify
from tests.staff_session import staff_token
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.models import (
    AuthIdentity, Category, Customer, NotificationLog, Order, PriceItem, Session, StaffUser, Tenant,
)

API = "http://localhost:8000/api"
SLUG = "e2e-orders"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def setup():
    pw = secrets.token_urlsafe(16)
    async with SessionLocal() as db:
        await db.execute(delete(Tenant).where(Tenant.slug == SLUG))
        t = Tenant(slug=SLUG, name="E2E", title="Тест", manager_name="Татьяна",
                   settings={"match_auto_threshold": 95, "match_review_threshold": 80,
                             "telegram_recipients": [{"chat_id": "111", "name": "Менеджер"}]})
        db.add(t)
        await db.flush()
        for i, (n, kw) in enumerate(DEFAULT_CATEGORIES):
            db.add(Category(tenant_id=t.id, name=n, slug=slugify(n), sort=i, match_keywords=kw))
        db.add(StaffUser(tenant_id=t.id, email="e2e@example.com", password_hash=hash_password(pw), role="owner",
                         name="Владелец", telegram_id=222))
        mgr = StaffUser(tenant_id=t.id, email="mgr@example.com", password_hash=hash_password(pw), role="manager",
                        name="Менеджер")
        db.add(mgr)
        await db.flush()
        cust = Customer(tenant_id=t.id, name="", phone=None, manager_id=mgr.id)  # клиент закреплён за менеджером
        db.add(cust)
        await db.flush()
        db.add(AuthIdentity(tenant_id=t.id, customer_id=cust.id, provider="telegram", provider_uid="555",
                            data={"username": "ivan_flowers", "allows_write_to_pm": True}, verified_at=func.now()))
        other = Customer(tenant_id=t.id, name="Чужой")
        db.add(other)
        await db.flush()
        toks = {}
        for who, cid in (("me", cust.id), ("other", other.id)):
            tok = new_token()
            db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=cid,
                           expires_at=expires_in(days=1)))
            toks[who] = tok
        await db.commit()
        return pw, toks, t.id, cust.id


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


def wait_ready(c, vid):
    for _ in range(120):
        v = c.get(f"/admin/prices/{vid}").json()
        if v["status"] != "parsing":
            return v
        time.sleep(0.5)
    raise TimeoutError("воркер не обработал прайс")


async def main(path):
    pw, toks, tid, cust_id = await setup()
    try:
        adm = httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=60)
        adm.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "e2e@example.com")
        mgr = httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=60)
        mgr.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "mgr@example.com")
        me = httpx.Client(base_url=API, headers={"X-Tenant": SLUG, "Authorization": f"Bearer {toks['me']}"}, timeout=60)
        other = httpx.Client(base_url=API, headers={"X-Tenant": SLUG, "Authorization": f"Bearer {toks['other']}"}, timeout=60)
        guest = httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=60)

        print("0. Публикация прайса")
        r = adm.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
        v = wait_ready(adm, r.json()["id"])
        adm.post(f"/admin/prices/{v['id']}/publish").raise_for_status()
        prods = guest.get("/catalog/products", params={"limit": 5, "sort": "price_desc"}).json()["items"]
        p1, p2, p3 = prods[0], prods[1], prods[2]
        check(len(prods) == 5, "каталог опубликован")

        print("1. Расчёт корзины на сервере")
        q = guest.post("/cart/quote", json={"items": [{"product_id": p1["id"], "qty": 2}, {"product_id": 999999999, "qty": 1}]}).json()
        unit = p1["price_per_pack"] if p1["price_per_pack"] is not None else round(p1["price_per_stem"] * (p1["pack_qty"] or 1), 2)
        check(q["missing"] == [999999999], "несуществующий товар — в missing")
        check(abs(q["total"] - unit * 2) < 0.01, f"сумма = цена упаковки × 2 ({q['total']} = {unit}×2)")

        print("2. Оформление заказа")
        items = [{"product_id": p1["id"], "qty": 2}, {"product_id": p2["id"], "qty": 1}]
        expected = guest.post("/cart/quote", json={"items": items}).json()["total"]
        body = {"items": items, "name": "Иван", "phone": "8 (916) 123-45-67", "company": "Цветочный магазин",
                "comment": "Позвоните до 10:00", "desired_date": str(date.today() + timedelta(days=2)),
                "expected_total": expected, "idempotency_key": uuid.uuid4().hex,
                "delivery": {"type": "internal", "title": "Магазин на Мира", "address": "ул. Мира 1",
                             "contact_name": "Ольга", "contact_phone": "+79990000001", "save": True}}
        check(guest.post("/orders", json=body).status_code == 401, "гость не может оформить заказ без входа")
        r = me.post("/orders", json=body)
        check(r.status_code == 201, f"заказ создан ({r.status_code} {r.text[:200]})")
        o = r.json()
        check(o["number"] == 1 and o["status"] == "new", f"номер 1, статус «Новый» ({o['number']})")
        check(abs(o["total"] - expected) < 0.01 and len(o["items"]) == 2, "сумма и состав посчитаны сервером")
        check(o["contact"]["phone"] == "+79161234567", "телефон нормализован")
        check((o.get("delivery") or {}).get("address") == "ул. Мира 1" and o["delivery"]["type_label"] == "Наша доставка",
              "доставка и адрес сохранены в заказе")
        r2 = me.post("/orders", json=body)
        check(r2.status_code == 201 and r2.json()["id"] == o["id"], "повтор с тем же ключом не создаёт второй заказ")
        pts = me.get("/me/points").json()["items"]
        check(len(pts) == 1 and pts[0]["title"] == "Магазин на Мира", f"новый адрес сохранён как точка один раз ({len(pts)})")
        check(other.get("/me/points").json()["items"] == [], "чужие точки не видны")
        bad = dict(body, idempotency_key=uuid.uuid4().hex, delivery={"type": "external"})
        check(me.post("/orders", json=bad).status_code == 422, "доставка без адреса → 422")
        bad = dict(body, idempotency_key=uuid.uuid4().hex, delivery={"type": "internal", "point_id": pts[0]["id"]})
        check(other.post("/orders", json=bad).status_code == 404, "чужая точка в заказе → 404")
        check(other.put(f"/me/points/{pts[0]['id']}", json={"address": "взлом"}).status_code == 404, "чужую точку не изменить")
        body["delivery"] = {"type": "pickup"}
        check(other.post("/orders", json=body).status_code == 409, "чужой ключ идемпотентности не отдаёт чужой заказ")

        bad = dict(body, idempotency_key=uuid.uuid4().hex, expected_total=expected + 100)
        r = me.post("/orders", json=bad)
        check(r.status_code == 409 and r.json()["detail"]["code"] == "cart_changed", "устаревшая сумма → 409 cart_changed с новым расчётом")
        bad = dict(body, idempotency_key=uuid.uuid4().hex, items=[{"product_id": 999999999, "qty": 1}])
        check(me.post("/orders", json=bad).status_code == 409, "товар не из прайса → 409")
        bad = dict(body, idempotency_key=uuid.uuid4().hex, desired_date=str(date.today() - timedelta(days=1)))
        check(me.post("/orders", json=bad).status_code == 422, "дата в прошлом → 422")
        bad = dict(body, idempotency_key=uuid.uuid4().hex, phone="12")
        check(me.post("/orders", json=bad).status_code == 422, "кривой телефон → 422")

        prof = me.get("/me").json()
        check(prof["name"] == "Иван" and prof["phone"] == "+79161234567" and prof["company"] == "Цветочный магазин",
              "контакты из заказа сохранены в профиль (повторно вводить не нужно)")
        mine = me.get("/orders").json()
        check(mine["total"] == 1, "клиент видит свой заказ")
        check(other.get(f"/orders/{o['id']}").status_code == 404, "чужой клиент не видит заказ")

        print("3. Уведомления в Telegram (заглушка)")
        from app.notify import service as ns
        from app.notify import telegram as tg
        sent = []

        async def fake_call(method, **params):
            sent.append((method, params))
            return {"message_id": len(sent)}
        tg.call = fake_call
        from app.core import integrations
        settings.telegram_bot_token = "test"
        integrations.invalidate()
        # Настоящий воркер тоже получил эту задачу при оформлении заказа — ждём, пока он закончит,
        # иначе он и тест одновременно «занимают» одни и те же записи журнала
        for _ in range(60):
            async with SessionLocal() as db:
                rows = (await db.execute(select(NotificationLog.status).where(
                    NotificationLog.ref_id == o["id"], NotificationLog.kind.in_(["order_new", "order_client"])))).scalars().all()
            if len(rows) >= 3 and not {"pending", "sending"} & set(rows):
                break
            await asyncio.sleep(0.25)
        async with SessionLocal() as db:
            await ns.notify_order(db, o["id"], "new")
        async with SessionLocal() as db:
            await ns.notify_order(db, o["id"], "new")  # повтор задачи
        msgs = [p for m, p in sent if m == "sendMessage"]
        chats = sorted(p["chat_id"] for p in msgs)
        check(chats == ["111", "222", "555"], f"по одному сообщению: 2 менеджера + клиент, без дублей ({chats})")
        mtext = next(p["text"] for p in msgs if p["chat_id"] == "111")
        print("     ---\n     " + mtext.replace("\n", "\n     ") + "\n     ---")
        check(f"НОВЫЙ ЗАКАЗ №{o['number']}" in mtext and "Иван" in mtext and "+79161234567" in mtext
              and "Цветочный магазин" in mtext and "Итого" in mtext and "@ivan_flowers" in mtext, "текст по формату ТЗ")
        kb = next(p["reply_markup"] for p in msgs if p["chat_id"] == "111")["inline_keyboard"]
        labels = [b["text"] for row in kb for b in row]
        check(any("Открыть" in x for x in labels) and any("Принять" in x for x in labels) and any("обработку" in x for x in labels),
              f"inline-кнопки: {labels}")
        async with SessionLocal() as db:
            n = (await db.execute(select(func.count()).select_from(NotificationLog).where(NotificationLog.ref_id == o["id"]))).scalar()
        check(n == 3, f"журнал уведомлений: 3 записи ({n})")

        print("4. Нажатие кнопки в Telegram")
        from app.notify import bot as nr

        async def no_enqueue(*a, **k):
            return None
        nr.enqueue = no_enqueue
        sent.clear()
        await nr.on_callback({"id": "cq1", "from": {"id": 999}, "data": f"o:accepted:{o['id']}"})
        check(adm.get(f"/admin/orders/{o['id']}").json()["status"] == "new", "посторонний не может принять заказ")
        await nr.on_callback({"id": "cq2", "from": {"id": 222}, "data": f"o:accepted:{o['id']}"})
        d = adm.get(f"/admin/orders/{o['id']}").json()
        check(d["status"] == "accepted", "кнопка «Принять» сменила статус")
        check(d["history"][-1]["source"] == "telegram" and d["history"][-1]["by"] == "Владелец", "в истории: из Telegram, кто нажал")
        await nr.on_callback({"id": "cq3", "from": {"id": 222}, "data": f"o:accepted:{o['id']}"})
        check(sum(1 for h in adm.get(f"/admin/orders/{o['id']}").json()["history"] if h["to"] == "accepted") == 1,
              "повторное нажатие не дублирует историю")
        sent.clear()
        async with SessionLocal() as db:
            await ns.notify_order(db, o["id"], "status")
            await ns.notify_order(db, o["id"], "status")
        edits = [p for m, p in sent if m == "editMessageText"]
        st_msgs = [p for m, p in sent if m == "sendMessage"]
        check(len(edits) >= 2 and all("Принят" in p["text"] for p in edits), "карточки заказа у менеджеров обновлены")
        check(sorted(p["chat_id"] for p in st_msgs) == ["111", "222", "555"], f"уведомление о статусе без дублей ({[p['chat_id'] for p in st_msgs]})")
        settings.telegram_bot_token = ""
        integrations.invalidate()

        print("5. Админка: статусы, редактирование, заметки")
        r = adm.post(f"/admin/orders/{o['id']}/status", json={"status": "new"})
        check(r.status_code == 409, "недопустимый переход accepted → new запрещён")
        r = mgr.post(f"/admin/orders/{o['id']}/status", json={"status": "processing", "comment": "Собираем"})
        check(r.status_code == 200 and r.json()["status"] == "processing", "менеджер перевёл в обработку")
        d = r.json()
        it0 = d["items"][0]
        r = mgr.put(f"/admin/orders/{o['id']}/items", json={"items": [
            {"id": it0["id"], "qty": 5, "unit_price": 100},
            {"product_id": p3["id"], "qty": 1},
        ]})
        d = r.json()
        p3unit = p3["price_per_pack"] if p3["price_per_pack"] is not None else round(p3["price_per_stem"] * (p3["pack_qty"] or 1), 2)
        check(r.status_code == 200 and len(d["items"]) == 2, "состав изменён: одна позиция удалена, одна добавлена")
        check(abs(d["total"] - (500 + p3unit)) < 0.01, f"сумма пересчитана ({d['total']})")
        check(any("Изменён состав" in (h["comment"] or "") for h in d["history"]), "изменение состава в истории")
        dup = [{"id": d["items"][0]["id"], "qty": 1}, {"id": d["items"][0]["id"], "qty": 1}]
        r = mgr.put(f"/admin/orders/{o['id']}/items", json={"items": dup})
        check(r.status_code == 422 and abs(mgr.get(f"/admin/orders/{o['id']}").json()["total"] - d["total"]) < 0.01,
              "одна строка дважды — отказ, сумма не задвоилась")
        check(mgr.patch(f"/admin/orders/{o['id']}", json={"phone": "12"}).status_code == 422,
              "неверный телефон в заказе не стирает номер")
        r = mgr.patch(f"/admin/orders/{o['id']}", json={"comment": "Новый комментарий", "phone": "+7 999 000-11-22"})
        check(r.json()["comment"] == "Новый комментарий" and r.json()["contact"]["phone"] == "+79990001122", "контакты/комментарий отредактированы")
        r = mgr.post(f"/admin/orders/{o['id']}/notes", json={"text": "Клиент просит упаковку покрепче"})
        check(r.json()["notes"][-1]["by"] == "Менеджер", "внутренняя заметка с автором")
        mgr.post(f"/admin/orders/{o['id']}/status", json={"status": "done"})
        check(mgr.put(f"/admin/orders/{o['id']}/items", json={"items": [{"id": it0["id"], "qty": 1}]}).status_code == 409,
              "завершённый заказ не редактируется")
        check(mgr.post(f"/admin/orders/{o['id']}/status", json={"status": "processing"}).status_code == 403,
              "менеджер не может вернуть закрытый заказ")
        check(adm.post(f"/admin/orders/{o['id']}/status", json={"status": "processing"}).status_code == 200,
              "владелец может вернуть закрытый заказ в работу")

        print("6. Отмена клиентом, поиск, фильтры, выгрузка")
        body2 = dict(body, idempotency_key=uuid.uuid4().hex, comment=None, expected_total=None,
                     items=[{"product_id": p2["id"], "qty": 3}])
        o2 = me.post("/orders", json=body2).json()
        check(o2["number"] == 2, "сквозная нумерация")
        check(me.post(f"/orders/{o2['id']}/cancel").json()["status"] == "cancelled", "клиент отменил новый заказ")
        r = me.post(f"/orders/{o2['id']}/cancel")
        check(r.status_code == 200 and r.json()["status"] == "cancelled", "повторная отмена (двойной клик) — без ошибки")
        check(me.post(f"/orders/{o['id']}/cancel").status_code == 409, "заказ в работе клиент отменить не может")
        rep = me.post(f"/orders/{o['id']}/repeat").json()
        check(len(rep["lines"]) == 2 and not rep["missing"], "повтор заказа — позиции по текущим ценам")
        lst = adm.get("/admin/orders", params={"q": "9990001122"}).json()
        check(lst["total"] == 1, "поиск по телефону")
        lst = adm.get("/admin/orders", params={"q": "2"}).json()
        check(lst["items"] and lst["items"][0]["number"] == 2, "поиск по номеру")
        lst = adm.get("/admin/orders", params={"status": ["cancelled"]}).json()
        check(lst["total"] == 1 and lst["counts"]["cancelled"] == 1, "фильтр по статусу и счётчики")
        lst = adm.get("/admin/orders", params={"q": p3["title"][:12]}).json()
        check(lst["total"] >= 1, "поиск по товару в заказе")
        x = adm.get("/admin/orders-export.xlsx")
        wb = openpyxl.load_workbook(io.BytesIO(x.content))
        check(x.status_code == 200 and wb["Заказы"].max_row == 3 and wb["Позиции"].max_row >= 3,
              f"выгрузка XLSX: {wb['Заказы'].max_row - 1} заказа, {wb['Позиции'].max_row - 1} позиций")

        print("7. CRM и сводка")
        cl = adm.get("/admin/customers", params={"q": "ivan_flowers"}).json()
        check(cl["total"] == 1 and cl["items"][0]["id"] == cust_id, "поиск клиента по Telegram-нику")
        cl = adm.get("/admin/customers", params={"q": "89161234567"}).json()
        check(cl["total"] == 1, "поиск клиента по телефону в формате 8…")
        c = adm.get(f"/admin/customers/{cust_id}").json()
        check(c["stats"]["orders"] == 1 and c["stats"]["cancelled"] == 1, "в CRM: 1 заказ + 1 отменённый")
        check("telegram" in c["identities"] and c["identities"]["telegram"]["username"] == "ivan_flowers", "Telegram ID в карточке")
        check(len(c["favorites"]) >= 1 and len(c["activity"]) >= 3, "частые позиции и активность")
        c = adm.patch(f"/admin/customers/{cust_id}", json={"company": "ИП Иванов", "notes": "VIP"}).json()
        check(c["company"] == "ИП Иванов" and c["notes"] == "VIP", "редактирование клиента")
        c = adm.post(f"/admin/customers/{cust_id}/notes", json={"text": "Берёт розы по пятницам"}).json()
        check(c["manager_notes"][0]["text"] == "Берёт розы по пятницам", "заметка менеджера")
        dsh = adm.get("/admin/dashboard").json()
        check(dsh["today"]["orders"] == 1 and dsh["orders"]["in_progress"] == 1 and dsh["customers"]["total"] == 2,
              f"сводка: сегодня {dsh['today']}, в работе {dsh['orders']['in_progress']}, клиентов {dsh['customers']['total']}")
        check(dsh["products_active"] == 366 and dsh["price"] is not None and len(dsh["daily"]) == 14, "сводка: товары, прайс, график")

        print("7a. Закупка: отметка на товар без заказа")
        check(mgr.put(f"/admin/supply/marks/{p3['id']}", json={"status": "missing"}).status_code == 403,
              "менеджер без «Закупки» не отмечает товар")
        r = adm.put(f"/admin/supply/marks/{p3['id']}", json={"status": "missing", "note": "недовоз"}).json()
        check([m["product_id"] for m in r["marks"]] == [p3["id"]], f"товар отмечен (в активных заказах: {r['orders']})")
        check(adm.get("/admin/supply").json()["marks"][0]["status"] == "missing", "отметка видна в «Закупке»")
        o3 = me.post("/orders", json=dict(body, idempotency_key=uuid.uuid4().hex, expected_total=None,
                                          items=[{"product_id": p3["id"], "qty": 1}, {"product_id": p2["id"], "qty": 1}])).json()
        d3 = adm.get(f"/admin/orders/{o3['id']}").json()
        st3 = {it["product_id"]: (it["status"], it["status_note"]) for it in d3["items"]}
        check(st3[p3["id"]] == ("missing", "недовоз") and st3[p2["id"]][0] == "ok", f"новый заказ сразу с отметкой: {st3}")
        r = adm.put(f"/admin/supply/marks/{p2['id']}", json={"status": "quality", "note": "брак"}).json()
        d3 = adm.get(f"/admin/orders/{o3['id']}").json()
        check(r["orders"] >= 1 and any(it["product_id"] == p2["id"] and it["status"] == "quality" for it in d3["items"]),
              f"отметка легла в активные заказы ({r['orders']})")
        r = adm.delete(f"/admin/supply/marks/{p2['id']}").json()
        d3 = adm.get(f"/admin/orders/{o3['id']}").json()
        check(all(m["product_id"] != p2["id"] for m in r["marks"]) and
              all(it["status"] == "ok" for it in d3["items"] if it["product_id"] == p2["id"]), "«Нашлось» снимает отметку и в заказах")
        adm.delete(f"/admin/supply/marks/{p3['id']}", params={"orders": "false"})
        adm.post(f"/admin/orders/{o3['id']}/status", json={"status": "cancelled"})

        print("8. Изоляция и права")
        main_c = httpx.Client(base_url=API, timeout=30, headers={"Authorization": adm.headers["Authorization"]})
        check(main_c.get(f"/admin/orders/{o['id']}").status_code == 401, "токен тестовой организации не работает в основной")
        check(guest.get("/admin/orders").status_code == 401, "без входа админка закрыта")
        check(mgr.put("/admin/telegram", json={"recipients": []}).status_code == 403, "менеджер не меняет получателей")
        t = adm.put("/admin/telegram", json={"recipients": [{"chat_id": "111", "name": "A"}, {"chat_id": "111"}, {"chat_id": "-100123", "name": "Группа"}]}).json()
        check([r["chat_id"] for r in t["recipients"]] == ["111", "-100123"], "получатели сохранены без дублей")

        print("9. Двойная отправка")
        # двойная отправка одновременно (автоповтор при обрыве): один заказ и без дубля «нового адреса»
        from concurrent.futures import ThreadPoolExecutor
        par = dict(body, idempotency_key=uuid.uuid4().hex, delivery={
            "type": "internal", "address": "ул. Лесная 2", "title": "Второй магазин", "save": True})
        with ThreadPoolExecutor(2) as ex:
            rs = list(ex.map(lambda _: me.post("/orders", json=par), range(2)))
        ids_ = {x.json().get("id") for x in rs}
        pts2 = [p_ for p_ in me.get("/me/points").json()["items"] if p_["title"] == "Второй магазин"]
        check(all(x.status_code == 201 for x in rs) and len(ids_) == 1 and len(pts2) == 1,
              f"одновременный повтор: один заказ, одна новая точка ({[x.status_code for x in rs]}, {len(ids_)}, {len(pts2)})")
    finally:
        await teardown()
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
