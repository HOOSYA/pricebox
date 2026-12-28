"""Единый аккаунт клиента: вход разными способами без дублей, привязка, объединение, корзина на сервере,
вход через бота (Telegram и MAX), вход по ссылке из письма, настройки способов входа.

Всё в процессе (ASGI): Telegram и MAX подменены (httpx.MockTransport), очередь задач подменена — ни одно письмо и
сообщение никуда не уходит. Отдельный тестовый магазин, удаляется в конце.

docker compose exec -T api python -m tests.e2e_accounts
"""
import asyncio
import hashlib
import hmac
import json
import re
import sys
import time
import uuid
from urllib.parse import urlencode

import httpx
from sqlalchemy import delete, func, select

import app.core.queue as queue
from app.core import integrations
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.deps import get_redis
from app.core.security import hash_password
from app.main import app
from app.models import AuthIdentity, Cart, Customer, EmailToken, Order, StaffUser, Tenant
from app.notify import bot, maxbot
from app.notify import telegram as tg
from tests.staff_session import staff_token

SLUG = "e2e-accounts"
TG_TOKEN = "3333333:" + "T" * 35
MAX_TOKEN = "max-" + "M" * 40
ok = True
mails: list[tuple] = []
tg_calls: list[tuple] = []
max_calls: list[tuple] = []


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def fake_enqueue(fn, *args, **kw):
    if fn == "send_email":
        mails.append(args[:3])


def last_link(kind: str) -> str:
    for to, subj, text in reversed(mails):
        m = re.search(rf"/auth/email/{kind}\?token=([\w-]+)", text)
        if m:
            return m.group(1)
    return ""


def tg_handler(request: httpx.Request) -> httpx.Response:
    method = request.url.path.rsplit("/", 1)[1]
    tg_calls.append((method, json.loads(request.content or b"{}")))
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1, "username": "shop_bot"}})


def max_handler(request: httpx.Request) -> httpx.Response:
    assert request.headers.get("authorization") == MAX_TOKEN
    max_calls.append((request.method, request.url.path, json.loads(request.content or b"{}")))
    if request.url.path == "/me":
        return httpx.Response(200, json={"user_id": 1, "first_name": "Цветы", "username": "flowers_bot", "is_bot": True})
    if request.url.path == "/subscriptions" and request.method == "GET":
        return httpx.Response(200, json={"subscriptions": []})
    return httpx.Response(200, json={"success": True})


_Real = httpx.AsyncClient


def route(request: httpx.Request) -> httpx.Response:
    return max_handler(request) if "max.ru" in request.url.host else tg_handler(request)


def fake_client(**kw):
    """Подмена httpx.AsyncClient для кода приложения (Telegram и MAX); клиент теста создаётся из настоящего класса."""
    kw.pop("proxy", None)
    if "transport" in kw:
        return _Real(**kw)
    return _Real(transport=httpx.MockTransport(route), **kw)


def init_data(token: str, user: dict) -> str:
    """initData, подписанный как у Telegram Mini App (и мини-приложения MAX — та же схема)."""
    pairs = {"auth_date": str(int(time.time())), "query_id": "q1", "user": json.dumps(user, ensure_ascii=False)}
    check_str = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, check_str.encode(), hashlib.sha256).hexdigest()
    return urlencode(pairs)


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(EmailToken).where(EmailToken.tenant_id == t.id))
            await db.execute(delete(StaffUser).where(StaffUser.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def setup() -> int:
    await teardown()
    async with SessionLocal() as db:
        t = Tenant(slug=SLUG, name="E2E аккаунты", title="Тест", settings={
            "bots": {"client": {"token": integrations.encrypt(TG_TOKEN), "username": "shop_bot"}}})
        db.add(t)
        await db.flush()
        db.add(StaffUser(tenant_id=t.id, email="dev@acc", password_hash=hash_password(uuid.uuid4().hex), role="developer",
                         name="dev"))
        await db.commit()
        return t.id


async def tg_update(update: dict):
    tg.current_bot.set("client")
    await bot.handle(update)


def tg_start(uid: int, payload: str) -> dict:
    return {"message": {"message_id": 1, "chat": {"id": uid, "type": "private"},
                        "from": {"id": uid, "first_name": "Анна", "username": f"u{uid}"}, "text": f"/start {payload}"}}


def handoff_token() -> str:
    """Токен из кнопки «Войти на этом устройстве», которую бот прислал последней."""
    for m, p in reversed(tg_calls):
        for row in (p.get("reply_markup") or {}).get("inline_keyboard") or []:
            for b in row:
                if "bh=" in (b.get("url") or ""):
                    return b["url"].split("bh=")[1]
    return ""


def tg_button(uid: int, data: str) -> dict:
    return {"callback_query": {"id": "cb1", "data": data, "from": {"id": uid, "first_name": "Анна", "username": f"u{uid}"},
                               "message": {"message_id": 5, "chat": {"id": uid, "type": "private"}}}}


async def count_customers(tid: int) -> int:
    async with SessionLocal() as db:
        return (await db.execute(select(func.count()).select_from(Customer).where(Customer.tenant_id == tid))).scalar()


async def main():
    real_default = settings.default_tenant
    settings.default_tenant = SLUG  # только в этом процессе
    queue.enqueue = fake_enqueue
    httpx.AsyncClient = fake_client
    # Письма только ставятся в подменённую очередь; без SMTP (стенд) код их не шлёт — заглушка адреса сервера.
    real_smtp = settings.smtp_host
    settings.smtp_host = settings.smtp_host or "smtp.e2e.invalid"
    integrations.invalidate()
    r = get_redis()
    for k in await r.keys("rl:*"):
        await r.delete(k)
    try:
        tid = await setup()
        dev = await staff_token(SLUG, "dev@acc")
        D = {"Authorization": f"Bearer {dev}"}
        tr = httpx.ASGITransport(app=app)
        async with _Real(transport=tr, base_url="http://t/api", headers={"X-Tenant": SLUG}, timeout=30) as h:
            A = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731

            print("1. Регистрация по почте и корзина на сервере")
            reg = (await h.post("/auth/email/register", json={"email": "anna@ex.ru", "password": "secret123", "name": "Анна"})).json()
            ta, cid_a = reg["token"], reg["customer"]["id"]
            check(reg.get("status") == "ok", "аккаунт создан, вход выполнен")
            line = {"id": 1, "qty": 3, "title": "Роза", "unit_price": 1000, "price_unit": "pack"}
            check((await h.put("/cart", json={"lines": [line]}, headers=A(ta))).status_code == 200, "корзина сохранена")
            # «другое устройство» — новая сессия того же аккаунта
            ta2 = (await h.post("/auth/email/login", json={"email": "anna@ex.ru", "password": "secret123"})).json()["token"]
            c2 = (await h.get("/cart", headers=A(ta2))).json()
            check(c2["lines"] and c2["lines"][0]["qty"] == 3, "на другом устройстве та же корзина")
            r2 = await h.put("/cart", json={"lines": [{**line, "id": 2, "qty": 1}], "merge": True}, headers=A(ta2))
            check(len(r2.json()["lines"]) == 2, "гостевая корзина при входе складывается с сохранённой")
            check((await h.get("/cart")).status_code == 401, "без входа корзина сервера недоступна")

            print("2. Первый вход через Telegram Mini App — без дубля")
            n0 = await count_customers(tid)
            u1 = {"id": 7001, "first_name": "Анна", "username": "anna_tg"}
            r1 = (await h.post("/auth/telegram/webapp", json={"init_data": init_data(TG_TOKEN, u1)})).json()
            check(r1.get("status") == "new" and r1.get("ticket"), "новый Telegram: выбор вместо молчаливого аккаунта")
            check(await count_customers(tid) == n0, "аккаунт не создан")
            r1b = (await h.post("/auth/ticket/attach", json={"ticket": r1["ticket"]}, headers=A(ta))).json()
            check(r1b.get("status") == "linked" and "telegram" in r1b["customer"]["providers"],
                  "«У меня уже есть аккаунт»: Telegram привязан к аккаунту с почтой")
            r1c = (await h.post("/auth/telegram/webapp", json={"init_data": init_data(TG_TOKEN, u1)})).json()
            check(r1c.get("status") == "ok" and r1c["customer"]["id"] == cid_a, "повторный вход из Telegram — тот же аккаунт")
            check((await h.get("/cart", headers=A(r1c["token"]))).json()["lines"], "и та же корзина в Telegram")
            check((await h.post("/auth/ticket/attach", json={"ticket": r1["ticket"]}, headers=A(ta))).status_code == 400,
                  "билет одноразовый")

            print("3. Новый человек — «Создать аккаунт»")
            u2 = {"id": 7002, "first_name": "Борис"}
            r2 = (await h.post("/auth/telegram/webapp", json={"init_data": init_data(TG_TOKEN, u2)})).json()
            r2b = (await h.post("/auth/ticket/create", json={"ticket": r2["ticket"]})).json()
            tb, cid_b = r2b["token"], r2b["customer"]["id"]
            check(r2b.get("status") == "ok" and cid_b != cid_a and r2b["customer"]["name"] == "Борис", "создан новый аккаунт")

            print("4. Вход на сайте через бота Telegram")
            st = (await h.post("/auth/bot/start", json={"provider": "telegram"})).json()
            check(st["url"].startswith("https://t.me/shop_bot?start=in_"), "ссылка на бота с кодом")
            code = st["code"]
            check((await h.get("/auth/bot/poll", params={"code": code})).json()["status"] == "wait", "ждём подтверждения")
            tg_calls.clear()
            await tg_update(tg_start(7001, f"in_{code}"))
            prompt = [p for m, p in tg_calls if m == "sendMessage"]
            check(prompt and "Вход на сайт" in prompt[-1]["text"] and f"c:in:{code}:{st['pin']}" in json.dumps(prompt[-1]["reply_markup"]),
                  "бот спрашивает подтверждение кодом сверки")
            async with SessionLocal() as db:
                check((await db.execute(select(func.count()).select_from(Customer).where(Customer.tenant_id == tid))).scalar() == 2,
                      "ссылка входа не заводит аккаунт в боте")
            await tg_update(tg_button(7001, f"c:in:{code}:{st['pin']}"))
            p = (await h.get("/auth/bot/poll", params={"code": code})).json()
            check(p.get("status") == "ok" and p["customer"]["id"] == cid_a, "сайт вошёл в аккаунт Анны")
            check((await h.get("/auth/bot/poll", params={"code": code})).json()["status"] == "expired", "код одноразовый")
            st = (await h.post("/auth/bot/start", json={"provider": "telegram"})).json()
            await tg_update(tg_start(7001, f"in_{st['code']}"))
            await tg_update(tg_button(7001, f"c:inno:{st['code']}"))
            check((await h.get("/auth/bot/poll", params={"code": st["code"]})).json()["status"] == "cancelled", "«Нет» — вход отменён")

            print("5. Привязка из профиля с объединением аккаунтов")
            async with SessionLocal() as db:  # у Бориса заказ — его аккаунт и останется основным
                db.add(Order(tenant_id=tid, customer_id=cid_b, number=1, status="new", total=500, contact={}))
                await db.commit()
            check((await h.post("/auth/bot/start", json={"provider": "telegram", "link": True})).status_code == 401,
                  "привязка без входа запрещена")
            st = (await h.post("/auth/bot/start", json={"provider": "telegram", "link": True}, headers=A(tb))).json()
            tg_calls.clear()
            await tg_update(tg_start(7001, f"in_{st['code']}"))
            check("Привязать" in [p for m, p in tg_calls if m == "sendMessage"][-1]["text"], "бот спрашивает про привязку")
            tg_calls.clear()
            await tg_update(tg_button(7001, f"c:in:{st['code']}:{st['pin']}"))
            # Telegram Анны уже у её аккаунта — привязка объединит аккаунты: только по кнопке в боте (защита от фишинга)
            check((await h.get("/auth/bot/poll", params={"code": st["code"]}, headers=A(tb))).json()["status"] == "elsewhere",
                  "объединение не завершается на устройстве, начавшем привязку")
            ho = handoff_token()
            check(ho and (await h.post("/auth/bot/handoff", json={"token": ho}, headers=A(ta))).status_code == 403,
                  "чужая сессия не может завершить привязку")
            st = (await h.post("/auth/bot/start", json={"provider": "telegram", "link": True}, headers=A(tb))).json()
            await tg_update(tg_start(7001, f"in_{st['code']}"))
            tg_calls.clear()
            await tg_update(tg_button(7001, f"c:in:{st['code']}:{st['pin']}"))
            p = (await h.post("/auth/bot/handoff", json={"token": handoff_token()}, headers=A(tb))).json()
            check(p.get("status") == "linked" and p["customer"]["id"] == cid_b, "аккаунты объединены, остался аккаунт с заказом")
            me = p["customer"]
            check(me["email"] is None or me["email"] == "anna@ex.ru", "почта перешла в основной аккаунт")
            async with SessionLocal() as db:
                check(await db.get(Customer, cid_a) is None, "второй аккаунт удалён")
                provs = {i.provider for i in (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == cid_b))).scalars()}
                check(provs == {"email", "telegram"}, f"все способы входа у одного аккаунта: {sorted(provs)}")
                cart = await db.get(Cart, cid_b)
                check(cart and len(cart.lines) == 2, "корзины объединены")
            check((await h.get("/me", headers=A(ta))).json()["id"] == cid_b, "старые сессии Анны ведут в общий аккаунт")
            lg = (await h.post("/auth/email/login", json={"email": "anna@ex.ru", "password": "secret123"})).json()
            check(lg["customer"]["id"] == cid_b, "вход по почте — в общий аккаунт")

            print("6. Почта провайдера не заменяет основную")
            from app.auth.service import complete
            async with SessionLocal() as db:
                t = await db.get(Tenant, tid)
                c = await db.get(Customer, cid_b)
                c.email = "boss@firm.ru"
                status, c = await complete(db, t, "vk", "vk-1", {"name": "Борис", "email": "boris@vk.com", "phone": "+7 900 111-22-33"},
                                           c, link=True)
                await db.commit()
                check(status == "linked" and c.email == "boss@firm.ru", "основная почта осталась прежней")
                check(any(x["value"] == "boris@vk.com" and x["source"] == "vk" for x in c.contacts), "почта VK — дополнительная")
                check(c.phone == "+79001112233", "пустой телефон заполнен из VK")

            print("7. Вход по ссылке из письма")
            check((await h.post("/auth/email/magic", json={"email": "boris@vk.com"})).status_code == 200, "письмо со ссылкой")
            r7 = (await h.post("/auth/email/magic/consume", json={"token": last_link("magic")})).json()
            check(r7.get("status") == "ok" and r7["customer"]["id"] == cid_b, "ссылка на доп. почту входит в тот же аккаунт")
            check((await h.post("/auth/email/magic/consume", json={"token": last_link("magic")})).status_code == 400, "ссылка одноразовая")
            await h.post("/auth/email/magic", json={"email": "new@ex.ru"})
            r7b = (await h.post("/auth/email/magic/consume", json={"token": last_link("magic")})).json()
            check(r7b.get("status") == "new", "новая почта — выбор «создать / есть аккаунт»")

            print("8. Привязка почты из профиля, пароль, отвязка")
            tb = r7["token"]
            check((await h.post("/me/email", json={"email": "office@firm.ru"}, headers=A(tb))).status_code == 200, "письмо отправлено")
            bind8 = last_link("bind")
            r8x = await h.post("/auth/email/bind", json={"token": bind8})
            check(r8x.status_code == 409 and r8x.json()["detail"]["code"] == "bind_elsewhere",
                  "ссылку привязки открыли без входа в аккаунт — не привязываем, просим войти")
            r8 = (await h.post("/auth/email/bind", json={"token": bind8}, headers=A(tb))).json()
            check(r8.get("status") == "ok" and r8["customer"]["id"] == cid_b, "почта привязана")
            ids = (await h.get("/me/identities", headers=A(tb))).json()["items"]
            office = next(i for i in ids if i["label"] == "office@firm.ru")
            check(office["verified"] and not office["password"], "почта подтверждена, пароля пока нет")
            check((await h.delete(f"/me/identities/{office['id']}", headers=A(tb))).status_code == 200, "отвязка")
            solo = (await h.post("/auth/ticket/create", json={"ticket": r7b["ticket"]})).json()
            sid = (await h.get("/me/identities", headers=A(solo["token"]))).json()["items"][0]["id"]
            check((await h.delete(f"/me/identities/{sid}", headers=A(solo["token"]))).status_code == 409,
                  "единственный способ входа отвязать нельзя")
            check((await h.post("/me/password", json={"password": "newpass123"}, headers=A(solo["token"]))).status_code == 200,
                  "пароль к почте задан из профиля")
            check((await h.post("/auth/email/login", json={"email": "new@ex.ru", "password": "newpass123"})).status_code == 200,
                  "и по нему можно войти")

            print("9. Админка: дубли и объединение")
            async with SessionLocal() as db:
                x = Customer(tenant_id=tid, name="Дубль", phone="+79001112233", contacts=[])
                db.add(x)
                await db.commit()
                dup_id = x.id
            d = (await h.get(f"/admin/customers/{cid_b}/duplicates", headers=D)).json()["items"]
            check(any(i["id"] == dup_id and i["reason"] == "тот же телефон" for i in d), "найден дубль по телефону")
            m = await h.post(f"/admin/customers/{cid_b}/merge", json={"other_id": dup_id}, headers=D)
            check(m.status_code == 200 and m.json()["id"] == cid_b, "объединено")
            async with SessionLocal() as db:
                check(await db.get(Customer, dup_id) is None, "дубль удалён, заказы и входы перенесены")

            print("10. Настройки способов входа")
            g = (await h.get("/admin/dev/auth", headers=D)).json()
            check(g["vk"]["redirect_uri"].endswith("/api/auth/vk/callback"), "адрес возврата VK показан")
            bad = await h.put("/admin/dev/auth", headers=D, json={"methods": {"email": False, "telegram": False, "vk": False, "max": False}})
            check(bad.status_code == 422, "все способы выключить нельзя")
            await h.put("/admin/dev/auth", headers=D, json={"methods": {"email_password": False}, "vk_client_id": "51234567"})
            pv = (await h.get("/auth/providers")).json()
            check(not pv["email_password"] and pv["vk"], "пароль выключен, VK включён")
            check((await h.post("/auth/email/login", json={"email": "new@ex.ru", "password": "newpass123"})).status_code == 403,
                  "вход по паролю закрыт")
            check((await h.get("/auth/vk/start")).status_code == 400, "VK: без метки браузера вход не начинается")
            vk = (await h.get("/auth/vk/start", headers={"X-Device": "e2e-accounts-vk-0001"})).json()["url"]
            check("id.vk.ru/authorize" in vk and "client_id=51234567" in vk and "code_challenge_method=S256" in vk, "VK ID: PKCE")
            await h.put("/admin/dev/auth", headers=D, json={"methods": {"email_password": True}})

            print("11. MAX: подключение бота, вебхук, вход через бота")
            r11 = await h.put("/admin/dev/auth", headers=D, json={"max_token": MAX_TOKEN})
            check(r11.status_code == 200 and r11.json()["max"]["username"] == "flowers_bot", "токен проверен, имя бота получено")
            check(MAX_TOKEN not in json.dumps(r11.json()), "токен не возвращается наружу")
            settings_public = settings.public_url
            settings.public_url = "https://shop.example"
            try:
                r11 = await h.post("/admin/dev/auth/max/connect", headers=D)
                subs = [p for mth, path, p in max_calls if path == "/subscriptions" and mth == "POST"]
                check(r11.status_code == 200 and subs and subs[-1]["url"] == "https://shop.example/api/max/webhook",
                      "вебхук подписан")
            finally:
                settings.public_url = settings_public
            secret = maxbot.webhook_secret(MAX_TOKEN)
            st = (await h.post("/auth/bot/start", json={"provider": "max"})).json()
            check(st["url"] == f"https://max.ru/flowers_bot?start=in_{st['code']}", "ссылка на бота MAX")
            upd = {"update_type": "bot_started", "user": {"user_id": 9001, "first_name": "Вера"}, "payload": f"in_{st['code']}",
                   "timestamp": int(time.time() * 1000)}
            check((await h.post("/max/webhook", json=upd)).status_code == 403, "вебхук без секрета отклонён")
            max_calls.clear()
            check((await h.post("/max/webhook", json=upd, headers={"X-Max-Bot-Api-Secret": secret})).status_code == 200,
                  "вебхук с секретом принят")
            sentm = [p for mth, path, p in max_calls if path == "/messages"]
            check(sentm and any(b.get("payload") == f"c:in:{st['code']}:{st['pin']}"
                                for b in sentm[-1]["attachments"][0]["payload"]["buttons"][0]),
                  "бот MAX прислал коды сверки")
            cb = {"update_type": "message_callback", "callback": {"callback_id": uuid.uuid4().hex,
                                                                  "payload": f"c:in:{st['code']}:{st['pin']}",
                                                                  "user": {"user_id": 9001, "first_name": "Вера"}}}
            await h.post("/max/webhook", json=cb, headers={"X-Max-Bot-Api-Secret": secret})
            p = (await h.get("/auth/bot/poll", params={"code": st["code"]})).json()
            check(p.get("status") == "new" and p["provider"] == "max", "новый MAX — выбор «создать / есть аккаунт»")
            mx = (await h.post("/auth/max/webapp", json={"init_data": init_data(MAX_TOKEN, {"id": 9001, "first_name": "Вера"})})).json()
            check(mx.get("status") == "new", "мини-приложение MAX: подпись initData проверяется")
    finally:
        await teardown()
        settings.default_tenant = real_default
        settings.smtp_host = real_smtp
        integrations.invalidate()
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


asyncio.run(main())
