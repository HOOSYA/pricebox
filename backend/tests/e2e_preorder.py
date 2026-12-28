"""Сквозной тест: «подешевело / снова в продаже», «Я заказывал», предзаказ и сводка, персональная скидка,
пропавшие клиенты, быстрые ответы, Web Push (шифрование проверяется расшифровкой ключом «браузера»).

docker compose exec -T -e PYTHONPATH=/srv api python tests/e2e_preorder.py /data/uploads/<прайс>.xls
"""
import asyncio
import base64
import hashlib
import hmac
import io
import secrets
import sys
import time
import uuid
from datetime import timedelta
from decimal import Decimal

import httpx
import openpyxl
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, func, select, update

from app.cli import DEFAULT_CATEGORIES, slugify
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash, utcnow
from app.models import Category, Customer, Order, PriceRow, Session, StaffUser, Tenant
from app.notify import push
from tests.staff_session import staff_token

API = "http://localhost:8000/api"
SLUG = "e2e-preorder"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def setup():
    async with SessionLocal() as db:
        await db.execute(delete(Tenant).where(Tenant.slug == SLUG))
        t = Tenant(slug=SLUG, name="E2E", title="Тест", settings={"match_auto_threshold": 95, "match_review_threshold": 80})
        db.add(t)
        await db.flush()
        for i, (n, kw) in enumerate(DEFAULT_CATEGORIES):
            db.add(Category(tenant_id=t.id, name=n, slug=slugify(n), sort=i, match_keywords=kw))
        pw = hash_password(secrets.token_urlsafe(12))
        db.add(StaffUser(tenant_id=t.id, email="own@example.com", password_hash=pw, role="owner", name="Владелец"))
        db.add(StaffUser(tenant_id=t.id, email="buy@example.com", password_hash=pw, role="purchasing", name="Закупка"))
        mgr = StaffUser(tenant_id=t.id, email="mgr@example.com", password_hash=pw, role="manager", name="Ольга")
        db.add(mgr)
        await db.flush()
        me = Customer(tenant_id=t.id, name="Иван", phone="+79160000001", company="Цветы у дома", manager_id=mgr.id)
        lost = Customer(tenant_id=t.id, name="Пётр", phone="+79160000002", manager_id=mgr.id)
        db.add_all([me, lost])
        await db.flush()
        tok = new_token()
        db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=me.id,
                       expires_at=expires_in(days=1)))
        await db.commit()
        return tok, t.id, me.id, lost.id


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


def upload(adm, path) -> int:
    r = adm.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
    return wait_ready(adm, r.json()["id"])["id"]


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def decrypt(body: bytes, ua_priv, auth: bytes) -> bytes:
    """Расшифровка aes128gcm так, как это делает браузер (RFC 8291) — проверка сервера."""
    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    as_pub = body[21:21 + idlen]
    ct = body[21 + idlen:]
    ua_pub = ua_priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = ua_priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    h = lambda k, d: hmac.new(k, d, hashlib.sha256).digest()  # noqa: E731
    ikm = h(h(auth, shared), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")[:32]
    prk = h(salt, ikm)
    cek = h(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = h(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    pt = AESGCM(cek).decrypt(nonce, ct, None)
    assert rs == 4096 and pt.endswith(b"\x02")
    return pt[:-1]


async def main(path):
    tok, tid, me_id, lost_id = await setup()
    try:
        H = {"X-Tenant": SLUG}
        adm = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "own@example.com")}, timeout=60)
        buy = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "buy@example.com")}, timeout=60)
        mgr = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "mgr@example.com")}, timeout=60)
        me = httpx.Client(base_url=API, headers={**H, "Authorization": f"Bearer {tok}"}, timeout=60)
        guest = httpx.Client(base_url=API, headers=H, timeout=60)

        print("1. Подешевело и снова в продаже")
        v1 = upload(adm, path)
        adm.post(f"/admin/prices/{v1}/publish").raise_for_status()
        prods = guest.get("/catalog/products", params={"limit": 3, "sort": "price_desc"}).json()["items"]
        a, b = prods[0], prods[1]
        v2 = upload(adm, path)
        async with SessionLocal() as db:  # во втором прайсе: позиции A нет, позиция B подешевела
            rows = (await db.execute(select(PriceRow).where(PriceRow.version_id == v2))).scalars().all()
            for r in rows:
                if r.match_product_id == a["id"]:
                    r.decision = "skip"
                if r.match_product_id == b["id"]:
                    p = dict(r.parsed)
                    for k in ("price_per_stem", "price_per_pack"):
                        if p.get(k) is not None:
                            p[k] = round(p[k] * 0.8, 2)
                    r.parsed = p
            await db.commit()
        r = adm.post(f"/admin/prices/{v2}/publish")
        check(r.status_code == 200 and r.json()["stats"].get("cheaper") == 1, f"в статистике подешевело 1 ({r.json().get('stats', {}).get('cheaper')})")
        ch = guest.get("/catalog/products", params={"flag": "cheaper"}).json()
        check(ch["total"] == 1 and ch["items"][0]["id"] == b["id"] and ch["items"][0]["prev_price"] > 0,
              "фильтр «Подешевело» и старая цена на карточке")
        v3 = upload(adm, path)
        r = adm.post(f"/admin/prices/{v3}/publish").json()
        back = guest.get("/catalog/products", params={"flag": "back"}).json()

        check(back["total"] == 1 and back["items"][0]["id"] == a["id"] and back["items"][0]["is_back"], "вернувшаяся позиция — «Снова в продаже»")
        check(r["stats"].get("back") == 1 and not r["stats"].get("cheaper"), "подорожание не считается «подешевело»")
        check(guest.get("/catalog/products", params={"flag": "mine"}).json()["total"] == 0, "«Я заказывал» гостю пусто")

        print("2. Персональная скидка")
        r = mgr.patch(f"/admin/customers/{me_id}", json={"discount_pct": 20})
        check(r.status_code == 422, "больше 15% нельзя")
        r = mgr.patch(f"/admin/customers/{me_id}", json={"discount_pct": 10}).json()

        check(r["discount_pct"] == 10 and r["max_discount"] == 15, "скидка 10% у клиента")
        check(me.get("/me").json()["discount_pct"] == 10, "клиент видит свою скидку")
        items = [{"product_id": b["id"], "qty": 2}]
        q = me.post("/cart/quote", json={"items": items}).json()
        o = me.post("/orders", json={"items": items, "name": "Иван", "phone": "+79160000001", "expected_total": q["total"],
                                     "idempotency_key": uuid.uuid4().hex})
        check(o.status_code == 201, f"заказ со скидкой ({o.status_code} {o.text[:150]})")
        o = o.json()
        check(abs(o["subtotal"] - q["total"]) < 0.01 and abs(o["total"] - round(q["total"] * 0.9, 2)) < 0.02 and o["discount_pct"] == 10,
              f"сумма {o['subtotal']} − 10% = {o['total']}")
        d = mgr.put(f"/admin/orders/{o['id']}/discount", json={"discount_pct": 5}).json()
        check(d["discount_pct"] == 5 and abs(d["total"] - round(d["subtotal"] * 0.95, 2)) < 0.02, "менеджер поменял скидку в заказе")
        check(mgr.put(f"/admin/orders/{o['id']}/discount", json={"discount_pct": 16}).status_code == 422, "в заказе тоже не больше 15%")
        mine = me.get("/catalog/products", params={"flag": "mine"}).json()
        check(mine["total"] == 1 and mine["items"][0]["id"] == b["id"], "«Я заказывал» — что брал клиент")

        print("3. Предзаказ")
        check(guest.get("/preorder").json() == {"open": False}, "модуль выключен — предзаказа нет")
        r = adm.put("/admin/modules/preorder", json={"on": True}); check(r.status_code == 200, f"модуль включён ({r.status_code})")
        s = adm.put("/admin/preorder/settings", json={"mode": "closed", "periods": [
            {"from_day": 0, "from": "10:00", "to_day": 1, "to": "18:00"}, {"from_day": 3, "from": "10:00", "to_day": 4, "to": "18:00"}]})
        check(s.status_code == 200 and len(s.json()["settings"]["periods"]) == 2, f"расписание: 2 круга в неделю ({s.status_code})")
        check(guest.get("/preorder").json() == {"open": False}, "закрыт — клиент его не видит")
        check(guest.get("/preorder/products").status_code == 409, "каталог предзаказа закрыт")
        check(mgr.get("/admin/preorder/settings").status_code == 403, "менеджер без права не меняет расписание")
        s = buy.put("/admin/preorder/settings", json={"mode": "open", "periods": s.json()["settings"]["periods"]}).json()
        check(s["state"]["open"] and s["state"]["round"], "закупка открыла предзаказ вручную")
        info = guest.get("/preorder").json()
        check(info["open"] and info["items"] >= 300, f"в предзаказе весь каталог ({info.get('items')})")
        lst = guest.get("/preorder/products", params={"q": a["title"].split()[0], "limit": 100}).json()
        check(any(x["id"] == a["id"] for x in lst["items"]), "карточки и вне текущего прайса тоже в каталоге")
        adm.patch(f"/admin/catalog/products/{a['id']}", json={"no_preorder": True})
        lst = guest.get("/preorder/products", params={"q": a["title"].split()[0], "limit": 100}).json()
        check(not any(x["id"] == a["id"] for x in lst["items"]), "«не показывать в предзаказе» убирает карточку")
        adm.patch(f"/admin/catalog/products/{a['id']}", json={"no_preorder": False})
        cats = guest.get("/preorder/categories").json()
        check(any(c["count"] > 0 for c in cats), "категории предзаказа со счётчиками")
        items = [{"product_id": a["id"], "qty": 3}, {"product_id": b["id"], "qty": 1}]
        q = me.post("/cart/quote", json={"items": items, "preorder": True}).json()
        check(not q["missing"] and len(q["lines"]) == 2, "расчёт предзаказа по последней цене")
        custom = [{"title": "Роза Эксплорер 60 см красная", "qty": 4, "unit": "pack"}]
        r = me.post("/orders", json={"items": items[:1], "custom": custom, "name": "Иван", "phone": "+79160000001",
                                     "idempotency_key": uuid.uuid4().hex, "kind": "order"})
        check(r.status_code == 422, "своя позиция в обычный заказ не принимается")
        r = me.post("/orders", json={"items": items, "custom": custom, "name": "Иван", "phone": "+79160000001", "expected_total": q["total"],
                                     "idempotency_key": uuid.uuid4().hex, "kind": "preorder"})
        check(r.status_code == 201 and r.json()["kind"] == "preorder", f"предзаказ оформлен ({r.status_code} {r.text[:120]})")
        po = r.json()
        ci = next((it for it in po["items"] if it["product_id"] is None), None)
        check(ci and ci["title"] == custom[0]["title"] and ci["qty"] == 4 and ci["unit_price"] == 0 and po["subtotal"] == q["total"],
              f"своя позиция в предзаказе: без цены, сумму не меняет")
        me.put("/cart", params={"kind": "pre"}, json={"lines": [{"id": a["id"], "qty": 2},
                                                                {"id": -5, "custom": True, "title": "Своя", "qty": 1}]})
        me.put("/cart", json={"lines": [{"id": -5, "custom": True, "title": "Своя", "qty": 1}]})
        pl = me.get("/cart", params={"kind": "pre"}).json()["lines"]
        check(pl[0]["id"] == a["id"] and pl[1]["custom"] and me.get("/cart").json()["lines"] == [],
              "корзина предзаказа отдельно от обычной, своя позиция только в предзаказе")
        sm = buy.get("/admin/preorder/summary").json()
        la = next((x for x in sm["lines"] if x["product_id"] == a["id"]), None)
        check(la and la["qty"] == 3 and sm["totals"]["orders"] == 1, "сводка: позиции и количества по кругу")
        check(not sm["see_clients"] and la["orders"] == [], "закупка не видит клиентов в сводке")
        lc = next((x for x in sm["lines"] if x.get("custom")), None)
        check(lc and lc["qty"] == 4 and lc["product_id"] is None, "сводка: свои позиции клиентов отдельной строкой")
        ed = adm.put(f"/admin/orders/{po['id']}/items", json={"items": [
            {"id": it["id"], "qty": it["qty"], "unit_price": 500 if it["product_id"] is None else None} for it in po["items"]]})
        check(ed.status_code == 200 and abs(ed.json()["subtotal"] - (q["total"] + 2000)) < 0.01, "менеджер ставит цену своей позиции")
        sm2 = adm.get("/admin/preorder/summary").json()
        check(sm2["see_clients"] and sm2["lines"][0]["orders"], "владелец видит, кто что заказал")
        x = buy.get("/admin/preorder/summary.xlsx")
        wb = openpyxl.load_workbook(io.BytesIO(x.content))
        check(x.status_code == 200 and wb.active.max_row >= 6, "сводка выгружается в Excel")
        lstd = adm.get("/admin/orders", params={"kind": "preorder"}).json()
        check(lstd["total"] == 1 and lstd["items"][0]["id"] == po["id"], "фильтр заказов «Предзаказы»")
        buy.put("/admin/preorder/settings", json={"mode": "closed", "periods": []})
        r = me.post("/orders", json={"items": items, "name": "Иван", "phone": "+79160000001",
                                     "idempotency_key": uuid.uuid4().hex, "kind": "preorder"})
        check(r.status_code == 409, "в закрытый предзаказ заказать нельзя")
        check(adm.get("/admin/preorder/summary").json()["lines"], "сводка прошлого круга доступна после закрытия")

        print("4. Пропавшие клиенты")
        async with SessionLocal() as db:
            for days in (60, 53, 46, 39):  # раз в неделю, последний раз — 39 дней назад
                db.add(Order(tenant_id=tid, number=900 + days, customer_id=lost_id, status="done", total=Decimal(1000),
                             subtotal=Decimal(1000), created_at=utcnow() - timedelta(days=days), manager_id=None))
            await db.execute(update(Customer).where(Customer.id == lost_id).values(manager_id=None))
            await db.commit()
        lost = adm.get("/admin/customers-lost").json()["items"]
        check(len(lost) == 1 and lost[0]["id"] == lost_id and lost[0]["usual_days"] == 7 and lost[0]["days_since"] >= 39,
              f"Пётр пропал: обычно раз в 7 дней, молчит {lost[0]['days_since'] if lost else '?'}")
        check(mgr.get("/admin/customers-lost").json()["total"] == 0, "менеджер видит только своих")
        check(adm.get("/admin/dashboard").json()["lost"], "на главной админки — список пропавших")

        print("5. Быстрые ответы")
        qr = mgr.get("/admin/quick-replies").json()
        check(len(qr["shared"]) >= 3 and not qr["can_edit_shared"], "общие шаблоны по умолчанию, менеджер их не правит")
        check(mgr.put("/admin/quick-replies", json={"scope": "shared", "items": []}).status_code == 403, "общие правит старший")
        qr = mgr.put("/admin/quick-replies", json={"scope": "mine", "items": [{"title": "Реквизиты", "text": "ИНН 123"}]}).json()
        check(qr["mine"][0]["title"] == "Реквизиты", "свои шаблоны сохранены")

        print("6. Push-уведомления")
        key = guest.get("/push/key").json()["key"]
        check(len(unb64(key)) == 65, "открытый ключ VAPID")
        ua = ec.generate_private_key(ec.SECP256R1())
        ua_pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        auth = secrets.token_bytes(16)
        # адрес — только серверы push браузеров (защита от SSRF); запросы в тесте подменены, наружу ничего не уходит
        bad = {"endpoint": "https://push.example.invalid/sub/1", "p256dh": push.b64u(ua_pub), "auth": push.b64u(auth)}
        check(me.post("/push/subscribe", json=bad).status_code == 422, "подписка на чужой адрес (не сервер push) отклонена")
        sub = {"endpoint": f"https://fcm.googleapis.com/fcm/send/e2e-{uuid.uuid4().hex}", "p256dh": push.b64u(ua_pub), "auth": push.b64u(auth)}
        check(guest.post("/push/subscribe", json=sub).status_code == 401, "гостю подписка не нужна")
        check(me.post("/push/subscribe", json=sub).status_code == 200, "клиент подписал устройство")
        body = push.encrypt(b'{"title":"\xd0\x9f"}', sub["p256dh"], sub["auth"])
        check(decrypt(body, ua, auth) == b'{"title":"\xd0\x9f"}', "шифрование RFC 8291 расшифровывается ключом браузера")
        sent = []

        async def fake_post(client, s, priv, pub, data):
            sent.append(data)
            jwt = push._jwt(priv, s.endpoint)
            ok_sig = len(jwt.split(".")) == 3 and pub == key
            return 201 if ok_sig else 400

        push._post = fake_post
        async with SessionLocal() as db:
            n = await push.send_customer(db, tid, me_id, f"e2e:{uuid.uuid4().hex}", "💬 <b>Ольга</b>:\n\nЗаказ собран", "/chat")
            same = f"e2e:same:{uuid.uuid4().hex}"
            n2 = await push.send_customer(db, tid, me_id, same, "a", None)
            n3 = await push.send_customer(db, tid, me_id, same, "a", None)
        # в уведомлении телефона — без HTML и эмодзи бота
        check(n == 1 and sent[0]["title"] == "Ольга:" and sent[0]["body"] == "Заказ собран" and sent[0]["url"] == "/chat",
              f"push: заголовок и текст без разметки ({sent[:1]})")
        # повтор задачи: второй раз не отправляется, но сообщает, что устройство уже получило (для решения о письме)
        check(n2 == 1 and n3 == 1 and len(sent) == 2, "повтор с тем же ключом не дублируется")
        me.post("/push/unsubscribe", json={"endpoint": sub["endpoint"]})
        async with SessionLocal() as db:
            check(await push.send_customer(db, tid, me_id, f"e2e:{uuid.uuid4().hex}", "x", None) == 0, "после отписки push не идёт")
    finally:
        if "--keep" not in sys.argv:
            await teardown()
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))

