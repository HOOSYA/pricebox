"""Сквозной тест команды: старший менеджер, менеджеры, закупка; закрепление клиентов, видимость заказов,
кому идут уведомления, окно приёма заказов. Отдельный тестовый арендатор, удаляется в конце.

docker compose exec -T api python -m tests.e2e_team /tmp/price.xls
"""
import asyncio
import sys
import time
import uuid
from datetime import datetime

import httpx
from sqlalchemy import delete, select

from app.cli import DEFAULT_CATEGORIES, slugify
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.models import Category, Customer, Order, Session, StaffUser, Tenant
from app.orders import team
from tests.staff_session import staff_token

import os
API = os.environ.get("E2E_API", "http://localhost:8000/api")
SLUG = "e2e-team"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def setup():
    async with SessionLocal() as db:
        await teardown()
        t = Tenant(slug=SLUG, name="E2E", title="Тест", settings={"match_auto_threshold": 95, "match_review_threshold": 80,
                                                                    "telegram_recipients": [{"chat_id": "-1001", "name": "Общий"}]})
        db.add(t)
        await db.flush()
        for i, (n, kw) in enumerate(DEFAULT_CATEGORIES):
            db.add(Category(tenant_id=t.id, name=n, slug=slugify(n), sort=i, match_keywords=kw))
        ids = {}
        for email, role, tg in (("senior@t", "admin", 701), ("m1@t", "manager", 702), ("m2@t", "manager", 703),
                                ("buy@t", "purchasing", 704), ("wh@t", "storekeeper", 705)):
            s = StaffUser(tenant_id=t.id, email=email, password_hash=hash_password(uuid.uuid4().hex), role=role,
                          name=email.split("@")[0], telegram_id=tg)
            db.add(s)
            await db.flush()
            ids[email] = s.id
        cust = {}
        for name, mgr in (("Клиент М1", ids["m1@t"]), ("Клиент М2", ids["m2@t"]), ("Ничейный", None)):
            c = Customer(tenant_id=t.id, name=name, manager_id=mgr)
            db.add(c)
            await db.flush()
            tok = new_token()
            db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=c.id,
                           expires_at=expires_in(days=1)))
            cust[name] = (c.id, tok)
        await db.commit()
        return t.id, ids, cust


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


def client(tok=None):
    h = {"X-Tenant": SLUG}
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return httpx.Client(base_url=API, headers=h, timeout=60)


async def main(path):
    tid, ids, cust = await setup()
    try:
        sen = client(await staff_token(SLUG, "senior@t"))
        m1 = client(await staff_token(SLUG, "m1@t"))
        m2 = client(await staff_token(SLUG, "m2@t"))
        buy = client(await staff_token(SLUG, "buy@t"))
        guest = client()

        print("0. Закупка публикует прайс")
        r = buy.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
        check(r.status_code in (200, 201), f"закупка загружает прайс ({r.status_code})")
        vid = r.json()["id"]
        for _ in range(120):
            v = buy.get(f"/admin/prices/{vid}").json()
            if v["status"] != "parsing":
                break
            time.sleep(0.5)
        r = buy.post(f"/admin/prices/{vid}/publish")
        check(r.status_code == 200, f"закупка публикует прайс ({r.status_code} {r.text[:100]})")
        check(buy.get("/admin/orders").status_code == 403, "закупка не видит заказы и контакты клиентов")
        check(buy.get("/admin/customers").status_code == 403, "закупка не видит базу клиентов")
        check(buy.get("/admin/dashboard").status_code == 200, "закупке доступна сводка")
        p = guest.get("/catalog/products", params={"limit": 1}).json()["items"][0]

        print("1. Заказы уходят закреплённому менеджеру")
        oids = {}
        for name, (cid, tok) in cust.items():
            c = client(tok)
            items = [{"product_id": p["id"], "qty": 1}]
            body = {"items": items, "name": name, "phone": "+79160000000", "idempotency_key": uuid.uuid4().hex,
                    "expected_total": guest.post("/cart/quote", json={"items": items}).json()["total"]}
            r = c.post("/orders", json=body)
            check(r.status_code == 201, f"заказ «{name}» создан ({r.status_code} {r.text[:120]})")
            oids[name] = r.json()["id"]
        async with SessionLocal() as db:
            os_ = {o.id: o for o in (await db.execute(select(Order).where(Order.tenant_id == tid))).scalars()}
            check(os_[oids["Клиент М1"]].manager_id == ids["m1@t"], "заказ клиента М1 закреплён за М1")
            check(os_[oids["Ничейный"]].manager_id is None, "заказ ничейного клиента — без менеджера")
            t = await db.get(Tenant, tid)
            staff = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tid))).scalars())
            check(team.order_recipients(t, staff, ids["m1@t"], "order_new") == ["702"], "уведомление — только менеджеру М1")
            r_none = team.order_recipients(t, staff, None, "order_new")
            check(set(r_none) == {"701", "-1001"}, f"ничейный заказ — старшему и общему чату ({r_none})")
            check(team.order_recipients(t, staff, ids["m1@t"], "items") == ["704", "702"], "отметки по позициям — закупке и менеджеру")

        print("2. Видимость")
        l1 = m1.get("/admin/orders").json()
        check([o["id"] for o in l1["items"]] == [oids["Клиент М1"]], "М1 видит только заказ своего клиента")
        check(m1.get(f"/admin/orders/{oids['Клиент М2']}").status_code == 404, "чужой заказ М1 не открыть")
        check(m1.get(f"/admin/customers/{cust['Клиент М2'][0]}").status_code == 404, "чужого клиента М1 не открыть")
        check(len(sen.get("/admin/orders").json()["items"]) == 3, "старший видит все заказы")
        un = sen.get("/admin/orders", params={"unassigned": True}).json()["items"]
        check([o["id"] for o in un] == [oids["Ничейный"]], "фильтр «без менеджера»")

        print("3. Назначение менеджера")
        r = m1.put(f"/admin/customers/{cust['Клиент М2'][0]}/manager", json={"manager_id": ids["m1@t"]})
        check(r.status_code == 404, "менеджер не может забрать чужого клиента")
        r = m1.put(f"/admin/customers/{cust['Ничейный'][0]}/manager", json={"manager_id": ids["m2@t"]})
        check(r.status_code in (403, 404), "менеджер не может назначить ничейного клиента другому")
        r = sen.put(f"/admin/customers/{cust['Ничейный'][0]}/manager", json={"manager_id": ids["m2@t"]})
        check(r.status_code == 200, "старший закрепляет клиента за М2")
        check(len(m2.get("/admin/orders").json()["items"]) == 2, "открытый заказ перешёл к М2 вместе с клиентом")

        print("4. Приём заказов")
        cid1, tok1 = cust["Клиент М1"]
        c1 = client(tok1)
        r = m1.put("/admin/ordering/mine", json={"closed": True, "message": "Приём со вторника"})
        check(r.status_code == 200, "М1 закрыл приём для своих клиентов")
        st = c1.get("/ordering").json()
        check(not st["open"] and st["message"] == "Приём со вторника", "клиент М1 видит, что приём закрыт")
        check(client(cust["Клиент М2"][1]).get("/ordering").json()["open"], "у клиентов М2 приём открыт")
        items = [{"product_id": p["id"], "qty": 1}]
        body = {"items": items, "name": "Х", "phone": "+79160000000", "idempotency_key": uuid.uuid4().hex,
                "expected_total": guest.post("/cart/quote", json={"items": items}).json()["total"]}
        r = c1.post("/orders", json=body)
        check(r.status_code == 409 and r.json()["detail"]["code"] == "ordering_closed", "заказ при закрытом приёме → 409")
        check(m1.put("/admin/ordering/shop", json={"closed": True}).status_code == 403, "общий приём менеджеру не доступен")
        m1.put("/admin/ordering/mine", json={"closed": False})
        today = datetime.now(team.TZ).weekday()
        other_days = [d for d in range(7) if d != today]
        r = sen.put("/admin/ordering/shop", json={"schedule": True, "days": other_days, "from": "08:00", "until": "14:00"})
        check(r.status_code == 200, "старший задал расписание для всех")
        st = client(cust["Клиент М2"][1]).get("/ordering").json()
        check(not st["open"] and st["next_open"], f"сегодня приёма нет — показан следующий день ({st['message']})")
        sen.put("/admin/ordering/shop", json={"schedule": False})
        check(c1.get("/ordering").json()["open"], "приём снова открыт")

        print("5. Уведомления сотрудника")
        r = m1.put("/admin/me/notify", json={"events": {"order_status": False}})
        check(r.status_code == 200 and r.json()["notify"]["order_status"] is False, "М1 отключил уведомления о статусах")
        async with SessionLocal() as db:
            t = await db.get(Tenant, tid)
            staff = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tid))).scalars())
            check(team.order_recipients(t, staff, ids["m1@t"], "order_status") == [], "о статусах М1 больше не пишем")
            check(team.order_recipients(t, staff, ids["m1@t"], "order_new") == ["702"], "о новых заказах — пишем")

        print("6. Позиции: нет в наличии → замена → решение клиента")
        prods = guest.get("/catalog/products", params={"limit": 3, "sort": "price_asc"}).json()["items"]
        items = [{"product_id": prods[0]["id"], "qty": 2}, {"product_id": prods[1]["id"], "qty": 1}]
        body = {"items": items, "name": "Клиент М1", "phone": "+79160000000", "idempotency_key": uuid.uuid4().hex,
                "expected_total": guest.post("/cart/quote", json={"items": items}).json()["total"]}
        o = c1.post("/orders", json=body).json()
        oid, i1, i2 = o["id"], o["items"][0]["id"], o["items"][1]["id"]
        total0 = o["total"]
        r = buy.put(f"/admin/orders/{oid}/items/{i1}/status", json={"status": "missing", "note": "не пришла поставка"})
        check(r.status_code == 200, f"закупка отметила «не приехал» ({r.status_code} {r.text[:100]})")
        check(r.json()["contact"] == {} and r.json()["customer"] is None, "закупка не видит контакты клиента в ответе")
        sup = buy.get("/admin/supply").json()["items"]
        check(sup and sup[0]["lines"][0]["status"] == "missing", "в списке закупки проблемная позиция — первой")
        check(m2.put(f"/admin/orders/{oid}/items/{i1}/status", json={"status": "ok"}).status_code == 404, "чужой менеджер не трогает позиции")
        r = m1.post(f"/admin/orders/{oid}/items/{i1}/replacement", json={"product_id": prods[2]["id"], "qty": 2, "note": "та же длина"})
        check(r.status_code == 200 and r.json()["items"][0]["status"] == "replace", "менеджер предложил замену")
        mo = c1.get(f"/orders/{oid}").json()
        check(mo["decisions"] == 1 and mo["items"][0]["replacement"]["title"] == prods[2]["title"], "клиент видит предложение замены")
        check(client(cust["Клиент М2"][1]).post(f"/orders/{oid}/items/{i1}/decision", json={"accept": True}).status_code == 404,
              "чужой клиент не принимает замену")
        r = c1.post(f"/orders/{oid}/items/{i1}/decision", json={"accept": True})
        it = r.json()["items"][0]
        check(r.status_code == 200 and it["status"] == "replaced" and it["title"] == prods[2]["title"], "клиент согласился — позиция заменена")
        check(c1.post(f"/orders/{oid}/items/{i1}/decision", json={"accept": False}).status_code == 409, "повторное решение не проходит")
        exp = round(r.json()["items"][1]["line_total"] + it["line_total"], 2)
        check(abs(r.json()["total"] - exp) < 0.01, f"сумма пересчитана ({total0} → {r.json()['total']})")
        r = m1.post(f"/admin/orders/{oid}/items/{i2}/replacement", json={"product_id": prods[0]["id"], "qty": 1})
        r = c1.post(f"/orders/{oid}/items/{i2}/decision", json={"accept": False})
        check(r.json()["items"][1]["status"] == "removed" and abs(r.json()["total"] - it["line_total"]) < 0.01,
              "отказ от замены — позиция убрана, сумма без неё")
        r = buy.put(f"/admin/orders/{oid}/items/{i2}/status", json={"status": "missing"})
        check(r.status_code == 409 and abs(c1.get(f"/orders/{oid}").json()["total"] - it["line_total"]) < 0.01,
              "отметка закупки не возвращает убранную позицию в сумму")
        check(m1.post(f"/admin/orders/{oid}/items/{i1}/remove", json={}).status_code == 409, "последнюю позицию убрать нельзя")
        r = m1.post(f"/admin/orders/{oid}/items/{i1}/restore")
        check(r.status_code == 200 and r.json()["items"][0]["title"] == o["items"][0]["title"], "откат замены возвращает исходный товар")

        print("7. Чат по заказу и события")
        import threading
        got = []

        def listen():
            with httpx.Client(base_url=API, headers={"X-Tenant": SLUG, "Authorization": f"Bearer {tok1}"}, timeout=15) as cl:
                try:
                    with cl.stream("GET", "/me/events") as resp:
                        for line in resp.iter_lines():
                            if line.startswith("data:") and '"message"' in line:
                                got.append(line)
                                return
                except Exception as e:  # noqa: BLE001
                    got.append(f"ERR {e}")
        th = threading.Thread(target=listen, daemon=True)
        th.start()
        time.sleep(1.0)
        r = c1.post(f"/orders/{oid}/messages", json={"text": "Можно розы покороче?"})
        check(r.status_code == 201, "клиент написал в чат заказа")
        th.join(10)
        check(got and '"message"' in got[0], f"клиенту пришло событие в реальном времени ({got[:1]})")
        lst = m1.get("/admin/orders").json()["items"]
        check(next(x for x in lst if x["id"] == oid)["unread"] == 1, "у менеджера непрочитанное сообщение в списке")
        msgs = m1.get(f"/admin/orders/{oid}/messages").json()["items"]
        check(any(m["author"] == "customer" and "покороче" in m["text"] for m in msgs), "менеджер видит сообщение")
        check(any(m["author"] == "system" for m in msgs), "в чате видна история замен")
        check(next(x for x in m1.get("/admin/orders").json()["items"] if x["id"] == oid)["unread"] == 0, "прочитано после открытия")
        check(m1.post(f"/admin/orders/{oid}/messages", json={"text": "Да, есть 50 см"}).status_code == 201, "менеджер ответил")
        check(m2.get(f"/admin/orders/{oid}/messages").status_code == 404, "чужой менеджер чат не видит")
        check(buy.get(f"/admin/orders/{oid}/messages").status_code == 403, "закупка чат не видит")
        mo = c1.get(f"/orders/{oid}").json()
        check(mo["unread"] >= 1, "у клиента непрочитанные (ответ + система)")
        cm = c1.get(f"/orders/{oid}/messages").json()["items"]
        check(cm[-1]["text"] == "Да, есть 50 см" and cm[-1]["by"] == "m1", "клиент видит ответ с именем менеджера")
        check(c1.get(f"/orders/{oid}").json()["unread"] == 0, "у клиента всё прочитано")

        print("8. Склад: сборка, отметки через менеджера, изменение состава")
        wh = client(await staff_token(SLUG, "wh@t"))
        items = [{"product_id": prods[0]["id"], "qty": 2}, {"product_id": prods[1]["id"], "qty": 3}]
        body = {"items": items, "name": "Клиент М1", "phone": "+79160000000", "idempotency_key": uuid.uuid4().hex,
                "expected_total": guest.post("/cart/quote", json={"items": items}).json()["total"]}
        o = c1.post("/orders", json=body).json()
        wid, w1, w2 = o["id"], o["items"][0]["id"], o["items"][1]["id"]
        check(wh.get(f"/admin/warehouse/{wid}").status_code == 404, "новый (не принятый) заказ на склад не попадает")
        check(wh.get("/admin/orders").status_code == 403, "кладовщик не видит заказы с ценами")
        m1.post(f"/admin/orders/{wid}/status", json={"status": "accepted"})
        wall = wh.get("/admin/warehouse").json()
        check(any(x["id"] == wid for x in wall["items"]), "принятый заказ на стене склада")
        d = wh.post(f"/admin/warehouse/{wid}/start", json={}).json()
        check("total" not in d and all("unit_price" not in x for x in d["items"]), "у кладовщика нет цен и сумм")
        wh.post(f"/admin/warehouse/{wid}/items/{w1}/pick", json={"picked": 2})
        r = wh.post(f"/admin/warehouse/{wid}/done")
        check(r.status_code == 409, "нельзя закончить сборку, пока не все позиции отмечены")
        r = wh.post(f"/admin/warehouse/{wid}/items/{w2}/mark", json={"mark": "short", "qty": 1, "note": "осталось мало"})
        check(r.status_code == 200, "кладовщик: «взял меньше»")
        check(next(x for x in c1.get(f"/orders/{wid}").json()["items"] if x["id"] == w2)["status"] == "ok",
              "клиент отметку склада не видит, пока менеджер не подтвердит")
        check(wh.post(f"/admin/warehouse/{wid}/done").status_code == 200, "сборка закончена")
        r = m1.post(f"/admin/orders/{wid}/items/{w2}/wh-mark", json={"action": "publish"})
        check(r.status_code == 200 and next(x for x in r.json()["items"] if x["id"] == w2)["status"] == "missing",
              "менеджер подтвердил отметку склада — она стала отметкой позиции")
        d = m1.get(f"/admin/orders/{wid}").json()
        check(d["warehouse"]["state"] == "picked", "у менеджера: заказ собран кладовщиком")
        r = m1.put(f"/admin/orders/{wid}/items", json={"items": [{"id": w1, "qty": 4}, {"id": w2, "qty": 3}]})
        check(r.status_code == 200 and r.json()["warehouse"]["state"] == "picking",
              "менеджер добавил упаковок — заказ вернулся в сборку")
        check(m2.post(f"/admin/orders/{wid}/items/{w2}/wh-mark", json={"action": "dismiss"}).status_code == 404,
              "чужой менеджер отметки склада не трогает")

        # «взял меньше» с уменьшением: менеджер уменьшает количество до wh_qty, сумма пересчитывается
        quote = guest.post("/cart/quote", json={"items": [{"product_id": prods[0]["id"], "qty": 3}]}).json()
        o2 = c1.post("/orders", json={"items": [{"product_id": prods[0]["id"], "qty": 3}], "name": "Клиент М1",
                                      "phone": "+79160000000", "idempotency_key": uuid.uuid4().hex,
                                      "expected_total": quote["total"]}).json()
        wid2, w2i = o2["id"], o2["items"][0]["id"]
        m1.post(f"/admin/orders/{wid2}/status", json={"status": "accepted"})
        wh.post(f"/admin/warehouse/{wid2}/start", json={})
        wh.post(f"/admin/warehouse/{wid2}/items/{w2i}/mark", json={"mark": "short", "qty": 1})
        r = m1.post(f"/admin/orders/{wid2}/items/{w2i}/wh-mark", json={"action": "publish", "reduce": True})
        it2 = next(x for x in r.json()["items"] if x["id"] == w2i)
        check(r.status_code == 200 and it2["qty"] == 1 and it2["status"] == "ok",
              "менеджер уменьшил «взял меньше» до 1 уп. — позиция остаётся в заказе")
        check(abs(r.json()["total"] - it2["unit_price"]) < 0.01, "сумма заказа пересчитана после уменьшения")
        check(m1.post(f"/admin/orders/{wid2}/items/{w2i}/wh-mark", json={"action": "publish", "reduce": True}).status_code == 409,
              "повторное подтверждение не уменьшает повторно")
        # Нельзя молча закрыть заказ, пока его собирают
        r = m1.post(f"/admin/orders/{wid2}/status", json={"status": "assembled"})
        check(r.status_code == 409 and r.json().get("detail", {}).get("code") == "order_busy",
              "закрытие во время сборки — 409 order_busy")
        r = m1.post(f"/admin/orders/{wid2}/status", json={"status": "assembled", "force": True})
        check(r.status_code == 200, "force=true переводит в обход сборки")
    finally:
        await teardown()
    print("ИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
