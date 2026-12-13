"""Временная демо-организация для визуальной проверки (домен demo.test). Не для продакшена.

python tests/visual_demo.py setup /tmp/price.xls  → печатает JSON с токенами (действуют только для demo.test)
python tests/visual_demo.py teardown
"""
import asyncio
import json
import sys
import time
import uuid
from datetime import date, timedelta

import httpx
from sqlalchemy import delete, func, select

from app.cli import DEFAULT_CATEGORIES, ensure_default_tree, slugify
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.models import AuthIdentity, Category, Customer, Order, Session, StaffUser, Tenant

API = "http://localhost:8000/api"
SLUG, DOMAIN = "demo-visual", "demo.test"


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def setup(path):
    await teardown()
    async with SessionLocal() as db:
        t = Tenant(slug=SLUG, name="Цветомания", title="Актуальный прайс", manager_name="Татьяна", domain=DOMAIN,
                   settings={"match_auto_threshold": 95, "match_review_threshold": 80, "telegram_recipients": []})
        db.add(t)
        await db.flush()
        await ensure_default_tree(db, t, [], log=lambda *_: None)  # стартовое дерево модуля «Цветы»
        staff = StaffUser(tenant_id=t.id, email="demo@example.com", password_hash=hash_password(uuid.uuid4().hex),
                          role="owner", name="Татьяна")
        db.add(staff)
        await db.flush()
        custs = []
        for name, phone, company, tgu in (("Иван Петров", "+79161234567", "Цветочный магазин «Роза»", "ivan_flowers"),
                                          ("Мария", "+79035550011", None, None),
                                          ("Ольга Смирнова", "+79267778899", "Студия флористики", "olga_floral")):
            c = Customer(tenant_id=t.id, name=name, phone=phone, company=company)
            db.add(c)
            await db.flush()
            if tgu:
                db.add(AuthIdentity(tenant_id=t.id, customer_id=c.id, provider="telegram", provider_uid=str(10000 + c.id),
                                    data={"username": tgu}, verified_at=func.now()))
            custs.append(c)
        toks = {"staff": new_token()}
        db.add(Session(token_hash=token_hash(toks["staff"]), tenant_id=t.id, subject_type="staff", subject_id=staff.id,
                       expires_at=expires_in(hours=2)))
        for i, c in enumerate(custs):
            toks[f"c{i}"] = new_token()
            db.add(Session(token_hash=token_hash(toks[f"c{i}"]), tenant_id=t.id, subject_type="customer", subject_id=c.id,
                           expires_at=expires_in(hours=2)))
        await db.commit()

    s = httpx.Client(base_url=API, headers={"X-Tenant": SLUG, "Authorization": f"Bearer {toks['staff']}"}, timeout=60)
    v = s.post("/admin/prices/upload", files={"file": ("Прайс 09.12.xls", open(path, "rb").read(), "application/octet-stream")}).json()
    for _ in range(120):
        if s.get(f"/admin/prices/{v['id']}").json()["status"] != "parsing":
            break
        time.sleep(0.5)
    s.post(f"/admin/prices/{v['id']}/publish").raise_for_status()
    prods = s.get("/catalog/products", params={"limit": 60}).json()["items"]
    plan = [(0, [(0, 3), (5, 2), (9, 1), (14, 4)], "Позвоните до 10:00, пожалуйста", 2, "processing"),
            (1, [(20, 1), (21, 1)], None, None, None),
            (2, [(30, 5), (33, 2), (40, 1)], "Для свадебного заказа", 4, "accepted"),
            (0, [(2, 2)], None, None, None)]
    for ci, lines, comment, dd, st in plan:
        c = httpx.Client(base_url=API, headers={"X-Tenant": SLUG, "Authorization": f"Bearer {toks[f'c{ci}']}"}, timeout=60)
        me = c.get("/me").json()
        o = c.post("/orders", json={
            "items": [{"product_id": prods[k]["id"], "qty": q} for k, q in lines], "name": me["name"], "phone": me["phone"],
            "company": me["company"], "comment": comment, "desired_date": str(date.today() + timedelta(days=dd)) if dd else None,
            "idempotency_key": uuid.uuid4().hex}).json()
        if st:
            s.post(f"/admin/orders/{o['id']}/status", json={"status": "accepted"})
            if st != "accepted":
                s.post(f"/admin/orders/{o['id']}/status", json={"status": st})
            s.post(f"/admin/orders/{o['id']}/notes", json={"text": "Уточнить наличие у поставщика"})
        toks.setdefault("order_id", o["id"])
    print(json.dumps(toks))


if __name__ == "__main__":
    if sys.argv[1] == "setup":
        asyncio.run(setup(sys.argv[2]))
    else:
        asyncio.run(teardown())
