"""Сквозной тест двух Telegram-ботов (клиентского и сотрудников) без реального Telegram.

Bot API подменяется (httpx.MockTransport): тест видит, каким токеном сделан каждый вызов.
Отдельный тестовый магазин, удаляется в конце. Реальные токены не читаются и не печатаются.

docker compose exec -T api python -m tests.e2e_bots
"""
import asyncio
import json
import os
import sys
import types
import uuid

import httpx
from sqlalchemy import delete, select

from app.core import integrations
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.deps import get_redis
from app.core.security import hash_password
from app.models import AuthIdentity, Customer, NotificationLog, Order, PushSubscription, StaffUser, Tenant
import app.main as app_main
from app.notify import bot
from app.notify import service as ns
from app.notify import telegram as tg
from tests.staff_session import staff_token

API = os.environ.get("E2E_API", "http://localhost:8000/api")
SLUG = "e2e-bots"
CLIENT_TOKEN = "1111111:" + "C" * 35
STAFF_TOKEN = "2222222:" + "S" * 35
ok = True
calls: list[tuple[str, str, dict]] = []  # (бот, метод, параметры)
mid = 1000


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


def handler(request: httpx.Request) -> httpx.Response:
    global mid
    path = request.url.path
    who = "client" if CLIENT_TOKEN in path else "staff" if STAFF_TOKEN in path else "?"
    if "/file/bot" in path:
        calls.append((who, "download", {}))
        return httpx.Response(200, content=b"\x89PNG-fake")
    method = path.rsplit("/", 1)[1]
    ctype = request.headers.get("content-type", "")
    params = json.loads(request.content or b"{}") if "json" in ctype else {"multipart": True}
    calls.append((who, method, params))
    mid += 1
    result = {"message_id": mid}
    if method == "getFile":
        result = {"file_path": "photos/x.jpg"}
    if method == "getMe":
        result = {"username": "fake_bot"}
    return httpx.Response(200, json={"ok": True, "result": result})


_Real = httpx.AsyncClient


def fake_client(**kw):
    kw.pop("proxy", None)
    return _Real(transport=httpx.MockTransport(handler), **kw)


def sent(who=None, method="sendMessage", chat=None):
    return [p for w, m, p in calls if (who is None or w == who) and m == method
            and (chat is None or str(p.get("chat_id")) == str(chat))]


async def setup():
    await teardown()
    async with SessionLocal() as db:
        t = Tenant(slug=SLUG, name="E2E боты", title="Тест", settings={
            "telegram_recipients": [{"chat_id": "-1001", "name": "Общий"}],
            "bots": {"client": {"token": integrations.encrypt(CLIENT_TOKEN), "username": "shop_bot"},
                     "staff": {"token": integrations.encrypt(STAFF_TOKEN), "username": "staff_bot"}}})
        db.add(t)
        await db.flush()
        ids = {}
        for email, role, tgid in (("senior@b", "admin", 88801), ("m1@b", "manager", None), ("dev@b", "developer", None)):
            s = StaffUser(tenant_id=t.id, email=email, password_hash=hash_password(uuid.uuid4().hex), role=role,
                          name=email.split("@")[0], telegram_id=tgid)
            db.add(s)
            await db.flush()
            ids[email] = s.id
        await db.commit()
        return t, ids


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(NotificationLog).where(NotificationLog.tenant_id == t.id))
            await db.execute(delete(Order).where(Order.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


def msg(chat, text=None, **extra):
    m = {"message_id": 1, "chat": {"id": chat, "type": "private"}, "from": {"id": chat, "first_name": "Тест"}}
    if text is not None:
        m["text"] = text
    m.update(extra)
    return {"message": m}


async def as_bot(which, update):
    tg.current_bot.set(which)
    await bot.handle(update)


async def main():
    real_default = settings.default_tenant
    settings.default_tenant = SLUG  # только в этом процессе: боты и обработчики работают с тестовым магазином
    tg.httpx.AsyncClient = fake_client
    integrations.invalidate()
    r = get_redis()
    try:
        tenant, ids = await setup()

        print("1. Хранение токенов")
        raw = tenant.settings["bots"]["staff"]["token"]
        check(STAFF_TOKEN not in raw and integrations.decrypt(raw) == STAFF_TOKEN, "токен зашифрован и расшифровывается")
        cfg = await integrations.get()
        check(cfg.tg_token == CLIENT_TOKEN and cfg.staff_token == STAFF_TOKEN, "оба бота читаются из настроек магазина")
        check(cfg.username("staff") == "staff_bot" and cfg.username("client") == "shop_bot", "имена ботов")
        check(integrations.decrypt("мусор") == "", "битый шифр → пусто, без ошибки")

        print("2. Вызовы уходят нужному боту")
        calls.clear()
        await tg.call("getMe", bot="staff")
        await tg.call("getMe")
        tg.current_bot.set("staff")
        await tg.call("getMe")
        tg.current_bot.set("client")
        check([w for w, _, _ in calls] == ["staff", "client", "staff"], "явный bot= и текущий бот обработчика")

        print("3. Уведомление сотруднику — ботом сотрудников, правка — тем же ботом")
        calls.clear()
        async with SessionLocal() as db:
            e = await ns._claim(db, tenant.id, f"e2e-bots:{uuid.uuid4().hex}", "88801", "order_new", 1)
            await ns._send(db, e, "тест", None, bot="staff")
            e2 = await ns._claim(db, tenant.id, f"e2e-bots:{uuid.uuid4().hex}", "99001", "order_client", 1)
            await ns._send(db, e2, "клиенту", None)
            check(e.payload.get("bot") == "staff" and e2.payload.get("bot") == "client", "в журнале записан бот отправки")
        check(sent("staff", chat=88801) and sent("client", chat=99001), "сотруднику — staff, клиенту — client")

        print("4. Клиент пишет менеджеру → бот сотрудников; ответ реплаем → клиенту клиентским ботом")
        calls.clear()
        await r.delete("tg:talk:99001", "tg:talkack:99001")
        await r.set("tg:talk:99001", 0, ex=60)
        await as_bot("client", msg(99001, "Есть ли пионы?"))
        to_mgr = sent("staff", chat=88801)
        check(to_mgr and "пионы" in to_mgr[0]["text"], "вопрос пришёл старшему в бот сотрудников")
        check(sent("staff", chat=-1001), "и в общую группу — тоже ботом сотрудников")
        check(not sent("client", chat=88801), "клиентский бот менеджеру не пишет")
        check(sent("client", chat=99001), "клиенту — «передал менеджеру» клиентским ботом")
        reply_mid = [p for w, m, p in calls if w == "staff" and m == "sendMessage" and str(p.get("chat_id")) == "88801"]
        key = [k for k in await r.keys("tg:reply:staff:88801:*")]
        check(key, "связка ответа хранится отдельно для бота сотрудников")
        target_mid = int(key[0].rsplit(":", 1)[1]) if key else 0
        calls.clear()
        await as_bot("staff", msg(88801, "Есть, 40 см", reply_to_message={"message_id": target_mid}))
        to_client = sent("client", chat=99001)
        check(to_client and "40 см" in to_client[0]["text"], "ответ менеджера ушёл клиенту клиентским ботом")
        check(any("Отправлено" in p["text"] for p in sent("staff", chat=88801)), "менеджеру — подтверждение в боте сотрудников")
        check(not await r.get(bot.reply_key("client", 88801, target_mid)), "клиентская связка с тем же номером не путается")
        del reply_mid

        print("5. Фото от клиента пересылается между ботами")
        calls.clear()
        await r.set("tg:talk:99001", 0, ex=60)
        await as_bot("client", msg(99001, None, photo=[{"file_id": "small", "file_size": 10}, {"file_id": "big", "file_size": 99}],
                                   caption="вот такие"))
        methods = [(w, m) for w, m, _ in calls]
        check(("client", "getFile") in methods and ("client", "download") in methods, "файл скачан клиентским ботом")
        check(("staff", "sendPhoto") in methods, "и отправлен ботом сотрудников")
        check(("staff", "copyMessage") not in methods, "copyMessage между ботами не используется")

        print("6. Привязка Telegram сотрудника по ссылке")
        code = "e2e" + uuid.uuid4().hex
        await r.set(f"tg:link:{code}", ids["m1@b"], ex=60)
        calls.clear()
        await as_bot("staff", msg(77701, f"/start link_{code}"))
        async with SessionLocal() as db:
            m1 = await db.get(StaffUser, ids["m1@b"])
            check(m1.telegram_id == 77701, "Telegram записан в профиль сотрудника")
        check(any("подключён" in p["text"] for p in sent("staff", chat=77701)), "бот подтвердил привязку")
        calls.clear()
        await as_bot("staff", msg(77701, f"/start link_{code}"))
        check(any("устарела" in p["text"] for p in sent("staff", chat=77701)), "ссылка одноразовая")
        code2 = "e2e" + uuid.uuid4().hex
        await r.set(f"tg:link:{code2}", ids["m1@b"], ex=60)
        calls.clear()
        await as_bot("staff", msg(88801, f"/start link_{code2}"))
        check(any("уже подключён" in p["text"] for p in sent("staff", chat=88801)), "чужой Telegram не перехватить")

        print("7. Бот сотрудников: меню и посторонние")
        calls.clear()
        await as_bot("staff", msg(55501, "/start"))
        check(any("рабочий бот" in p["text"] for p in sent("staff", chat=55501)), "постороннему — как подключиться")
        async with SessionLocal() as db:
            check((await db.execute(select(Customer).join(AuthIdentity, AuthIdentity.customer_id == Customer.id).where(
                AuthIdentity.provider_uid == "55501", Customer.tenant_id == tenant.id))).first() is None,
                "бот сотрудников не заводит клиентов в CRM")
        calls.clear()
        await as_bot("staff", msg(77701, "/start"))
        menu = sent("staff", chat=77701)
        btns = [b for row in (menu[0]["reply_markup"]["inline_keyboard"] if menu else []) for b in row]
        check(any(b.get("web_app", {}).get("url", "").endswith("/admin/login?tg=1") for b in btns), "в меню кнопка «Админка»")
        check(any(b.get("callback_data") == "m:list:new" for b in btns), "менеджеру — списки заказов")
        calls.clear()
        await as_bot("staff", {"callback_query": {"id": "1", "data": "c:sub", "from": {"id": 77701},
                                                  "message": {"message_id": 5, "chat": {"id": 77701}}}})
        check(not sent("staff", chat=77701) and any(m == "answerCallbackQuery" for _, m, _ in calls),
              "клиентские кнопки в боте сотрудников не работают")

        print("8. Вход в админку через бота (подтверждение)")
        with httpx.Client(base_url=API, headers={"X-Tenant": SLUG}, timeout=30) as h:
            for k in await r.keys("rl:*"):
                await r.delete(k)
            now = __import__("time").time()

            def staff_ticket(pin=47, dev_id=None):
                c = "e2e" + uuid.uuid4().hex
                return c, json.dumps({"t": tenant.id, "s": "wait", "pin": pin, "ts": now, "dev": "Chrome, Windows",
                                      "dev_id": dev_id})

            def press(data, uid=77701):
                return {"callback_query": {"id": "2", "data": data, "from": {"id": uid},
                                           "message": {"message_id": 6, "chat": {"id": uid}}}}

            def edits(chat):
                return [p for w, m, p in calls if m == "editMessageText" and str(p.get("chat_id")) == str(chat)]

            DEV_PC, DEV_PHONE = "pc" + "x" * 20, "phone" + "y" * 20
            lc, raw = staff_ticket()
            await r.set(f"tg:login:{lc}", raw, ex=180)
            p = h.post(f"/admin/auth/tg-login/{lc}")
            check(p.status_code == 200 and p.json().get("pending"), "пока не подтверждено — ждём")
            calls.clear()
            await as_bot("staff", msg(77701, f"/start login_{lc}"))
            ask = sent("staff", chat=77701)
            kb = json.dumps(ask[0].get("reply_markup")) if ask else ""
            check(ask and f"s:login:{lc}:47" in kb and f"s:notme:{lc}" in kb and kb.count("s:login:") == 3,
                  "бот присылает три кода и «Это не я»")
            check(ask and "Chrome, Windows" in ask[0]["text"] and "Это не я" in ask[0]["text"], "в сообщении — устройство и предупреждение")
            await as_bot("staff", msg(55501, f"/start login_{lc}"))
            check(any("не подключён" in p["text"] for p in sent("staff", chat=55501)), "постороннему войти нельзя")
            wrong = next(n for n in range(10, 100) if n != 47)
            await as_bot("staff", press(f"s:login:{lc}:{wrong}"))
            p = h.post(f"/admin/auth/tg-login/{lc}")
            check(p.status_code == 410 and "не совпал" in p.json().get("detail", ""), "неверный код сжигает вход")

            lc, raw = staff_ticket()
            await r.set(f"tg:login:{lc}", raw, ex=180)
            await as_bot("staff", press(f"s:notme:{lc}"))
            p = h.post(f"/admin/auth/tg-login/{lc}")
            check(p.status_code == 410 and "отменён" in p.json().get("detail", ""), "«Это не я» — вход отменён")
            async with SessionLocal() as db:
                from app.models import AuditLog
                acts = set((await db.execute(select(AuditLog.action).where(AuditLog.tenant_id == tenant.id))).scalars())
            check({"staff.login_denied", "staff.login_bad_pin"} <= acts, "отказ и неверный код — в журнале")

            print("8б. Новое устройство: сессия не выдаётся тому, кто начал вход, — вход по кнопке в боте")
            lc, raw = staff_ticket(dev_id=DEV_PC)
            await r.set(f"tg:login:{lc}", raw, ex=180)
            calls.clear()
            await as_bot("staff", press(f"s:login:{lc}:47"))
            ed = edits(77701)
            url = next((b.get("url") for e in ed for row in (e.get("reply_markup") or {}).get("inline_keyboard", [])
                        for b in row if b.get("url")), "")
            check("/admin/login?h=" in url, "бот прислал кнопку «Открыть управление»")
            p = h.post(f"/admin/auth/tg-login/{lc}")
            check(p.status_code == 200 and p.json().get("elsewhere") and not p.json().get("token"),
                  "устройство, начавшее вход, сессию не получило")
            async with _Real(transport=httpx.ASGITransport(app=app_main.app), base_url="http://t/api",
                             headers={"X-Tenant": SLUG, "X-Device": DEV_PHONE, "User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/120"}) as a:
                calls.clear()
                ho = await a.post("/admin/auth/tg-handoff", json={"token": url.split("h=")[1]})
                tok = ho.json().get("token")
                check(ho.status_code == 200 and tok and ho.json()["user"]["email"] == "m1@b", "вход по кнопке — на устройстве владельца Telegram")
                again = await a.post("/admin/auth/tg-handoff", json={"token": url.split("h=")[1]})
                check(again.status_code == 410, "кнопка одноразовая")
                await asyncio.sleep(0.3)
                al = sent("staff", chat=77701)
                check(al and "Выполнен вход" in al[0]["text"] and "Android" in al[0]["text"]
                      and "s:outall" in json.dumps(al[0].get("reply_markup")), "в бот — «Выполнен вход… Завершить все сеансы»")

                print("8в. Знакомое устройство — обычный вход по коду")
                lc, raw = staff_ticket(dev_id=DEV_PHONE)
                await r.set(f"tg:login:{lc}", raw, ex=180)
                await as_bot("staff", press(f"s:login:{lc}:47"))
                calls.clear()
                p = await a.post(f"/admin/auth/tg-login/{lc}")
                check(p.status_code == 200 and p.json().get("token"), "после подтверждения выдана сессия")
                await asyncio.sleep(0.3)
                check(not sent("staff", chat=77701), "о входе со знакомого устройства бот не пишет")
                tok = p.json().get("token")
                me = await a.get("/admin/auth/me", headers={"Authorization": f"Bearer {tok}"})
                check(me.status_code == 200 and me.json()["role"] == "manager", "сессия работает в админке")
                check((await a.post(f"/admin/auth/tg-login/{lc}")).status_code == 410, "код входа одноразовый")

                print("8г. «Завершить все сеансы» из бота")
                await as_bot("staff", press("s:outall"))
                me = await a.get("/admin/auth/me", headers={"Authorization": f"Bearer {tok}"})
                check(me.status_code == 401, "все сеансы сотрудника закрыты")
            async with SessionLocal() as db:
                from app.auth.service import issue_session
                from types import SimpleNamespace as _NS
                req = _NS(headers={}, client=None)
                tok = await issue_session(db, req, tenant, "staff", ids["m1@b"])
                await db.commit()
            check(h.post("/admin/auth/telegram", json={"init_data": "user=1&hash=bad"}).status_code == 401,
                  "поддельный initData отклонён")

            print("9. Подключения — только разработчику")
            A = lambda t: {"Authorization": f"Bearer {t}"}
            st = h.put("/admin/integrations/bots/staff", json={"token": "abc"}, headers=A(tok))
            check(st.status_code in (403, 422), "менеджер не может менять токены")
            async with SessionLocal() as db:
                await db.execute(StaffUser.__table__.update().where(StaffUser.id == ids["m1@b"]).values(role="admin"))
                await db.commit()
            check(h.get("/admin/integrations", headers=A(tok)).status_code == 403, "старшему менеджеру подключения закрыты")
            check(h.put("/admin/integrations/bots/staff", json={"token": "1234567:" + "x" * 35}, headers=A(tok)).status_code == 403,
                  "старший не может менять токены")
            check(h.post("/admin/integrations/smtp/test", headers=A(tok)).status_code == 403, "и тестировать почту")
            check(h.get("/admin/telegram", headers=A(tok)).status_code == 200, "получатели заказов — доступны старшему")
            dev = await staff_token(SLUG, "dev@b")
            st = h.put("/admin/integrations/bots/staff", json={"token": "плохой"}, headers=A(dev))
            check(st.status_code == 422, "кривой токен отклонён по формату")
            st = h.get("/admin/integrations", headers=A(dev))
            body = st.text
            check(st.status_code == 200 and "telegram_staff" in st.json() and "token" not in json.dumps(st.json()["telegram"]),
                  "разработчику — статус ботов без токенов")
            check(CLIENT_TOKEN not in body and STAFF_TOKEN not in body, "токены в ответах API не встречаются")

            print("10. Разработчик — полный доступ; роль защищена")
            for path in ("/admin/orders", "/admin/customers", "/admin/staff", "/admin/supply", "/admin/team", "/admin/ordering"):
                check(h.get(path, headers=A(dev)).status_code == 200, f"разработчику открыто {path}")
            st = h.post("/admin/staff/invites", json={"role": "developer"}, headers=A(tok))
            check(st.status_code == 403, "старший не может пригласить разработчика")
            st = h.patch(f"/admin/staff/{ids['dev@b']}", json={"is_active": False}, headers=A(tok))
            check(st.status_code == 403, "старший не может отключить разработчика")
            st = h.patch(f"/admin/staff/{ids['dev@b']}", json={"role": "manager"}, headers=A(tok))
            check(st.status_code == 403, "и понизить его")
            st = h.post("/admin/staff/invites", json={"role": "developer"}, headers=A(dev))
            check(st.status_code == 200 and st.json()["role_label"] == "Разработчик", "разработчик приглашает разработчика")
            st = h.patch(f"/admin/staff/{ids['m1@b']}", json={"role": "owner"}, headers=A(dev))
            check(st.status_code == 200 and st.json()["role"] == "owner", "разработчик назначает владельца")

        print("11. Вход на сайт через бота: сверка кода, «Это не я», сотрудник — по кнопке")
        async with _Real(transport=httpx.ASGITransport(app=app_main.app), base_url="http://t/api",
                         headers={"X-Tenant": SLUG, "X-Device": "site" + "z" * 20,
                                  "User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/120"}) as a:
            def ticket(pin=31, **extra):
                c = uuid.uuid4().hex[:24]
                return c, json.dumps({"t": tenant.id, "p": "telegram", "s": "wait", "link": None, "name": "",
                                      "dev": "Chrome, Windows", "dev_id": "site" + "z" * 20, "pin": pin,
                                      "ts": __import__("time").time(), "tgu": None, **extra})

            def press(data, uid):
                return {"callback_query": {"id": "3", "data": data, "from": {"id": uid, "first_name": "Тест"},
                                           "message": {"message_id": 7, "chat": {"id": uid}}}}

            st = await a.post("/auth/bot/start", json={"provider": "telegram"})
            check(st.status_code != 200 or (10 <= st.json().get("pin", 0) <= 99 and st.json()["expires_in"] <= 180),
                  "сайт получает код сверки, вход живёт не больше 3 минут")
            code, raw = ticket()
            await r.set(f"auth:bot:{code}", raw, ex=180)
            calls.clear()
            await as_bot("client", msg(99001, f"/start in_{code}"))
            ask = sent("client", chat=99001)
            kb = json.dumps(ask[0].get("reply_markup")) if ask else ""
            check(f"c:in:{code}:31" in kb and kb.count("c:in:") == 3 and f"c:inno:{code}" in kb, "три кода и «Это не я»")
            calls.clear()
            await as_bot("client", press(f"c:in:{code}:31", 99001))
            p = (await a.get("/auth/bot/poll", params={"code": code})).json()
            ctok = p.get("token")
            check(p.get("status") == "ok" and ctok, "верный код — обычный вход клиента")
            await asyncio.sleep(0.3)
            al = sent("client", chat=99001)
            check(al and "Выполнен вход" in al[-1]["text"] and "c:outall" in json.dumps(al[-1].get("reply_markup")),
                  "вход с нового устройства — сообщение в бот")

            code, raw = ticket()
            await r.set(f"auth:bot:{code}", raw, ex=180)
            await as_bot("client", press(f"c:inno:{code}", 99001))
            p = (await a.get("/auth/bot/poll", params={"code": code})).json()
            check(p == {"status": "cancelled", "reason": "notme"}, "«Это не я» — вход отменён")
            code, raw = ticket()
            await r.set(f"auth:bot:{code}", raw, ex=180)
            await as_bot("client", press(f"c:in:{code}:{32}", 99001))
            p = (await a.get("/auth/bot/poll", params={"code": code})).json()
            check(p.get("status") == "cancelled" and p.get("reason") == "pin", "неверный код — вход сгорел")

            # Telegram 88801 — старший менеджер: вход начат на чужом (незнакомом) устройстве
            code, raw = ticket()
            await r.set(f"auth:bot:{code}", raw, ex=180)
            calls.clear()
            await as_bot("client", press(f"c:in:{code}:31", 88801))
            url = next((b.get("url") for e in [p for w, m, p in calls if m == "editMessageText"]
                        for row in (e.get("reply_markup") or {}).get("inline_keyboard", []) for b in row if b.get("url")), "")
            check("/login?bh=" in url, "аккаунт сотрудника — бот прислал кнопку «Войти на этом устройстве»")
            p = (await a.get("/auth/bot/poll", params={"code": code})).json()
            check(p == {"status": "elsewhere"}, "начавшее вход устройство сессию не получило")
            ho = await a.post("/auth/bot/handoff", json={"token": url.split("bh=")[1]}, headers={"X-Device": "own" + "q" * 20})
            check(ho.status_code == 200 and ho.json().get("status") in ("ok", "new"), "вход по кнопке — у владельца Telegram")
            check((await a.post("/auth/bot/handoff", json={"token": url.split("bh=")[1]})).status_code == 410, "кнопка одноразовая")

            check((await a.get("/me", headers={"Authorization": f"Bearer {ctok}"})).status_code == 200, "сессия клиента работает")
            await as_bot("client", press("c:outall", 99001))
            me = await a.get("/me", headers={"Authorization": f"Bearer {ctok}"})
            check(me.status_code == 401, "«Завершить все сеансы» закрыл сессию клиента")

        print("12. Сотрудник без Telegram: push на устройство и письмо о новом заказе")
        from cryptography.hazmat.primitives import serialization as _ser
        from cryptography.hazmat.primitives.asymmetric import ec as _ec

        from app.core import queue as _queue
        from app.notify import push as _push
        from app.notify import staff_notify as _sn

        pub = _ec.generate_private_key(_ec.SECP256R1()).public_key().public_bytes(
            _ser.Encoding.X962, _ser.PublicFormat.UncompressedPoint)
        dev_tok = await staff_token(SLUG, "dev@b")
        async with _Real(transport=httpx.ASGITransport(app=app_main.app), base_url="http://t/api",
                         headers={"X-Tenant": SLUG, "Authorization": f"Bearer {dev_tok}"}) as a:
            ep = "https://fcm.googleapis.com/fcm/send/e2e-" + uuid.uuid4().hex
            sub = await a.post("/admin/me/push/subscribe", json={"endpoint": ep, "p256dh": _push.b64u(pub),
                                                                  "auth": _push.b64u(os.urandom(16))})
            check(sub.status_code == 200 and sub.json()["on"] and not sub.json()["telegram"], "сотрудник подписал устройство")
            bad = await a.post("/admin/me/push/subscribe", json={"endpoint": "https://10.0.0.1/x", "p256dh": _push.b64u(pub),
                                                                  "auth": _push.b64u(os.urandom(16))})
            check(bad.status_code == 422, "адрес не push-сервера — отказ (SSRF)")
            check((await a.post("/admin/me/push/state", json={"endpoint": ep})).json()["on"], "состояние «включено»")
        mails = []

        async def fake_enqueue(name, *args, **kw):
            mails.append((name, args[0]))

        async def mail_on():
            return types.SimpleNamespace(email=True)
        real_enqueue, real_integr = _queue.enqueue, _sn.integrations
        _queue.enqueue, _sn.integrations = fake_enqueue, types.SimpleNamespace(get=mail_on)
        try:
            async with SessionLocal() as db:
                c = Customer(tenant_id=tenant.id, name="Покупатель", manager_id=ids["dev@b"])
                db.add(c)
                await db.flush()
                o = Order(tenant_id=tenant.id, number=901, customer_id=c.id, status="new", contact={"name": "Покупатель"},
                          total=1000, manager_id=ids["dev@b"])
                db.add(o)
                await db.commit()
                oid = o.id
            calls.clear()
            async with SessionLocal() as db:
                await ns.notify_order(db, oid, "new")
            web = [x for x in calls if x[1].startswith("e2e-")]  # Web Push ушёл на адрес подписки (подменённый httpx)
            check(web, "push ушёл на устройство сотрудника без Telegram")
            check(not mails, "push дошёл — письма нет")
            async with SessionLocal() as db:
                await db.execute(delete(PushSubscription).where(PushSubscription.staff_user_id == ids["dev@b"]))
                await db.commit()
            async with SessionLocal() as db:
                await ns.notify_order(db, oid, "resend:1")
            check(not mails, "повторная отправка заказа — без письма")
            async with SessionLocal() as db:
                o2 = Order(tenant_id=tenant.id, number=902, customer_id=c.id, status="new", contact={"name": "Покупатель"},
                           total=500, manager_id=ids["dev@b"])
                db.add(o2)
                await db.commit()
                oid2 = o2.id
            async with SessionLocal() as db:
                await ns.notify_order(db, oid2, "new")
                await ns.notify_order(db, oid2, "new")
            check(mails == [("send_email", "dev@b")], "нет ни Telegram, ни устройств — одно письмо на новый заказ")
        finally:
            _queue.enqueue, _sn.integrations = real_enqueue, real_integr
    finally:
        for pat in ("tg:talk:99001", "tg:talkack:99001", "tg:reply:staff:88801:*", "tg:reply:88801:*"):
            for k in await r.keys(pat):
                await r.delete(k)
        settings.default_tenant = real_default
        tg.httpx.AsyncClient = _Real
        integrations.invalidate()
        await teardown()
    print("ИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
