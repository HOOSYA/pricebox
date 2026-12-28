"""Сквозной тест рассылки прайса: список адресов, отправка, вход по ссылке из письма, отписка.

docker compose exec -T api python -m tests.e2e_mailing /tmp/price.xls
Отдельный тестовый магазин (удаляется в конце). Почтовый сервер — заглушка, настоящие письма не уходят.
"""
import asyncio
import re
import secrets
import sys
import time

import httpx
from sqlalchemy import delete, select

from app.cli import DEFAULT_CATEGORIES, ensure_default_tree, slugify
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import AuthIdentity, Category, Customer, MailContact, Order, StaffUser, Tenant
from tests.staff_session import staff_token

API = "http://localhost:8000/api"
SLUG = "e2e-mailing"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(MailContact).where(MailContact.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def setup():
    await teardown()
    async with SessionLocal() as db:
        t = Tenant(slug=SLUG, name="Цветомания", title="Тест", settings={"access": {"approval": True},
                   "match_auto_threshold": 95, "match_review_threshold": 80})
        db.add(t)
        await db.flush()
        await ensure_default_tree(db, t, [], log=lambda *_: None)  # стартовое дерево модуля «Цветы»
        pw = hash_password(secrets.token_urlsafe(12))
        db.add_all([StaffUser(tenant_id=t.id, email="own@example.com", password_hash=pw, role="owner", name="Владелец"),
                    StaffUser(tenant_id=t.id, email="olga@flowers.ru", password_hash=pw, role="manager", name="Ольга"),
                    StaffUser(tenant_id=t.id, email="ira@example.com", password_hash=pw, role="manager", name="Ирина"),
                    StaffUser(tenant_id=t.id, email="buy@example.com", password_hash=pw, role="purchasing", name="Закупка")])
        old = Customer(tenant_id=t.id, name="Старый клиент", email="old@shop.ru")
        db.add(old)
        await db.commit()
        return t.id, old.id


async def main(path):
    tid, old_id = await setup()
    try:
        H = {"X-Tenant": SLUG}
        own = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "own@example.com")}, timeout=60)
        olga = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "olga@flowers.ru")}, timeout=60)
        ira = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "ira@example.com")}, timeout=60)
        buy = httpx.Client(base_url=API, headers={**H, "Authorization": "Bearer " + await staff_token(SLUG, "buy@example.com")}, timeout=60)
        guest = httpx.Client(base_url=API, headers=H, timeout=60)

        print("0. Прайс")
        r = own.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
        vid = r.json()["id"]
        for _ in range(120):
            if own.get(f"/admin/prices/{vid}").json()["status"] != "parsing":
                break
            time.sleep(0.5)
        own.post(f"/admin/prices/{vid}/publish").raise_for_status()

        print("1. Список адресов")
        check(buy.get("/admin/mailing/contacts").status_code == 403, "у закупки нет доступа к рассылке")
        text = ("Иван Петров <Ivan@Shop.ru>\nflora@mail.ru, roza@yandex.ru; roza@yandex.ru\n"
                "old@shop.ru\nкакой-то мусор без почты\nМагазин Лилия\tlilia@gmail.com")
        r = olga.post("/admin/mailing/contacts/import", json={"text": text}).json()
        check(r["added"] == 5 and r["invalid_count"] == 1, f"добавлено 5, без почты 1 строка ({r})")
        lst = olga.get("/admin/mailing/contacts").json()
        by = {c["email"]: c for c in lst["items"]}
        check(by["ivan@shop.ru"]["name"] == "Иван Петров" and by["lilia@gmail.com"]["name"] == "Магазин Лилия",
              "имя рядом с почтой подхвачено, почта в нижнем регистре")
        check(by["old@shop.ru"]["customer"] and by["old@shop.ru"]["customer"]["id"] == old_id, "адрес связан с существующим клиентом")
        r = ira.post("/admin/mailing/contacts/import", json={"text": "flora@mail.ru\nnew@ira.ru"}).json()
        check(r["added"] == 1 and r["taken"][0]["manager"] == "Ольга", "чужой адрес не перехватывается — видно, чей он")
        check(len(ira.get("/admin/mailing/contacts").json()["items"]) == 1, "менеджер видит только свои адреса")
        check(len(own.get("/admin/mailing/contacts").json()["items"]) == 6, "владелец видит все")
        r = olga.post("/admin/mailing/contacts/import", json={"text": "flora@mail.ru"}).json()
        check(r["added"] == 0 and r["already"] == 1, "повторная вставка не дублирует")
        cid_flora = by["flora@mail.ru"]["id"]
        check(ira.patch(f"/admin/mailing/contacts/{cid_flora}", json={"status": "paused"}).status_code == 404, "чужой адрес не изменить")
        olga.patch(f"/admin/mailing/contacts/{cid_flora}", json={"status": "paused"})

        print("2. Подготовка и тест")
        comp = olga.get("/admin/mailing/compose").json()
        check(comp["recipients"] == 4 and "Актуальный прайс" in comp["subject"], f"получателей 4 (один выключен) · «{comp['subject']}»")
        check(comp["test_to"] == "olga@flowers.ru", "тест — на почту менеджера")
        # два вида письма: «личное» (по умолчанию, ссылка «Не присылать прайс») и оформленное («Отписаться»)
        prev = olga.post("/admin/mailing/preview", json={"text": "Привет!", "style": "personal"}).json()["html"]
        check("Открыть прайс" in prev and "Ольга" in prev and "Не присылать прайс" in prev, "предпросмотр личного письма")
        prev = olga.post("/admin/mailing/preview", json={"text": "Привет!", "style": "designed"}).json()["html"]
        check("Открыть прайс" in prev and "Ольга" in prev and "Отписаться" in prev, "предпросмотр оформленного письма")
        prev = olga.post("/admin/mailing/preview", json={"text": "<script>alert(1)</script>"}).json()["html"]
        check("<script>" not in prev and "&lt;script&gt;" in prev, "текст письма экранируется (без HTML-инъекций)")

        import aiosmtplib

        from app.auth import mailer
        from app.core import integrations
        from app.mailing import service as ms
        sent = []
        flaky = {"roza@yandex.ru": 1}  # первый раз — обрыв связи с сервером, письмо повторяется

        async def fake_send(msg, **kw):
            if flaky.get(msg["To"]):
                flaky[msg["To"]] -= 1
                raise aiosmtplib.SMTPServerDisconnected("Connection lost")
            sent.append(msg)
            if msg["To"] == "lilia@gmail.com":
                # так aiosmtplib сообщает об отказе сервера принять получателя (RCPT TO)
                raise aiosmtplib.SMTPRecipientsRefused([aiosmtplib.SMTPRecipientRefused(550, "5.1.1 User unknown", msg["To"])])
            return {}, "OK"
        mailer.aiosmtplib.send = fake_send
        orig_get = integrations.get

        async def cfg_get():
            import dataclasses
            c = await orig_get()
            return dataclasses.replace(c, smtp_host=c.smtp_host or "smtp.test")
        integrations.get = cfg_get
        ms.PAUSE_S = 0
        ms.RETRY_PAUSES = (0, 0)

        print("3. Рассылка (в тесте — прямо здесь, без воркера)")
        from app.mailing import router as mr
        enq = []

        async def fake_enqueue(*a, **k):
            enq.append(a)
        mr.enqueue = fake_enqueue
        # отправка через API ставит задачу воркеру — подменить её в процессе API тест не может, поэтому создаём
        # рассылку тем же кодом напрямую
        async with SessionLocal() as db:
            from app.models import Mailing, MailingRecipient
            t = await db.get(Tenant, tid)
            olga_id = (await db.execute(select(StaffUser.id).where(StaffUser.tenant_id == tid, StaffUser.name == "Ольга"))).scalar()
            ids = (await db.execute(select(MailContact.id).where(MailContact.tenant_id == tid, MailContact.staff_id == olga_id,
                                                                 MailContact.status == "active"))).scalars().all()
            m = Mailing(tenant_id=tid, staff_id=olga_id, price_version_id=t.current_price_version_id,
                        subject=comp["subject"], text="Добрый день!", total=len(ids))
            db.add(m)
            await db.flush()
            db.add_all([MailingRecipient(mailing_id=m.id, contact_id=i) for i in ids])
            await db.commit()
            mid = m.id
        await ms.run_mailing(mid)
        h = olga.get(f"/admin/mailing/history/{mid}").json()
        check(h["status"] == "done" and h["sent"] == 3 and h["failed"] == 1, f"отправлено 3, ошибка 1 ({h['sent']}/{h['failed']})")
        check(len(sent) == 4 and "flora@mail.ru" not in [m["To"] for m in sent], "выключенному адресу не отправлено")
        check(any(m["To"] == "roza@yandex.ru" for m in sent) and not flaky["roza@yandex.ru"],
              "обрыв связи с почтой — письмо повторено, а не записано в ошибки")
        msg = next(m for m in sent if m["To"] == "ivan@shop.ru")
        check(msg["Reply-To"] == "olga@flowers.ru" and "List-Unsubscribe" in msg and msg["Message-ID"], "Reply-To менеджеру, заголовок отписки")
        body = msg.get_body(("plain",)).get_content()
        link = re.search(r"/m/([\w-]+)", body).group(1)
        unsub = re.search(r"unsubscribe\?t=([\w.]+)", body).group(1)
        check("Здравствуйте, Иван Петров!" in body, "обращение по имени")
        lst = {c["email"]: c for c in olga.get("/admin/mailing/contacts").json()["items"]}
        check(lst["lilia@gmail.com"]["status"] == "bounced", "несуществующий адрес помечен и больше не получит")

        print("4. Вход по ссылке из письма")
        r = guest.post("/mail/enter", json={"token": link})
        check(r.status_code == 200 and r.json()["status"] == "ok", f"вход без пароля ({r.status_code})")
        cust = r.json()["customer"]
        async with SessionLocal() as db:
            c = await db.get(Customer, cust["id"])
            check(c.access == "approved" and c.manager_id == olga_id and c.email == "ivan@shop.ru",
                  "новый аккаунт: цены открыты, закреплён за Ольгой")
            ident = (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == c.id, AuthIdentity.provider == "email"))).scalar_one()
            check(ident.verified_at is not None, "почта подтверждена")
        r2 = guest.post("/mail/enter", json={"token": link})
        check(r2.status_code == 200 and r2.json()["customer"]["id"] == cust["id"], "ссылка многоразовая — тот же аккаунт")
        prods = httpx.get(f"{API}/catalog/products", headers={**H, "Authorization": "Bearer " + r.json()["token"]}, params={"limit": 1}).json()
        check(prods["prices"], "клиент из рассылки сразу видит цены")
        msg_old = next(m for m in sent if m["To"] == "old@shop.ru")
        link_old = re.search(r"/m/([\w-]+)", msg_old.get_body(("plain",)).get_content()).group(1)
        r = guest.post("/mail/enter", json={"token": link_old})
        check(r.json()["customer"]["id"] == old_id, "существующий клиент входит в свой аккаунт")
        check(guest.post("/mail/enter", json={"token": "x" * 30}).status_code == 400, "чужая ссылка не работает")
        # Обход: менеджер вписал СВОЮ почту в карточку клиента, который входит через Telegram, и шлёт себе письмо.
        # По ссылке из письма в чужой аккаунт входить нельзя — только обычный выбор «создать / есть аккаунт».
        async with SessionLocal() as db:
            t = await db.get(Tenant, tid)
            victim = Customer(tenant_id=tid, name="Клиент из Telegram", email="olga-own@flowers.ru")
            db.add(victim)
            await db.flush()
            db.add(AuthIdentity(tenant_id=tid, customer_id=victim.id, provider="telegram", provider_uid="770077", data={}))
            db.add(MailContact(tenant_id=tid, staff_id=olga_id, email="olga-own@flowers.ru", name=""))
            hijack = (await ms.personal_link(db, t, "olga-own@flowers.ru")).rsplit("/", 1)[1]
            await db.commit()
            victim_id = victim.id
        r = guest.post("/mail/enter", json={"token": hijack})
        check(r.status_code == 200 and r.json().get("status") != "ok" and "token" not in r.json(),
              f"почта, вписанная в карточку клиента с Telegram, не открывает его аккаунт ({r.json().get('status')})")
        async with SessionLocal() as db:
            n = (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == victim_id,
                                                             AuthIdentity.provider == "email"))).scalars().all()
            check(not n, "к чужому аккаунту почта не привязана")
        lst = {c["email"]: c for c in olga.get("/admin/mailing/contacts").json()["items"]}
        check(lst["ivan@shop.ru"]["last_visit_at"] and lst["ivan@shop.ru"]["customer"], "в карточке видно, что клиент перешёл")

        print("5. Отписка")
        check(guest.get("/mail/unsubscribe", params={"t": unsub.split(".")[0] + ".bad"}).status_code == 404, "подделанная ссылка")
        r = guest.post("/mail/unsubscribe", params={"t": unsub})  # в один клик из почтовика
        check(r.status_code == 200 and r.json()["unsubscribed"], "отписка в один клик")
        cid = int(unsub.split(".")[0])
        check(olga.patch(f"/admin/mailing/contacts/{cid}", json={"status": "active"}).status_code == 409,
              "менеджер не может включить отписавшегося")
        r = guest.post("/mail/unsubscribe", json={"t": unsub, "back": True})
        check(not r.json()["unsubscribed"], "клиент может подписаться обратно")

        print("6. История")
        hist = olga.get("/admin/mailing/history").json()["items"]
        check(len(hist) == 1 and hist[0]["sent"] == 3, "история рассылок")
        check(ira.get(f"/admin/mailing/history/{mid}").status_code == 404, "чужую рассылку не открыть")
    finally:
        await teardown()
    print("OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
