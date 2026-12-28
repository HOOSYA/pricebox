"""Сквозной тест обратной связи: фото в чате, претензия после получения, оценка заказа, рейтинг менеджеров.

docker compose exec -T api python -m tests.e2e_feedback
Отдельный тестовый арендатор, удаляется в конце. Telegram — заглушка.
"""
import asyncio
import io
import secrets
import sys
from datetime import timedelta

import httpx
from PIL import Image
from sqlalchemy import delete, func, select

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash, utcnow
from app.models import AuthIdentity, Customer, Order, OrderMessage, OrderStatusHistory, Session, StaffUser, Tenant
from tests.staff_session import staff_token

API = "http://localhost:8000/api"
SLUG = "e2e-feedback"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


def png(w=900, h=600, color=(200, 40, 80)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "PNG")
    return b.getvalue()


async def setup():
    async with SessionLocal() as db:
        await teardown()
        t = Tenant(slug=SLUG, name="E2E", title="Тест", manager_name="Т",
                   settings={"telegram_recipients": [{"chat_id": "111", "name": "Общий"}]})
        db.add(t)
        await db.flush()
        pw = hash_password(secrets.token_urlsafe(12))
        own = StaffUser(tenant_id=t.id, email="own@example.com", password_hash=pw, role="owner", name="Владелец", telegram_id=222)
        m1 = StaffUser(tenant_id=t.id, email="m1@example.com", password_hash=pw, role="manager", name="Анна", telegram_id=333)
        m2 = StaffUser(tenant_id=t.id, email="m2@example.com", password_hash=pw, role="manager", name="Борис", telegram_id=444)
        db.add_all([own, m1, m2])
        await db.flush()
        me = Customer(tenant_id=t.id, name="Иван", manager_id=m1.id)
        other = Customer(tenant_id=t.id, name="Чужой")
        db.add_all([me, other])
        await db.flush()
        db.add(AuthIdentity(tenant_id=t.id, customer_id=me.id, provider="telegram", provider_uid="555",
                            data={"allows_write_to_pm": True}, verified_at=func.now()))
        orders = {}
        for n, (status, mgr, days) in enumerate((("done", m1, 1), ("new", m1, 0), ("done", m2, 1), ("done", m1, 20)), 1):
            o = Order(tenant_id=t.id, number=n, customer_id=me.id, status=status, contact={"name": "Иван"},
                      total=1000, manager_id=mgr.id)
            db.add(o)
            await db.flush()
            db.add(OrderStatusHistory(order_id=o.id, from_status=None, to_status="new", source="customer"))
            if status == "done":
                db.add(OrderStatusHistory(order_id=o.id, from_status="assembled", to_status="done", source="admin"))
            orders[n] = o.id
        toks = {}
        for who, cid in (("me", me.id), ("other", other.id)):
            tok = new_token()
            db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=cid,
                           expires_at=expires_in(days=1)))
            toks[who] = tok
        await db.commit()
        # Заказ №4 завершён 20 дней назад — окно претензии закрыто
        async with SessionLocal() as db2:
            await db2.execute(OrderStatusHistory.__table__.update().where(
                OrderStatusHistory.order_id == orders[4], OrderStatusHistory.to_status == "done")
                .values(created_at=utcnow() - timedelta(days=20)))
            await db2.commit()
        return t.id, toks, orders, {"m1": m1.id, "m2": m2.id}


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def main():
    from app.core.deps import get_redis
    r = get_redis()
    for pat in ("rl:claim:*", "rl:photo:*", "rl:rating:*", "rl:chat:*"):
        async for k in r.scan_iter(pat):
            await r.delete(k)
    tid, toks, orders, mids = await setup()
    try:
        H = {"X-Tenant": SLUG}
        me = httpx.Client(base_url=API, headers={**H, "Authorization": f"Bearer {toks['me']}"}, timeout=30)
        other = httpx.Client(base_url=API, headers={**H, "Authorization": f"Bearer {toks['other']}"}, timeout=30)
        own = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "own@example.com")}, timeout=30)
        m1 = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "m1@example.com")}, timeout=30)
        o1, o2, o3, o4 = orders[1], orders[2], orders[3], orders[4]

        print("1. Флаги в карточке заказа")
        d = me.get(f"/orders/{o1}").json()
        check(d["can_claim"] and d["can_rate"] and "quality" in d["claim_reasons"], "завершённый заказ: можно претензию и оценку")
        d = me.get(f"/orders/{o2}").json()
        check(not d["can_claim"] and not d["can_rate"], "новый заказ: ни претензии, ни оценки")
        check(not me.get(f"/orders/{o4}").json()["can_claim"], "через 20 дней претензию оставить нельзя")

        print("2. Фото")
        r = me.post(f"/orders/{o1}/photos", files={"file": ("a.png", png(), "image/png")})
        check(r.status_code == 200 and r.json()["url"].endswith("-full.webp") and r.json()["thumb"].endswith("-thumb.webp"),
              f"фото загружено и сжато в webp ({r.status_code})")
        ph = r.json()
        path = "/data/media/" + ph["url"].split("/uploads/", 1)[1]
        import os
        check(os.path.exists(path) and f"/t{tid}/o{o1}/" in ph["url"], "файл лежит в папке заказа")
        check(other.post(f"/orders/{o1}/photos", files={"file": ("a.png", png(), "image/png")}).status_code == 404,
              "в чужой заказ фото не загрузить")
        check(me.post(f"/orders/{o1}/photos", files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 415,
              "не картинка → 415")

        print("3. Чат с фото после завершения")
        r = me.post(f"/orders/{o1}/messages", json={"text": "", "attachments": [ph]})
        check(r.status_code == 201 and r.json()["attachments"][0]["url"] == ph["url"], "сообщение только с фото принято")
        fake = dict(ph, url=ph["url"].replace(f"/o{o1}/", f"/o{o2}/"))
        check(me.post(f"/orders/{o1}/messages", json={"text": "x", "attachments": [fake]}).status_code == 422,
              "фото из другого заказа не прикрепить")
        evil = dict(ph, url="https://evil.example/" + ph["url"])
        check(me.post(f"/orders/{o1}/messages", json={"text": "x", "attachments": [evil]}).status_code == 422,
              "внешняя ссылка вместо фото → 422")
        check(me.post(f"/orders/{o1}/messages", json={"text": ""}).status_code == 422, "пустое сообщение → 422")
        sp = m1.post(f"/admin/orders/{o1}/photos", files={"file": ("b.png", png(400, 400), "image/png")}).json()
        r = m1.post(f"/admin/orders/{o1}/messages", json={"text": "Вот фото со склада", "attachments": [sp]})
        check(r.status_code == 201 and len(r.json()["attachments"]) == 1, "менеджер отвечает с фото")

        print("4. Претензия")
        r = me.post(f"/orders/{o2}/claim", json={"reason": "quality", "text": "вялые"})
        check(r.status_code == 409, "по новому заказу претензию не оставить")
        check(me.post(f"/orders/{o4}/claim", json={"reason": "quality", "text": "вялые"}).status_code == 409,
              "после 14 дней — 409")
        check(me.post(f"/orders/{o1}/claim", json={"reason": "quality"}).status_code == 422, "без текста и фото → 422")
        check(me.post(f"/orders/{o1}/claim", json={"reason": "bogus", "text": "x"}).status_code == 422, "неизвестная причина → 422")
        r = me.post(f"/orders/{o1}/claim", json={"reason": "damaged", "text": "Сломаны стебли у 10 роз", "attachments": [ph]})
        check(r.status_code == 201 and r.json()["kind"] == "claim" and "Повреждено" in r.json()["text"], "претензия создана")
        r2 = me.post(f"/orders/{o1}/claim", json={"reason": "damaged", "text": "Сломаны стебли у 10 роз", "attachments": [ph]})
        check(r2.status_code == 201 and r2.json()["id"] == r.json()["id"], "повтор той же претензии не создаёт дубль")
        d = me.get(f"/orders/{o1}").json()
        check(d["claim_status"] == "open", "у заказа отметка «претензия открыта»")
        lst = own.get("/admin/orders", params={"claim": True}).json()
        check(lst["total"] == 1 and lst["items"][0]["id"] == o1 and lst["claims"] == 1, "фильтр «Претензии» в админке")
        check(other.post(f"/orders/{o1}/claim", json={"reason": "quality", "text": "x"}).status_code == 404, "чужой не может")

        print("5. Уведомления (заглушка Telegram)")
        from app.core import integrations
        from app.notify import service as ns
        from app.notify import telegram as tg
        sent = []

        async def fake_call(method, **params):
            sent.append((method, params))
            return {"message_id": len(sent)}
        tg.call = fake_call
        settings.telegram_bot_token = "test"
        integrations.invalidate()
        async with SessionLocal() as db:
            mid = (await db.execute(select(OrderMessage.id).where(OrderMessage.order_id == o1, OrderMessage.kind == "claim"))).scalar()
        async with SessionLocal() as db:
            await ns.notify_order(db, o1, f"claim:{mid}")
        texts = {p["chat_id"]: p["text"] for m, p in sent if m == "sendMessage"}
        check(any("Претензия по заказу" in t and "Фото: 1" in t for c, t in texts.items() if str(c) in ("333", "222", "111")),
              f"менеджерам ушла претензия с фото ({sorted(texts)})")
        check("333" in {str(c) for c in texts}, "закреплённый менеджер получил претензию")
        check(any(str(c) == "555" and "передана менеджеру" in t for c, t in texts.items()), "клиенту — подтверждение")

        print("6. Решение претензии")
        r = m1.post(f"/admin/orders/{o1}/claim/resolve", json={"comment": "Вернули 10 шт. на баланс"})
        check(r.status_code == 200 and r.json()["claim_status"] == "resolved", "менеджер закрыл претензию")
        check(m1.post(f"/admin/orders/{o1}/claim/resolve", json={}).status_code == 409, "повторно закрыть нельзя")
        msgs = me.get(f"/orders/{o1}/messages").json()["items"]
        check(any("Претензия решена" in x["text"] for x in msgs), "в чате клиента — «Претензия решена»")

        print("7. Оценка")
        check(me.post(f"/orders/{o2}/rating", json={"rating": 5}).status_code == 409, "новый заказ не оценить")
        check(me.post(f"/orders/{o1}/rating", json={"rating": 6}).status_code == 422, "оценка 6 → 422")
        r = me.post(f"/orders/{o1}/rating", json={"rating": 2, "comment": "Долго ждал"})
        check(r.status_code == 200 and r.json()["rating"] == 2, "оценка 2 поставлена")
        r = me.post(f"/orders/{o1}/rating", json={"rating": 4, "comment": "Разобрались, спасибо"})
        check(r.json()["rating"] == 4 and r.json()["rating_comment"] == "Разобрались, спасибо", "оценку можно изменить")
        sent.clear()
        async with SessionLocal() as db:
            await ns.notify_order(db, o1, "rating:4:1")
        check(any("Оценка заказа" in p["text"] and "★★★★☆" in p["text"] for m, p in sent if m == "sendMessage"),
              "менеджеру пришла оценка")

        print("8. Оценка из Telegram")
        from app.notify import bot as nr

        async def no_enqueue(*a, **k):
            return None
        import app.orders.router as orr
        orr.enqueue = no_enqueue
        settings.default_tenant = SLUG
        sent.clear()
        await nr.on_callback({"id": "q1", "from": {"id": 555}, "data": f"c:rate:{o3}:5",
                              "message": {"chat": {"id": 555}, "message_id": 7}})
        async with SessionLocal() as db:
            check((await db.get(Order, o3)).rating == 5, "кнопка «★★★★★» в боте ставит оценку")
        check(any(m == "editMessageText" and "★★★★★" in p["text"] for m, p in sent), "сообщение в боте обновилось")
        sent.clear()
        await nr.on_callback({"id": "q2", "from": {"id": 999}, "data": f"c:rate:{o1}:1",
                              "message": {"chat": {"id": 999}, "message_id": 8}})
        async with SessionLocal() as db:
            check((await db.get(Order, o1)).rating == 4, "посторонний не может оценить чужой заказ")

        print("9. Рейтинг менеджеров")
        r = own.get("/admin/ratings").json()
        by = {x["staff_id"]: x for x in r["items"]}
        check(r["see_all"] and by[mids["m1"]]["avg"] == 4 and by[mids["m2"]]["avg"] == 5, f"владелец видит всех ({r['items']})")
        check(by[mids["m1"]]["dist"] == [0, 0, 0, 1, 0] and by[mids["m1"]]["recent"][0]["comment"] == "Разобрались, спасибо",
              "распределение и последние отзывы")
        r = m1.get("/admin/ratings").json()
        if not r["see_all"]:
            check([x["staff_id"] for x in r["items"]] == [mids["m1"]], "менеджер видит только свой рейтинг")

        print("10. Done-сообщение клиенту с кнопками оценки")
        async with SessionLocal() as db:
            o = Order(tenant_id=tid, number=9, customer_id=(await db.get(Order, o1)).customer_id, status="done",
                      contact={"name": "Иван"}, total=1, manager_id=mids["m1"])
            db.add(o)
            await db.flush()
            db.add(OrderStatusHistory(order_id=o.id, from_status="assembled", to_status="done", source="admin"))
            await db.commit()
            o9 = o.id
        sent.clear()
        async with SessionLocal() as db:
            await ns.notify_order(db, o9, "status")
        cm = [p for m, p in sent if m == "sendMessage" and str(p["chat_id"]) == "555"]
        kb = (cm[0].get("reply_markup") or {}).get("inline_keyboard") if cm else None
        check(cm and "Оцените" in cm[0]["text"] and kb and kb[1][1]["callback_data"] == f"c:rate:{o9}:5",
              "клиенту «завершён» со звёздами")
    finally:
        await teardown()
    print("OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
