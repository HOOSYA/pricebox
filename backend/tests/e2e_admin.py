"""Сквозной тест: регистрация, единый вход, редактор каталога, бот. Тестовый арендатор удаляется в конце.

docker compose exec -T -e PYTHONPATH=/srv api python tests/e2e_admin.py /tmp/price.xls
"""
import asyncio
import io
import os
import secrets
import sys
import time
import uuid

import httpx
from PIL import Image
from sqlalchemy import delete, func, select

from app.cli import DEFAULT_CATEGORIES, ensure_default_tree, slugify
from tests.staff_session import staff_token
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import AuthIdentity, Category, Customer, CustomerNote, NotificationLog, Order, StaffUser, Tenant

API = "http://localhost:8000/api"
SLUG = "e2e-admin"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def setup():
    pw = secrets.token_urlsafe(16)
    async with SessionLocal() as db:
        await db.execute(delete(Tenant).where(Tenant.slug == SLUG))
        t = Tenant(slug=SLUG, name="E2E", title="Тест-прайс", manager_name="Татьяна",
                   settings={"match_auto_threshold": 95, "match_review_threshold": 80, "telegram_recipients": []})
        db.add(t)
        await db.flush()
        await ensure_default_tree(db, t, [], log=lambda *_: None)  # стартовое дерево модуля «Цветы»
        db.add(StaffUser(tenant_id=t.id, email="owner@example.com", password_hash=hash_password(pw), role="owner",
                         name="Владелец", telegram_id=7001))
        await db.commit()
        return pw, t.id


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(StaffUser).where(StaffUser.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


def jpeg(w=900, h=600) -> bytes:
    im = Image.new("RGB", (w, h), (180, 30, 60))
    for x in range(0, w, 40):
        for y in range(h):
            im.putpixel((x, y), (255, 255, 255))
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


async def main(path):
    pw, tid = await setup()
    try:
        H = {"X-Tenant": SLUG}
        adm = httpx.Client(base_url=API, headers=H, timeout=60)
        adm.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "owner@example.com")
        r = adm.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
        vid = r.json()["id"]
        for _ in range(120):
            if adm.get(f"/admin/prices/{vid}").json()["status"] != "parsing":
                break
            time.sleep(0.5)
        adm.post(f"/admin/prices/{vid}/publish").raise_for_status()

        print("1. Регистрация по email — аккаунт работает сразу")
        g = httpx.Client(base_url=API, headers=H, timeout=60)
        em = f"buyer{uuid.uuid4().hex[:6]}@example.com"
        r = g.post("/auth/email/register", json={"email": em, "password": "secret123", "name": "Покупатель"})
        check(r.status_code == 200 and r.json().get("token"), "регистрация сразу выдаёт вход")
        ctok = r.json()["token"]
        check(g.post("/auth/email/register", json={"email": em, "password": "hacker999"}).status_code == 409,
              "повторная регистрация того же email не перехватывает аккаунт")
        check(g.post("/auth/email/login", json={"email": em, "password": "secret123"}).status_code == 200, "вход по паролю работает")
        check(g.post("/auth/email/login", json={"email": em, "password": "hacker999"}).status_code == 401, "чужой пароль не подходит")

        print("2. Единый вход: аккаунт сайта ↔ сотрудник")
        cust = httpx.Client(base_url=API, headers=H | {"Authorization": f"Bearer {ctok}"}, timeout=60)
        check(cust.get("/me").json().get("staff_role") is None, "до привязки кнопки управления нет")
        check(cust.post("/admin/auth/switch").status_code == 403, "без привязки в админку не пустит")
        check(adm.post("/admin/auth/link", json={"customer_token": "garbage"}).status_code == 422, "привязка без настоящей сессии клиента невозможна")
        r = adm.post("/admin/auth/link", json={"customer_token": ctok})
        check(r.status_code == 200 and r.json()["linked"], "владелец привязал свой аккаунт сайта")
        check(cust.get("/me").json().get("staff_role") == "owner", "в профиле появилась роль → кнопка «Управление магазином»")
        r = cust.post("/admin/auth/switch")
        check(r.status_code == 200 and r.json()["user"]["role"] == "owner", "переход в управление без пароля")
        st = httpx.Client(base_url=API, headers=H | {"Authorization": "Bearer " + r.json()["token"]}, timeout=60)
        check(st.get("/admin/dashboard").status_code == 200, "выданный токен открывает админку")
        check(cust.get("/admin/dashboard").status_code == 401, "токен покупателя сам по себе админку не открывает")
        em2 = f"other{uuid.uuid4().hex[:6]}@example.com"
        t2 = g.post("/auth/email/register", json={"email": em2, "password": "secret123"}).json()["token"]
        other = httpx.Client(base_url=API, headers=H | {"Authorization": f"Bearer {t2}"}, timeout=60)
        check(other.post("/admin/auth/switch").status_code == 403, "другой покупатель в управление не попадёт")
        main_c = httpx.Client(base_url=API, headers={"Authorization": f"Bearer {ctok}"}, timeout=60)
        check(main_c.post("/admin/auth/switch").status_code in (401, 403), "в другой организации привязка не действует")

        print("3. Редактор каталога")
        lst = adm.get("/admin/catalog/products", params={"limit": 5}).json()
        check(lst["total"] == 366 and lst["nophoto"] == 366, f"в прайсе 366 карточек, без своего фото {lst['nophoto']}")
        pid = lst["items"][0]["id"]
        cats = adm.get("/admin/catalog/categories").json()
        cid = next(c["id"] for c in cats if c["name"] == "Роза эквадорская")
        r = adm.patch(f"/admin/catalog/products/{pid}", json={
            "title": "Агапантус «Синяя звезда»", "aliases": ["Agapanthus blue"], "category_ids": [cid],
            "attributes": {"Бутон, см": "6"}, "description": "Стойкий"})
        d = r.json()
        check(r.status_code == 200 and d["title"] == "Агапантус «Синяя звезда»", "название изменено")
        check({"title", "categories"} <= set(d["locked_fields"]), f"правки защищены от импорта: {d['locked_fields']}")
        check(d["attributes"] == {"Бутон, см": "6"} and d["category_ids"] == [cid], "характеристики и категория")
        pub = g.get("/catalog/products", params={"q": "синяя звезда"}).json()
        check(pub["total"] == 1, "клиент находит карточку по новому названию")
        img = jpeg()
        r = adm.post(f"/admin/catalog/products/{pid}/images", files=[("files", ("a.jpg", img, "image/jpeg"))], data={"focus_x": "0.2", "focus_y": "0.5"})
        d = r.json()
        own = [i for i in d.get("images", []) if not i["placeholder"]]
        check(r.status_code == 200 and len(own) == 1 and own[0]["is_main"] and not any(i["placeholder"] for i in d["images"]),
              "своё фото стало главным, фото вида убрано")
        check(own and own[0]["width"] * 5 == own[0]["height"] * 4, f"кадр 4:5 ({own[0]['width']}×{own[0]['height']})")
        f = "/data/media/" + own[0]["card"].split("/media/uploads/")[1]
        check(os.path.exists(f) and open(f, "rb").read(12)[8:12] == b"WEBP", "файл сохранён в WebP")
        r = adm.post(f"/admin/catalog/products/{pid}/images", files=[("files", ("x.jpg", b"not an image", "image/jpeg"))])
        check(r.status_code == 415, "не-изображение отклонено")
        r = adm.post(f"/admin/catalog/products/{pid}/images", files=[("files", ("s.jpg", jpeg(200, 150), "image/jpeg"))])
        check(r.status_code == 422, "слишком маленькое фото отклонено")
        pub = g.get(f"/catalog/products/{pid}").json()
        check(pub["image"]["card"].startswith("/media/uploads/"), "клиент видит новое фото")
        r = adm.delete(f"/admin/catalog/products/{pid}/images/{own[0]['id']}")
        check(r.status_code == 200 and not os.path.exists(f), "фото удалено вместе с файлом")
        adm.patch(f"/admin/catalog/products/{pid}", json={"hidden": True})
        check(g.get(f"/catalog/products/{pid}").status_code == 404, "скрытая карточка не видна клиенту")
        q = g.post("/cart/quote", json={"items": [{"product_id": pid, "qty": 1}]}).json()
        check(q["missing"] == [pid], "скрытую позицию нельзя заказать")
        adm.patch(f"/admin/catalog/products/{pid}", json={"hidden": False})
        check(g.get(f"/catalog/products/{pid}").status_code == 200, "карточка снова видна")
        r = adm.patch(f"/admin/catalog/products/{pid}", json={"unlock": ["title"]})
        check("title" not in r.json()["locked_fields"], "поле можно вернуть под управление прайса")

        print("3a. Фото: родственные карточки, пакетная загрузка, соседние карточки в поиске")
        roses = adm.get("/admin/catalog/products", params={"q": "роза", "limit": 100}).json()["items"]
        fam_of = None
        for it in roses:
            d = adm.get(f"/admin/catalog/products/{it['id']}").json()
            if len(d["family"]) >= 1:
                fam_of = d
                break
        check(fam_of is not None, "у розы есть карточки того же сорта другой длины")
        a, fam = fam_of["id"], [x["id"] for x in fam_of["family"]]
        check(all(x["title"] != fam_of["title"] for x in fam_of["family"]), f"родственные: {[x['title'] for x in fam_of['family']]}")
        r = adm.post(f"/admin/catalog/products/{a}/images", files=[("files", ("f.jpg", jpeg(), "image/jpeg"))],
                     data={"also": ",".join(map(str, fam))})
        check(r.status_code == 200 and all(x["same_photo"] for x in r.json()["family"]), "одно фото сразу на все длины сорта")
        key = r.json()["images"][0]["card"]
        sib = adm.get(f"/admin/catalog/products/{fam[0]}").json()
        check(sib["images"][0]["card"] == key and not sib["images"][0]["placeholder"] and sib["images"][0]["is_main"],
              "у родственной карточки то же фото главным, фото вида убрано")
        f = "/data/media/" + key.split("/media/uploads/")[1]
        adm.delete(f"/admin/catalog/products/{a}/images/{r.json()['images'][0]['id']}")
        check(os.path.exists(f), "удаление у одной карточки не стирает файл, пока он нужен другой")
        # новая карточка того же сорта (как после смены названия в прайсе) берёт своё фото, а не фото вида
        from app.catalog import photos as ph
        from app.models import Product as P_
        async with SessionLocal() as db:
            src = await db.get(P_, fam[0])
            twin = P_(tenant_id=src.tenant_id, title=src.title + " 999", aliases=[], price_unit=src.price_unit,
                      attributes=dict(src.attributes or {}), locked_fields=[], is_active=True, search_text="")
            db.add(twin)
            await db.flush()
            await db.refresh(twin, ["images"])
            check(await ph.borrow(db, src.tenant_id, twin) and twin.images and not twin.images[0].is_placeholder,
                  "новая карточка сорта получила своё фото родственной")
            await db.rollback()
        two = [x["id"] for x in roses if x["id"] not in [a, *fam]][:2]
        r = adm.post("/admin/catalog/images/bulk", files=[("files", ("b.jpg", jpeg(), "image/jpeg"))],
                     data={"product_ids": ",".join(map(str, two))})
        check(r.status_code == 200 and r.json()["products"] == 2, "пакетная загрузка: одно фото для выбранных")
        check(all(adm.get(f"/admin/catalog/products/{x}").json()["photos"] == 1 for x in two), "у обеих карточек своё фото")
        before = adm.get(f"/admin/catalog/products/{two[0]}").json()["images"][0]["card"]
        r = adm.post(f"/admin/catalog/products/{two[0]}/images", files=[("files", ("c.jpg", jpeg(700, 900), "image/jpeg"))], data={"main": "true"})
        d = r.json()
        check(r.status_code == 200 and d["images"][0]["card"] != before and d["images"][0]["is_main"] and d["photos"] == 2,
              "замена из списка: новое фото главное, старое осталось в галерее")
        # из списка: родственные без своего фото получают то же фото сами
        lone = next(x for x in roses if x["id"] not in [a, *fam, *two]
                    and adm.get(f"/admin/catalog/products/{x['id']}").json()["family"])
        sibs = adm.get(f"/admin/catalog/products/{lone['id']}").json()["family"]
        r = adm.post(f"/admin/catalog/products/{lone['id']}/images", files=[("files", ("l.jpg", jpeg(), "image/jpeg"))],
                     data={"main": "true", "family": "true"})
        bare = [x["id"] for x in sibs if not x["photos"]]
        check(r.status_code == 200 and sorted(r.json()["also_ids"]) == sorted(bare), f"фото из списка ушло и на {len(bare)} длины того же сорта без фото")
        lst = adm.get("/admin/catalog/products", params={"q": "роза", "limit": 100}).json()["items"]
        mid = lst[5]["id"]
        nav = adm.get(f"/admin/catalog/products/{mid}/nav", params={"q": "роза"}).json()
        check(nav["prev"] == lst[4]["id"] and nav["next"] == lst[6]["id"] and nav["position"] == 6,
              f"следующая и предыдущая — по тому же поиску, место {nav['position']} из {nav['total']}")
        nav = adm.get(f"/admin/catalog/products/{two[0]}/nav", params={"q": "роза", "state": "nophoto"}).json()
        check(nav["next"] is not None and nav["next"] not in two, "в «Без своего фото» следующая — дальше по списку, а не с начала")

        print("4. Категории")
        cats = adm.post("/admin/catalog/categories", json={"name": "Свадебные", "keywords": ["свадеб"]}).json()
        new = next(c for c in cats if c["name"] == "Свадебные")
        cats = adm.post("/admin/catalog/categories", json={"name": "Пионовидные", "parent_id": new["id"]}).json()
        sub = next(c for c in cats if c["name"] == "Пионовидные")
        check(sub["parent_id"] == new["id"], "подкатегория создана")
        cats = adm.post("/admin/catalog/categories", json={"name": "Белые", "parent_id": sub["id"]}).json()
        third = next(c for c in cats if c["name"] == "Белые")
        check(third["parent_id"] == sub["id"], "третий уровень создан")
        check(adm.post("/admin/catalog/categories", json={"name": "X", "parent_id": third["id"]}).status_code == 422, "четвёртый уровень запрещён")
        check(adm.put(f"/admin/catalog/categories/{new['id']}", json={"name": "Свадебные", "parent_id": third["id"]}).status_code == 422,
              "категорию нельзя вложить в собственного потомка")
        cats = adm.get("/admin/catalog/categories").json()
        cats = adm.delete(f"/admin/catalog/categories/{new['id']}").json()
        check(not any(c["name"] == "Свадебные" for c in cats), "категория удалена")

        print("5. Telegram-бот (заглушка Telegram API)")
        from app.notify import bot
        from app.notify import service as ns
        from app.notify import telegram as tg
        from app.core import integrations
        from app.core.config import settings
        sent = []

        async def fake(method, **p):
            sent.append((method, p))
            return {"message_id": len(sent), "username": "test_bot"}
        tg.call = fake
        settings.telegram_bot_token = "test"
        integrations.invalidate()

        async def tenant_for_test(db):
            return await db.get(Tenant, tid)
        bot.default_tenant = tenant_for_test

        await bot.handle({"message": {"chat": {"id": 9001, "type": "private"}, "from": {"id": 9001, "first_name": "Ольга", "username": "olga_f"}, "text": "/start"}})
        msgs = [p for k, p in sent if k == "sendMessage"]
        m = next(p for p in msgs if "inline_keyboard" in (p.get("reply_markup") or {}))
        cbs = {b.get("callback_data") for row in m["reply_markup"]["inline_keyboard"] for b in row}
        check({"c:new", "c:orders", "c:talk", "c:sub", "c:phone"} <= cbs, "после /start — одно сообщение с меню-кнопками")
        check(not any(c in m["text"] for c in ("/new", "/today", "/orders", "Telegram ID")) and "Ольга" in m["text"], "приветствие по имени, без списка команд")
        check("поступление" in m["text"] and "366 позиций" in m["text"], "/start: дата поступления и число позиций")
        check(any(k == "deleteMessage" for k, _ in sent), "старая клавиатура убрана у тех, кто запускал бота раньше")
        check(any(b.get("web_app") for row in m["reply_markup"]["inline_keyboard"] for b in row), "кнопка Mini App «Открыть прайс»")
        async with SessionLocal() as db:
            ident = (await db.execute(select(AuthIdentity).where(AuthIdentity.tenant_id == tid, AuthIdentity.provider_uid == "9001"))).scalar_one()
            check(ident.data.get("subscribed") is True, "написавший боту попал в CRM и подписан на новое поступление")
        sent.clear()
        await bot.handle({"message": {"chat": {"id": 9001, "type": "private"}, "from": {"id": 9001}, "text": "/today"}})
        check("менеджерам" in sent[-1][1]["text"], "команды менеджера закрыты для клиентов")
        sent.clear()
        await bot.handle({"message": {"chat": {"id": 7001, "type": "private"}, "from": {"id": 7001, "first_name": "Т"}, "text": "/today"}})
        check("Сегодня" in sent[-1][1]["text"], "менеджер получает сводку /today")
        sent.clear()
        await bot.handle({"inline_query": {"id": "iq1", "from": {"id": 5}, "query": "роза"}})
        res = sent[-1][1]["results"]
        check(sent[-1][0] == "answerInlineQuery" and len(res) >= 5 and "₽" in res[0]["description"], f"инлайн-поиск «роза»: {len(res)} результатов с ценой")
        sent.clear()
        async with SessionLocal() as db:
            r1 = await bot.broadcast_price(db, vid)
        async with SessionLocal() as db:
            r2 = await bot.broadcast_price(db, vid)
        check(r1["sent"] == 1 and r2["sent"] == 0, f"рассылка о поступлении: 1 подписчик, повтор не дублирует ({r1}, {r2})")
        await bot.handle({"callback_query": {"id": "c1", "from": {"id": 9001}, "data": "c:sub", "message": {"chat": {"id": 9001}, "message_id": 1}}})
        async with SessionLocal() as db:
            ident = (await db.execute(select(AuthIdentity).where(AuthIdentity.tenant_id == tid, AuthIdentity.provider_uid == "9001"))).scalar_one()
            check(ident.data.get("subscribed") is False, "кнопка «Отписаться» работает")
        prods = g.get("/catalog/products", params={"limit": 2}).json()["items"]
        print("5б. Бот для клиентов: поиск, новинки, телефон, заказы, переписка")
        from app.core.deps import get_redis
        u = {"id": 9001, "first_name": "Ольга", "username": "olga_f"}
        pm = lambda text, **k: {"message": {"message_id": 50, "chat": {"id": 9001, "type": "private"}, "from": u, "text": text, **k}}
        sent.clear()
        await bot.handle(pm("роза"))
        check(sent and "🔎" in sent[-1][1]["text"] and "₽" in sent[-1][1]["text"], "текст «роза» → список с ценами")
        await bot.handle(pm("абракадабра"))
        check("ничего нет" in sent[-1][1]["text"], "пустой поиск предлагает спросить менеджера")
        await bot.handle(pm(bot.B_NEW))
        check("Новинки" in sent[-1][1]["text"] or "новинок нет" in sent[-1][1]["text"], "кнопка «Новинки»")
        await bot.handle({"message": {"message_id": 51, "chat": {"id": 9001, "type": "private"}, "from": u,
                                      "contact": {"phone_number": "89161112233", "user_id": 9001}}})
        await bot.handle({"message": {"message_id": 52, "chat": {"id": 9001, "type": "private"}, "from": u,
                                      "contact": {"phone_number": "89990000000", "user_id": 1}}})
        async with SessionLocal() as db:
            ident = (await db.execute(select(AuthIdentity).where(AuthIdentity.tenant_id == tid, AuthIdentity.provider_uid == "9001"))).scalar_one()
            cust9001 = await db.get(Customer, ident.customer_id)
            check(cust9001.phone == "+79161112233", "телефон из кнопки сохранён, чужой контакт не принят")
        # заказ клиента бота → карточка и отмена в боте
        from app.orders import service as osvc
        async with SessionLocal() as db:
            t = await db.get(Tenant, tid)
            c9 = await db.get(Customer, cust9001.id)
            o, _ = await osvc.create_order(db, t, c9, items=[(prods[0]["id"], 1)], contact={"name": "Ольга"}, comment=None,
                                           desired_date=None, idempotency_key=uuid.uuid4().hex, expected_total=None)
            await db.commit()
            oid = o.id
        sent.clear()
        await bot.handle(pm(bot.B_ORDERS))
        check(any(b["callback_data"] == f"c:o:{oid}" for row in sent[-1][1]["reply_markup"]["inline_keyboard"] for b in row), "«Мои заказы» → кнопки заказов")
        cbq = lambda d, who=u: {"callback_query": {"id": "x", "from": who, "data": d, "message": {"chat": {"id": who["id"]}, "message_id": 77}}}
        await bot.handle(cbq(f"c:o:{oid}"))
        card = [p for k, p in sent if k == "sendMessage"][-1]
        check("Заказ №" in card["text"] and any(b.get("callback_data") == f"c:oc?:{oid}" for row in card["reply_markup"]["inline_keyboard"] for b in row),
              "карточка заказа с кнопкой отмены")
        intruder = {"id": 9002, "first_name": "Чужой"}
        sent.clear()
        await bot.handle(cbq(f"c:oc:{oid}", intruder))
        check(any(k == "answerCallbackQuery" and "не найден" in (p.get("text") or "") for k, p in sent), "чужой заказ не отменить")
        await bot.handle(cbq(f"c:oc:{oid}"))
        async with SessionLocal() as db:
            check((await db.get(Order, oid)).status == "cancelled", "клиент отменил новый заказ из бота")
        # переписка
        r = get_redis()
        await r.delete("tg:talk:9001", "tg:talkack:9001")
        sent.clear()
        await bot.handle(pm(bot.B_MGR))
        await bot.handle(pm("Будут ли пионы к пятнице?"))
        fw = [p for k, p in sent if k == "sendMessage" and str(p["chat_id"]) == "7001"]
        check(fw and "пионы" in fw[-1]["text"] and "Ольга" in fw[-1]["text"], "вопрос клиента пришёл менеджеру с именем")
        mid = fw[-1] and [i for i, (k, p) in enumerate(sent, 1) if k == "sendMessage" and str(p["chat_id"]) == "7001"][-1]
        sent.clear()
        mgr_u = {"id": 7001, "first_name": "Т"}
        await bot.handle({"message": {"message_id": 90, "chat": {"id": 7001, "type": "private"}, "from": mgr_u, "text": "Да, будут!",
                                      "reply_to_message": {"message_id": mid}}})
        to_client = [p for k, p in sent if k == "sendMessage" and str(p["chat_id"]) == "9001"]
        check(to_client and "Да, будут!" in to_client[-1]["text"], "ответ менеджера реплаем дошёл клиенту")
        sent.clear()
        await bot.handle({"message": {"message_id": 91, "chat": {"id": 9002, "type": "private"}, "from": intruder, "text": "подмена",
                                      "reply_to_message": {"message_id": mid}}})
        check(not any(str(p.get("chat_id")) == "9001" for _, p in sent), "посторонний не может писать клиенту через бота")
        async with SessionLocal() as db:
            from app.models import OrderMessage
            notes = (await db.execute(select(OrderMessage.text).where(OrderMessage.customer_id == cust9001.id))).scalars().all()
            check(any("пионы" in n for n in notes) and any("Да, будут" in n for n in notes), "переписка сохранена в общем чате клиента")
        await r.delete("tg:talk:9001", "tg:talkack:9001", "tg:talk:9002")
        settings.telegram_bot_token = ""
        integrations.invalidate()

        print("6. Нумерация и удаление")
        items = [{"product_id": prods[0]["id"], "qty": 1}]
        exp = g.post("/cart/quote", json={"items": items}).json()["total"]
        body = {"items": items, "name": "Иван", "phone": "+79160000000", "expected_total": exp}
        o1 = other.post("/orders", json=body | {"idempotency_key": uuid.uuid4().hex}).json()
        o2 = other.post("/orders", json=body | {"idempotency_key": uuid.uuid4().hex}).json()
        check(o2["number"] == o1["number"] + 1, f"сквозная нумерация ({o1['number']}, {o2['number']})")
        async with SessionLocal() as db:
            mgr = StaffUser(tenant_id=tid, email="mgr@example.com", password_hash=hash_password(pw), role="manager", name="М")
            db.add(mgr)
            await db.commit()
        mg = httpx.Client(base_url=API, headers=H, timeout=60)
        mg.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "mgr@example.com")
        check(mg.delete(f"/admin/orders/{o2['id']}").status_code == 403, "менеджер не может удалять заказы")
        check(adm.delete(f"/admin/orders/{o2['id']}").status_code == 200, "владелец удалил заказ №2")
        check(adm.get(f"/admin/orders/{o2['id']}").status_code == 404, "заказа больше нет")
        o3 = other.post("/orders", json=body | {"idempotency_key": uuid.uuid4().hex}).json()
        check(o3["number"] == o2["number"] + 1, f"номер удалённого заказа не переиспользуется (№{o3['number']})")
        oc = adm.get(f"/admin/orders/{o1['id']}").json()["customer"]["id"]
        r = adm.delete(f"/admin/customers/{oc}")
        check(r.status_code == 409 and r.json()["detail"]["orders"] == 2, "клиента с заказами без подтверждения не удалить")
        check(mg.delete(f"/admin/customers/{oc}?with_orders=true").status_code == 403, "менеджер не может удалять клиентов")
        r = adm.delete(f"/admin/customers/{oc}?with_orders=true")
        check(r.status_code == 200 and r.json()["orders_deleted"] == 2, "клиент удалён вместе с заказами")
        check(other.get("/me").status_code == 401, "сессия удалённого клиента больше не действует")
        left = {o["id"] for o in adm.get("/admin/orders").json()["items"]}
        check(not left & {o1["id"], o3["id"]}, "заказов клиента не осталось")

        print("6б. «Сделать сотрудником» из CRM и автопривязка по Telegram")
        em3 = f"staff{uuid.uuid4().hex[:6]}@example.com"
        t3 = g.post("/auth/email/register", json={"email": em3, "password": "secret123", "name": "Мария"}).json()["token"]
        maria = httpx.Client(base_url=API, headers=H | {"Authorization": f"Bearer {t3}"}, timeout=60)
        mid_c = maria.get("/me").json()["id"]
        check(maria.post("/admin/auth/switch").status_code == 403, "до выдачи доступа управления нет")
        check(mg.post(f"/admin/customers/{mid_c}/staff", json={"role": "manager"}).status_code == 403, "менеджер не раздаёт доступы")
        r = adm.post(f"/admin/customers/{mid_c}/staff", json={"role": "manager"})
        check(r.status_code == 200 and r.json()["staff"]["role"] == "manager", "владелец сделал клиента менеджером")
        check(maria.get("/me").json()["staff_role"] == "manager", "у клиента появилась кнопка «Управление»")
        r = maria.post("/admin/auth/switch")
        check(r.status_code == 200 and r.json()["user"]["role"] == "manager", "вход в управление своим аккаунтом сайта, без пароля")
        mstaff = httpx.Client(base_url=API, headers=H | {"Authorization": "Bearer " + r.json()["token"]}, timeout=60)
        check(mstaff.post(f"/admin/customers/{mid_c}/staff", json={"role": "owner"}).status_code == 403, "менеджер не может повысить себя")
        r = adm.post(f"/admin/customers/{mid_c}/staff", json={"role": "admin"})
        check(r.json()["staff"]["role"] == "admin", "роль изменена на администратора")
        check(adm.post(f"/admin/customers/{mid_c}/staff", json={"role": "owner"}).json()["staff"]["role"] == "owner", "владелец может назначить владельца")
        adm.post(f"/admin/customers/{mid_c}/staff", json={"role": "manager"})
        check(adm.delete(f"/admin/customers/{mid_c}/staff").status_code == 200, "доступ забран")
        check(mstaff.get("/admin/dashboard").status_code == 401, "открытая админка сразу закрылась")
        check(maria.post("/admin/auth/switch").status_code == 403 and maria.get("/me").json()["staff_role"] is None, "кнопки «Управление» больше нет")
        own_cust = adm.get("/admin/auth/link").json()["customer"]["id"]
        check(adm.delete(f"/admin/customers/{own_cust}/staff").status_code == 422, "у самого себя доступ не забрать")
        # автопривязка: у сотрудника записан Telegram ID, человек входит на сайт через Telegram
        async with SessionLocal() as db:
            m2 = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tid, StaffUser.email == "mgr@example.com"))).scalar_one()
            m2.telegram_id = 7002
            await db.commit()
        from app.auth.service import issue_session, login_with_identity
        from app.auth.staff_link import staff_for_customer
        async with SessionLocal() as db:
            t = await db.get(Tenant, tid)
            c72 = await login_with_identity(db, t, "telegram", "7002", {"name": "Менеджер М"}, None)
            await db.commit()
            u = await staff_for_customer(db, c72)
            await db.commit()
            check(u is not None and u.email == "mgr@example.com" and u.customer_id == c72.id, "вход через Telegram с ID сотрудника → аккаунты связались сами")
        async with SessionLocal() as db:
            t = await db.get(Tenant, tid)
            c73 = await login_with_identity(db, t, "telegram", "7003", {"name": "Чужой"}, None)
            await db.commit()
            check(await staff_for_customer(db, c73) is None, "посторонний Telegram доступа не получает")

        print("6в. Один вход: пароль админки отключён, сотрудники — по приглашению")
        r = httpx.post(API + "/admin/auth/login", headers=H, json={"email": "owner@example.com", "password": pw})
        check(r.status_code == 403, "вход в админку по паролю отключён (даже с верным паролем)")
        check(mg.post("/admin/staff/invites", json={"role": "manager"}).status_code == 403, "менеджер не приглашает")
        inv = adm.post("/admin/staff/invites", json={"role": "admin"}).json()
        tok = inv["url"].rsplit("/", 1)[1]
        check(inv["url"].startswith("http") and inv["role_label"] == "Старший менеджер", "владелец создал ссылку-приглашение")
        check(g.get(f"/staff-invite/{tok}").json()["role"] == "admin", "по ссылке видно, куда приглашают")
        em4 = f"inv{uuid.uuid4().hex[:6]}@example.com"
        t4 = g.post("/auth/email/register", json={"email": em4, "password": "secret123", "name": "Новый"}).json()["token"]
        newbie = httpx.Client(base_url=API, headers=H | {"Authorization": f"Bearer {t4}"}, timeout=60)
        check(g.post(f"/staff-invite/{tok}/accept").status_code == 401, "принять приглашение можно только войдя на сайт")
        r = newbie.post(f"/staff-invite/{tok}/accept")
        check(r.status_code == 200 and r.json()["role"] == "admin", "человек принял приглашение своим аккаунтом сайта")
        check(newbie.post("/admin/auth/switch").json()["user"]["role"] == "admin", "и открыл управление без пароля")
        check(maria.post(f"/staff-invite/{tok}/accept").status_code == 404, "ссылка одноразовая")
        check(g.get("/staff-invite/garbage").status_code == 404, "поддельная ссылка не работает")
        lst = adm.get("/admin/staff").json()["items"]
        check(any(u["account"] == "Новый" and u["role"] == "admin" for u in lst), "в списке сотрудников виден аккаунт сайта")

        print("7. Настройки")
        st = adm.get("/admin/integrations")
        check(st.status_code == 403, "подключения (боты, почта) владельцу закрыты — только разработчику")
        check(adm.put("/admin/integrations/telegram", json={"token": "1:x"}).status_code in (404, 405), "ввода токена в админке больше нет")
    finally:
        await teardown()
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
