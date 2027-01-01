"""Сквозной тест: клиент сам меняет заказ по правилам (сразу / запросом), менеджер применяет или отклоняет запрос.

Нужна таблица order_change_requests (миграция chreq0101). На общей БД стенда её нет — гонять на отдельной БД:
  /root/fd-tools/stage-test.sh "$PWD" env TESTDB=fd_chreq_test TESTREDIS=8 DROPDB=1 sh tests/testdb_e2e.sh client_edit
"""
import asyncio
import secrets
import sys
import time
import uuid
from datetime import date, timedelta

import httpx
from sqlalchemy import delete, select, update

from app.cli import DEFAULT_CATEGORIES, slugify
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.models import Category, Customer, Order, OrderStatusHistory, Session, StaffUser, Tenant
from tests.staff_session import staff_token

API = "http://localhost:8000/api"
SLUG = "e2e-client-edit"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def setup():
    async with SessionLocal() as db:
        await teardown_in(db)
        t = Tenant(slug=SLUG, name="E2E edit", title="Тест", manager_name="Татьяна",
                   settings={"client_rules": {"items_add": "until_pick", "cancel": "until_pick", "delivery": "until_pick"}})
        db.add(t)
        await db.flush()
        for i, (n, kw) in enumerate(DEFAULT_CATEGORIES):
            db.add(Category(tenant_id=t.id, name=n, slug=slugify(n), sort=i, match_keywords=kw))
        pw = hash_password(secrets.token_urlsafe(16))
        db.add(StaffUser(tenant_id=t.id, email="own@example.com", password_hash=pw, role="owner", name="Владелец"))
        mgr = StaffUser(tenant_id=t.id, email="mgr@example.com", password_hash=pw, role="manager", name="Менеджер")
        db.add(mgr)
        await db.flush()
        me = Customer(tenant_id=t.id, name="Иван", phone="+79161234567", manager_id=mgr.id)
        other = Customer(tenant_id=t.id, name="Чужой")
        db.add_all([me, other])
        await db.flush()
        toks = {}
        for who, cid in (("me", me.id), ("other", other.id)):
            tok = new_token()
            db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=cid,
                           expires_at=expires_in(days=1)))
            toks[who] = tok
        await db.commit()
        return toks


async def teardown_in(db):
    t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
    if t:
        await db.execute(delete(Order).where(Order.tenant_id == t.id))
        await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
        await db.execute(delete(Tenant).where(Tenant.id == t.id))
    await db.commit()


async def teardown():
    async with SessionLocal() as db:
        await teardown_in(db)


async def set_wh(oid: int, state):
    async with SessionLocal() as db:
        await db.execute(update(Order).where(Order.id == oid).values(wh_state=state))
        await db.commit()


async def history_sources(oid: int) -> list[str]:
    async with SessionLocal() as db:
        return list((await db.execute(select(OrderStatusHistory.source).where(OrderStatusHistory.order_id == oid))).scalars())


def wait_ready(c, vid):
    for _ in range(120):
        v = c.get(f"/admin/prices/{vid}").json()
        if v["status"] != "parsing":
            return v
        time.sleep(0.5)
    raise TimeoutError("воркер не обработал прайс")


def line(o, pid):
    return next((it for it in o["items"] if it["product_id"] == pid), None)


async def main(path):
    toks = await setup()
    try:
        adm = httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=60)
        adm.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "own@example.com")
        mgr = httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=60)
        mgr.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "mgr@example.com")
        me = httpx.Client(base_url=API, headers={"X-Tenant": SLUG, "Authorization": f"Bearer {toks['me']}"}, timeout=60)
        other = httpx.Client(base_url=API, headers={"X-Tenant": SLUG, "Authorization": f"Bearer {toks['other']}"}, timeout=60)
        guest = httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=60)

        print("0. Прайс и заказ")
        r = adm.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
        v = wait_ready(adm, r.json()["id"])
        adm.post(f"/admin/prices/{v['id']}/publish").raise_for_status()
        p1, p2, p3 = guest.get("/catalog/products", params={"limit": 3, "sort": "price_desc"}).json()["items"]
        items = [{"product_id": p1["id"], "qty": 2}, {"product_id": p2["id"], "qty": 1}]

        def new_order():
            body = {"items": items, "name": "Иван", "phone": "+79161234567", "idempotency_key": uuid.uuid4().hex,
                    "delivery": {"type": "pickup"}}
            r = me.post("/orders", json=body)
            assert r.status_code == 201, r.text
            return r.json()

        o = new_order()
        d = me.get(f"/orders/{o['id']}").json()
        check(d["can"] == {"items_add": "direct", "items_remove": "direct", "cancel": "direct", "delivery": "direct"},
              f"«Новый»: всё сразу ({d.get('can')})")
        check(d["change_request"] is None, "запросов нет")

        print("1. Чужой заказ")
        check(other.get(f"/orders/{o['id']}").status_code == 404, "чужой заказ не виден (404)")
        check(other.post(f"/orders/{o['id']}/edit/items", json={"add": [{"product_id": p3["id"], "qty": 1}]}).status_code == 404,
              "чужой заказ не правится (404)")
        check(other.post(f"/orders/{o['id']}/cancel").status_code == 404, "чужой заказ не отменяется (404)")
        check(guest.post(f"/orders/{o['id']}/edit/items", json={"add": []}).status_code == 401, "без входа — 401")

        print("2. Прямая правка («Новый»)")
        i1 = line(d, p1["id"])
        i2 = line(d, p2["id"])
        key = uuid.uuid4().hex
        body = {"changes": [{"id": i1["id"], "qty": 3}], "add": [{"product_id": p3["id"], "qty": 2, "unit_price": 1}]}
        r = me.post(f"/orders/{o['id']}/edit/items", json=body, headers={"Idempotency-Key": key})
        check(r.status_code == 200, f"правка принята ({r.status_code} {r.text[:200]})")
        r2 = me.post(f"/orders/{o['id']}/edit/items", json=body, headers={"Idempotency-Key": key})
        d = r2.json()
        l3 = line(d, p3["id"])
        check(r2.status_code == 200 and l3 and l3["qty"] == 2, "повтор с тем же ключом не задваивает")
        q = guest.post("/cart/quote", json={"items": [{"product_id": p3["id"], "qty": 1}]}).json()
        check(abs(l3["unit_price"] - q["lines"][0]["unit_price"]) < 0.01, "цена новой позиции — из прайса, не от клиента")
        check(line(d, p1["id"])["qty"] == 3, "количество изменено")
        check(abs(d["total"] - sum(it["line_total"] for it in d["items"])) < 0.02, "сумма пересчитана")
        msgs = [m["text"] for m in me.get(f"/orders/{o['id']}/messages").json()["items"]]
        check(any(m == f"Клиент добавил: {p3['title']} × 2" for m in msgs), "строка «Клиент добавил» в чате")
        check("customer" in await history_sources(o["id"]), "история: source=customer")
        r = me.post(f"/orders/{o['id']}/edit/items", json={"changes": [{"id": i2["id"], "qty": 0}]})
        check(r.status_code == 200 and line(r.json(), p2["id"]) is None, "позиция удалена")
        check(me.post(f"/orders/{o['id']}/edit/items", json={"changes": [{"id": i1["id"], "qty": 5000}]}).status_code == 422,
              "больше MAX_QTY — 422")
        check(me.post(f"/orders/{o['id']}/edit/items", json={"changes": [{"id": 999999999, "qty": 1}]}).status_code == 422,
              "позиция не из заказа — 422")
        tomorrow = str(date.today() + timedelta(days=1))
        r = me.post(f"/orders/{o['id']}/edit/delivery", json={"desired_date": tomorrow,
                                                               "delivery": {"type": "internal", "address": "ул. Мира 1"}})
        check(r.status_code == 200 and r.json()["desired_date"] == tomorrow and r.json()["delivery"]["address"] == "ул. Мира 1",
              f"дата и доставка изменены сразу ({r.status_code})")
        check(me.post(f"/orders/{o['id']}/edit/delivery", json={"desired_date": "2020-01-01"}).status_code == 422,
              "дата в прошлом — 422")

        print("3. Запрос → применить")
        mgr.post(f"/admin/orders/{o['id']}/status", json={"status": "accepted"}).raise_for_status()
        d = me.get(f"/orders/{o['id']}").json()
        check(d["can"]["items_add"] == "request" and d["can"]["cancel"] == "request", "в работе — запросом")
        total0 = d["total"]
        i1 = line(d, p1["id"])
        r = me.post(f"/orders/{o['id']}/edit/items", json={"changes": [{"id": i1["id"], "qty": 4}],
                                                            "add": [{"product_id": p2["id"], "qty": 1}]})
        d = r.json()
        check(r.status_code == 200 and d["change_request"]["status"] == "pending" and abs(d["total"] - total0) < 0.01,
              "запрос создан, заказ не изменился")
        r = me.post(f"/orders/{o['id']}/edit/delivery", json={"clear_date": True})
        check(r.json()["change_request"]["kind"] == "items" and len(r.json()["change_request"]["lines"]) == 3,
              f"второй запрос дополняет первый ({r.json()['change_request']['lines']})")
        ad = mgr.get(f"/admin/orders/{o['id']}").json()
        cr = ad["change_request"]
        check(cr and cr["can_apply"] and cr["status"] == "pending", "менеджер видит запрос")
        lst = mgr.get("/admin/orders").json()["items"]
        check(any(x["id"] == o["id"] and x["change_request"] for x in lst), "метка «Запрос клиента» в списке")
        r = mgr.post(f"/admin/orders/{o['id']}/change-requests/{cr['id']}/apply", json={"comment": "Готово"})
        ad = r.json()
        check(r.status_code == 200 and ad["change_request"]["status"] == "applied", f"запрос применён ({r.status_code} {r.text[:200]})")
        check(line(ad, p1["id"])["qty"] == 4 and line(ad, p2["id"]) and ad["desired_date"] is None, "изменения внесены")
        check(mgr.post(f"/admin/orders/{o['id']}/change-requests/{cr['id']}/apply", json={}).status_code == 409,
              "повторное применение — 409")
        d = me.get(f"/orders/{o['id']}").json()
        check(d["change_request"]["status"] == "applied", "клиент видит «применён»")

        print("4. Запрос → отклонить")
        r = me.post(f"/orders/{o['id']}/edit/delivery", json={"desired_date": tomorrow})
        rid = r.json()["change_request"]["id"]
        r = mgr.post(f"/admin/orders/{o['id']}/change-requests/{rid}/reject", json={"comment": "На завтра машин нет"})
        check(r.status_code == 200 and r.json()["change_request"]["status"] == "rejected" and r.json()["desired_date"] is None,
              "отклонён, заказ без изменений")
        msgs = [m["text"] for m in me.get(f"/orders/{o['id']}/messages").json()["items"]]
        check(any("отклонил" in m and "машин нет" in m for m in msgs), "строка об отказе в чате")

        print("5. После начала сборки")
        r = me.post(f"/orders/{o['id']}/cancel")
        rid = r.json()["change_request"]["id"]
        check(r.status_code == 200 and r.json()["status"] == "accepted" and r.json()["change_request"]["lines"] == ["отменить заказ"],
              "запрос отмены создан")
        await set_wh(o["id"], "picking")
        ad = mgr.get(f"/admin/orders/{o['id']}").json()
        check(not ad["change_request"]["can_apply"] and "Кладовщик" in (ad["change_request"]["block_reason"] or ""),
              "менеджер видит, что применить нельзя")
        r = mgr.post(f"/admin/orders/{o['id']}/change-requests/{rid}/apply", json={})
        check(r.status_code == 409 and "Кладовщик" in r.text, "применить нельзя — 409")
        d = me.get(f"/orders/{o['id']}").json()
        check(all(v is None for v in d["can"].values()), "клиенту правка недоступна")
        check(me.post(f"/orders/{o['id']}/edit/items", json={"changes": [{"id": i1["id"], "qty": 1}]}).status_code == 409,
              "правка после начала сборки — 409")
        check(mgr.post(f"/admin/orders/{o['id']}/change-requests/{rid}/reject", json={}).status_code == 200,
              "отклонить можно")
        await set_wh(o["id"], None)

        print("6. Прямая отмена и правило off")
        o2 = new_order()
        r = me.post(f"/orders/{o2['id']}/cancel")
        check(r.status_code == 200 and r.json()["status"] == "cancelled", "«Новый» отменён сразу")
        r = adm.put("/admin/client-rules/shop", json={"rules": {"cancel": "off", "items_add": "off"}})
        check(r.status_code == 200, f"правила компании сохранены ({r.status_code})")
        o3 = new_order()
        check(me.post(f"/orders/{o3['id']}/cancel").status_code == 409, "отмена выключена — 409")
        d = me.get(f"/orders/{o3['id']}").json()
        check(me.post(f"/orders/{o3['id']}/edit/items", json={"add": [{"product_id": p3["id"], "qty": 1}]}).status_code == 403,
              "добавление выключено — 403")
    finally:
        await teardown()
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
