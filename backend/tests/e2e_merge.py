"""Сквозной тест «дописать в открытый заказ» и чата ИП по умолчанию (временная организация, удаляется в конце).

python -m tests.e2e_merge /tmp/price.xls   (API на localhost:8000, воркер обрабатывает прайс)
"""
import asyncio
import secrets
import sys
import time
import uuid
from datetime import date, timedelta

import httpx
from sqlalchemy import delete, func, select

from app.cli import DEFAULT_CATEGORIES, slugify
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.models import (
    AuthIdentity, Category, Customer, CustomerOrg, CustomerOrgMember, CustomerOrgMemberPoint, CustomerPoint, Order,
    OrderMessage, OrderStatusHistory, Session, StaffUser, Tenant,
)
from tests.staff_session import staff_token

API = "http://localhost:8000/api"
SLUG = "e2e-merge"
IP = f"10.250.{secrets.randbelow(250)}.{secrets.randbelow(250) + 1}"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def teardown_db(db):
    t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
    if t:
        await db.execute(delete(OrderMessage).where(OrderMessage.tenant_id == t.id))
        await db.execute(delete(Order).where(Order.tenant_id == t.id))
        await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
        await db.execute(delete(Tenant).where(Tenant.id == t.id))
    await db.commit()


async def setup():
    pw = secrets.token_urlsafe(16)
    async with SessionLocal() as db:
        await teardown_db(db)
        t = Tenant(slug=SLUG, name="E2E merge", title="Тест", manager_name="Т",
                   settings={"match_auto_threshold": 95, "match_review_threshold": 80, "telegram_recipients": []})
        db.add(t)
        await db.flush()
        for i, (n, kw) in enumerate(DEFAULT_CATEGORIES):
            db.add(Category(tenant_id=t.id, name=n, slug=slugify(n), sort=i, match_keywords=kw))
        db.add(StaffUser(tenant_id=t.id, email="own@example.com", password_hash=hash_password(pw), role="owner", name="Владелец"))
        mgr = StaffUser(tenant_id=t.id, email="mgr@example.com", password_hash=hash_password(pw), role="manager", name="Ольга")
        db.add(mgr)
        await db.flush()
        ids, toks = {}, {}
        for who, name, tg in (("me", "Иван", 8101), ("other", "Чужой", 8102), ("po", "Пётр Владелец", 8103),
                              ("pa", "Анна Мира", 8104)):
            c = Customer(tenant_id=t.id, name=name, phone="+7916000" + str(tg), manager_id=mgr.id)
            db.add(c)
            await db.flush()
            db.add(AuthIdentity(tenant_id=t.id, customer_id=c.id, provider="telegram", provider_uid=str(tg),
                                data={}, verified_at=func.now()))
            tok = new_token()
            db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=c.id,
                           expires_at=expires_in(days=1)))
            ids[who], toks[who] = c.id, tok
        org = CustomerOrg(tenant_id=t.id, name="ИП Петров", owner_customer_id=ids["po"], manager_id=mgr.id)
        db.add(org)
        await db.flush()
        pt = CustomerPoint(tenant_id=t.id, customer_id=ids["po"], org_id=org.id, title="Мира", address="ул. Мира 5")
        db.add(pt)
        db.add(CustomerOrgMember(tenant_id=t.id, org_id=org.id, customer_id=ids["po"], role="owner"))
        ma = CustomerOrgMember(tenant_id=t.id, org_id=org.id, customer_id=ids["pa"], role="member")
        db.add(ma)
        await db.flush()
        db.add(CustomerOrgMemberPoint(member_id=ma.id, point_id=pt.id))
        await db.commit()
        return t.id, ids, toks, pt.id


def client(tok=None, staff=None):
    h = {"X-Tenant": SLUG, "X-Real-IP": IP}  # свой «адрес» для лимитов: не делим счётчик с другими прогонами
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    if staff:
        h["Authorization"] = "Bearer " + staff
    return httpx.Client(base_url=API, headers=h, timeout=60)


def wait_ready(c, vid):
    for _ in range(120):
        v = c.get(f"/admin/prices/{vid}").json()
        if v["status"] != "parsing":
            return v
        time.sleep(0.5)
    raise TimeoutError("воркер не обработал прайс")


async def main(path):
    tid, ids, toks, pt = await setup()
    try:
        adm = client(staff=await staff_token(SLUG, "own@example.com"))
        mgr = client(staff=await staff_token(SLUG, "mgr@example.com"))
        me, other, pa = client(toks["me"]), client(toks["other"]), client(toks["pa"])

        print("0. Прайс")
        r = adm.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
        v = wait_ready(adm, r.json()["id"])
        adm.post(f"/admin/prices/{v['id']}/publish").raise_for_status()
        prods = client().get("/catalog/products", params={"limit": 3, "sort": "price_desc"}).json()["items"]
        p1, p2, p3 = prods[0], prods[1], prods[2]

        def quote(items):
            return me.post("/cart/quote", json={"items": items}).json()["total"]

        D = str(date.today() + timedelta(days=3))
        items = [{"product_id": p1["id"], "qty": 2}, {"product_id": p2["id"], "qty": 1}]
        body = {"items": items, "name": "Иван", "phone": "+79161234567", "desired_date": D,
                "expected_total": quote(items), "idempotency_key": uuid.uuid4().hex,
                "delivery": {"type": "internal", "title": "Магазин", "address": "ул. Мира 1", "save": True}}
        r = me.post("/orders", json=body)
        check(r.status_code == 201, f"заказ A оформлен ({r.status_code})")
        A = r.json()
        point = A["delivery"]["point_id"]

        print("1. Кандидаты")
        q = {"kind": "order", "desired_date": D, "type": "internal", "point_id": point}
        c = me.get("/cart/merge", params=q).json()["items"]
        check([x["id"] for x in c] == [A["id"]] and c[0]["positions"] == 2, f"тот же адрес и дата → заказ A ({c})")
        qa = {k: v for k, v in q.items() if k != "point_id"}
        check(len(me.get("/cart/merge", params={**qa, "address": "ул. мира  1"}).json()["items"]) == 1,
              "адрес текстом тоже совпадает")
        check(me.get("/cart/merge", params={**q, "desired_date": str(date.today() + timedelta(days=4))}).json()["items"] == [],
              "другая дата → нет кандидата")
        check(me.get("/cart/merge", params={**q, "type": "external"}).json()["items"] == [], "другой способ → нет")
        check(me.get("/cart/merge", params={**q, "kind": "preorder"}).json()["items"] == [], "предзаказ → нет")
        check(other.get("/cart/merge", params=q).json()["items"] == [], "чужой заказ не предлагается")

        print("2. Дописать")
        add = [{"product_id": p1["id"], "qty": 3}, {"product_id": p3["id"], "qty": 1}]
        mb = {"order_id": A["id"], "kind": "order", "desired_date": D, "delivery": {"type": "internal", "point_id": point},
              "items": add, "expected_total": quote(add), "idempotency_key": uuid.uuid4().hex, "comment": "К утру"}
        check(other.post("/cart/merge", json={**mb, "idempotency_key": uuid.uuid4().hex}).status_code == 404,
              "в чужой заказ дописать нельзя")
        r = me.post("/cart/merge", json=mb)
        check(r.status_code == 200 and r.json().get("merged"), f"дописано ({r.status_code} {r.text[:200]})")
        o = r.json()
        q1 = {it["product_id"]: it["qty"] for it in o["items"]}
        check(q1.get(p1["id"]) == 5 and q1.get(p3["id"]) == 1 and len(o["items"]) == 3, f"количества сложились ({q1})")
        check(abs(o["total"] - (A["total"] + mb["expected_total"])) < 0.02, "сумма пересчитана")
        r2 = me.post("/cart/merge", json=mb)
        q2 = {it["product_id"]: it["qty"] for it in r2.json()["items"]}
        check(r2.status_code == 200 and q2 == q1, "повтор с тем же ключом не дописывает второй раз")
        bad = {**mb, "idempotency_key": uuid.uuid4().hex, "expected_total": mb["expected_total"] + 100}
        check(me.post("/cart/merge", json=bad).json().get("detail", {}).get("code") == "cart_changed",
              "другая ожидаемая сумма → cart_changed")
        async with SessionLocal() as db:
            msgs = (await db.execute(select(OrderMessage.text).where(OrderMessage.order_id == A["id"]))).scalars().all()
            hist = (await db.execute(select(OrderStatusHistory).where(
                OrderStatusHistory.order_id == A["id"], OrderStatusHistory.source == "customer",
                OrderStatusHistory.from_status == "new"))).scalars().all()
        check(any(m.startswith("Клиент дописал:") and "К утру" in m for m in msgs), "системная строка в чате заказа")
        check(len(hist) == 1 and hist[0].comment.startswith("Клиент дописал"), "запись в истории заказа — одна")

        print("3. Уведомление менеджеру")
        from app.notify import service as ns, staff_notify, telegram as tg

        got = []

        async def fake_fanout(db, tenant, people, tg_chats, base_key, kind, ref_id, text, markup, push_text, **kw):
            got.append((kind, [p.email for p in people], push_text))
            return False

        async def off():
            return False
        real = staff_notify.fanout, tg.enabled
        staff_notify.fanout, tg.enabled = fake_fanout, off
        try:
            async with SessionLocal() as db:
                await ns.notify_order(db, A["id"], f"added:{hist[0].id}")
        finally:
            staff_notify.fanout, tg.enabled = real
        check(got and got[0][1] == ["mgr@example.com"] and "дописал" in got[0][2][0], f"push менеджеру ({got})")

        print("4. Правила менеджера и принятие")
        mgr.put("/admin/client-rules/mine", json={"rules": {"merge_open": False}}).raise_for_status()
        check(me.get("/cart/merge", params=q).json()["items"] == [], "merge_open выключен → кандидата нет")
        mgr.put("/admin/client-rules/mine", json={"rules": {}, "reset": True}).raise_for_status()
        check(len(me.get("/cart/merge", params=q).json()["items"]) == 1, "снова включён → кандидат есть")
        mgr.post(f"/admin/orders/{A['id']}/status", json={"status": "accepted"}).raise_for_status()
        r = me.post("/cart/merge", json={**mb, "idempotency_key": uuid.uuid4().hex})
        check(r.status_code == 409 and r.json()["detail"]["code"] == "merge_unavailable", f"принят менеджером → 409 ({r.text[:160]})")
        check(me.get("/cart/merge", params=q).json()["items"] == [], "принятый заказ не предлагается")

        print("5. ИП: чат заказа по умолчанию")
        ob = {"items": items, "name": "Анна", "phone": "+79160008104", "desired_date": D, "expected_total": quote(items),
              "delivery": {"type": "pickup", "point_id": pt}}
        r = pa.post("/orders", json={**ob, "idempotency_key": uuid.uuid4().hex})
        check(r.status_code == 201 and r.json().get("chat_in_common") is False, f"по умолчанию — ветка адреса ({r.text[:120]})")
        B = r.json()
        c = pa.get("/cart/merge", params={"kind": "order", "desired_date": D, "type": "pickup", "point_id": pt}).json()["items"]
        check([x["id"] for x in c] == [B["id"]], "ИП: открытый заказ своего адреса предлагается")
        mgr.put("/admin/client-rules/mine", json={"rules": {"org_chat": "common"}}).raise_for_status()
        r = pa.post("/orders", json={**ob, "idempotency_key": uuid.uuid4().hex, "desired_date": str(date.today() + timedelta(days=5))})
        check(r.status_code == 201 and r.json().get("chat_in_common") is True, "org_chat=common → chat_in_common")
    finally:
        async with SessionLocal() as db:
            await teardown_db(db)
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
