"""Сквозной тест ИП с несколькими адресами: организация, приглашения людей на адреса, видимость (IDOR),
ветки чатов заказов, общий чат ИП, одна запись ИП у менеджера, уведомления без дублей, обычный клиент без изменений.

python -m tests.e2e_orgs /tmp/price.xls   (API на localhost:8000, воркер обрабатывает прайс)
"""
import asyncio
import secrets
import sys
import time
import uuid

import httpx
from sqlalchemy import delete, func, select

from app.cli import DEFAULT_CATEGORIES, slugify
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.models import AuthIdentity, Category, Customer, Order, OrderMessage, Session, StaffUser, Tenant
from tests.staff_session import staff_token

API = "http://localhost:8000/api"
SLUG = "e2e-orgs"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


PEOPLE = {"owner": ("Пётр Владелец", 7001), "a": ("Анна Мира", 7002), "b": ("Борис Ленина", 7003),
          "all": ("Вера Все", 7004), "r": ("Обычный Клиент", 7005), "x": ("Посторонний", 7006)}


async def setup():
    pw = secrets.token_urlsafe(16)
    async with SessionLocal() as db:
        await teardown_db(db)
        t = Tenant(slug=SLUG, name="E2E orgs", title="Тест", manager_name="Т",
                   settings={"match_auto_threshold": 95, "match_review_threshold": 80, "telegram_recipients": []})
        db.add(t)
        await db.flush()
        for i, (n, kw) in enumerate(DEFAULT_CATEGORIES):
            db.add(Category(tenant_id=t.id, name=n, slug=slugify(n), sort=i, match_keywords=kw))
        db.add(StaffUser(tenant_id=t.id, email="own@example.com", password_hash=hash_password(pw), role="owner", name="Владелец"))
        db.add(StaffUser(tenant_id=t.id, email="mgr@example.com", password_hash=hash_password(pw), role="manager", name="Менеджер Ольга"))
        db.add(StaffUser(tenant_id=t.id, email="mgr2@example.com", password_hash=hash_password(pw), role="manager", name="Чужой менеджер"))
        await db.flush()
        ids, toks = {}, {}
        for who, (name, tg) in PEOPLE.items():
            c = Customer(tenant_id=t.id, name=name)
            db.add(c)
            await db.flush()
            db.add(AuthIdentity(tenant_id=t.id, customer_id=c.id, provider="telegram", provider_uid=str(tg),
                                data={"allows_write_to_pm": True}, verified_at=func.now()))
            tok = new_token()
            db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=c.id,
                           expires_at=expires_in(days=1)))
            ids[who], toks[who] = c.id, tok
        await db.commit()
        return t.id, ids, toks


async def teardown_db(db):
    t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
    if t:
        await db.execute(delete(OrderMessage).where(OrderMessage.tenant_id == t.id))
        await db.execute(delete(Order).where(Order.tenant_id == t.id))
        await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
        await db.execute(delete(Tenant).where(Tenant.id == t.id))
    await db.commit()


async def teardown():
    async with SessionLocal() as db:
        await teardown_db(db)


def wait_ready(c, vid):
    for _ in range(120):
        v = c.get(f"/admin/prices/{vid}").json()
        if v["status"] != "parsing":
            return v
        time.sleep(0.5)
    raise TimeoutError("воркер не обработал прайс")


def client(tok=None):
    h = {"X-Tenant": SLUG}
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return httpx.Client(base_url=API, headers=h, timeout=60)


async def bots_threads(tid, ids, org, oA, oB, oV, oR, sent):
    """Боты знают про ветки ИП: ответ реплаем, «Куда отправить?», подпись ветки у менеджера, ответ менеджера в ветку."""
    print("8b. Боты: ветки чатов ИП")
    from app.core.deps import get_redis
    from app.notify import bot
    from app.notify import service as ns
    from app.notify import telegram as tg

    real_default, real_enqueue = settings.default_tenant, bot.try_enqueue
    settings.default_tenant = SLUG
    queued = []

    async def fake_enqueue(fn, *args, **kw):
        queued.append((fn, *args))
        return True
    bot.try_enqueue = fake_enqueue
    tg.current_bot.set("client")
    r = get_redis()
    MGR = 7100
    users = {k: {"id": PEOPLE[k][1], "first_name": PEOPLE[k][0].partition(" ")[0],
                 "last_name": PEOPLE[k][0].partition(" ")[2]}
             for k in PEOPLE}
    n = [500]

    def upd(who, text=None, reply_to=None, **extra):
        n[0] += 1
        u = users[who] if isinstance(who, str) else {"id": who, "first_name": "Ольга"}
        m = {"message_id": n[0], "chat": {"id": u["id"], "type": "private"}, "from": u, **extra}
        if text is not None:
            m["text"] = text
        if reply_to:
            m["reply_to_message"] = {"message_id": reply_to}
        return {"message": m}

    def cq(who, data, mid=1):
        u = users[who]
        return {"callback_query": {"id": "q", "from": u, "data": data,
                                   "message": {"message_id": mid, "chat": {"id": u["id"]}}}}

    def last_to(chat, method="sendMessage"):
        return [(i + 1, p) for i, (m, p) in enumerate(sent) if m == method and str(p.get("chat_id")) == str(chat)]

    async def msgs(**where):
        async with SessionLocal() as db:
            q = select(OrderMessage).where(OrderMessage.tenant_id == tid)
            for k, v in where.items():
                q = q.where(getattr(OrderMessage, k) == v if v is not None else getattr(OrderMessage, k).is_(None))
            return list((await db.execute(q.order_by(OrderMessage.id))).scalars())

    def nonce_of(p):
        return p["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":")[2]

    async def clear(*chats):
        for c in chats:
            for k in ("thrsel", "thrq", "thrn", "thrack", "talk", "talkack"):
                await r.delete(f"tg:{k}:{c}")

    try:
        async with SessionLocal() as db:
            mgr_row = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tid, StaffUser.email == "mgr@example.com"))).scalar_one()
            mgr_row.telegram_id = MGR
            own_row = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tid, StaffUser.email == "own@example.com"))).scalar_one()
            own_row.telegram_id = 7101  # старший: ему — сообщения незакреплённого обычного клиента
            await db.commit()
        await clear(*(p[1] for p in PEOPLE.values()))

        # уведомление Анне по ветке её заказа → ответ реплаем ложится в эту ветку
        sent.clear()
        async with SessionLocal() as db:
            m3 = OrderMessage(tenant_id=tid, customer_id=ids["a"], order_id=oA["id"], org_id=org["id"], author="staff",
                              staff_user_id=mgr_row.id, text="Уточните время")
            db.add(m3)
            await db.commit()
            await ns.notify_order(db, oA["id"], f"chat:{m3.id}")
        note = last_to(7002)
        check(note and await r.get(bot.thread_key(7002, note[-1][0], "telegram")) == f"o{oA['id']}",
              "уведомление по заказу запомнило ветку для ответа реплаем")
        sent.clear()
        await bot.handle(upd("a", "Привезите к 9", reply_to=note[-1][0]))
        got = [m for m in await msgs(order_id=oA["id"], author="customer") if m.text == "Привезите к 9"]
        check(got and got[0].org_id == org["id"] and got[0].customer_id == ids["a"], "ответ реплаем — в ветку заказа Анны")
        to_mgr = last_to(MGR)
        check(to_mgr and f"ИП Петров · №{oA['number']}" in to_mgr[0][1]["text"] and "Мира" in to_mgr[0][1]["text"],
              f"менеджеру в Telegram видна ветка «ИП · №N · адрес» ({to_mgr[0][1]['text'][:120] if to_mgr else '—'})")
        check(to_mgr and await r.get(bot.reply_key("client", MGR, to_mgr[0][0])) == f"7002|o{oA['id']}",
              "ответ менеджера реплаем привязан к ветке")
        check(any("Отправлено" in p.get("text", "") and "№" in p.get("text", "") for _, p in last_to(7002)),
              "Анне — подтверждение, в какую ветку ушло")

        # менеджер отвечает реплаем — в ту же ветку, доставка всем, кто видит ветку (очередь уведомлений)
        sent.clear()
        queued.clear()
        await bot.handle(upd(MGR, "Хорошо, к 9", reply_to=to_mgr[0][0]))
        st = [m for m in await msgs(order_id=oA["id"], author="staff") if m.text == "Хорошо, к 9"]
        check(st and st[0].org_id == org["id"] and st[0].staff_user_id == mgr_row.id, "ответ менеджера из Telegram — в ветку заказа")
        check(("notify_order", oA["id"], f"chat:{st[0].id}") in queued if st else False,
              "доставка ответа — уведомлением ветки (владельцу, «всем адресам», адресу)")
        check(not last_to(7002) and any("ИП Петров" in p.get("text", "") for _, p in last_to(MGR)),
              "напрямую клиенту не дублируется; менеджеру — «Отправлено · ветка»")
        check(got and (await msgs(id=got[0].id))[0].read_at is not None, "сообщения ветки прочитаны менеджером")

        # следующее сообщение Анны без реплая — в ту же ветку без вопроса
        sent.clear()
        await bot.handle(upd("a", "Спасибо"))
        check(any(m.text == "Спасибо" for m in await msgs(order_id=oA["id"])), "после ответа менеджера — в ту же ветку, без вопроса")
        check(not any("Куда отправить" in p.get("text", "") for _, p in last_to(7002)), "вопрос «Куда отправить?» не задан")

        # «Куда отправить?»: Вера (все адреса) без выбранной ветки
        await clear(7004)
        sent.clear()
        await bot.handle(upd("all", "/manager"))
        await bot.handle(upd("all", "Вопрос раз"))
        await bot.handle(upd("all", "Вопрос два"))
        asks = [(i, p) for i, p in last_to(7004) if "Куда отправить" in p.get("text", "")]
        check(len(asks) == 1, f"вопрос «Куда отправить?» задан один раз на два сообщения ({len(asks)})")
        kb = asks[0][1]["reply_markup"]["inline_keyboard"] if asks else []
        datas = [b["callback_data"] for row in kb for b in row]
        check(len(datas) >= 3 and datas[0].endswith(":c") and any(d.endswith(f":o{oB['id']}") for d in datas)
              and len(datas) <= 6 and all(len(d.encode()) <= 64 for d in datas),
              f"кнопки: общий чат + активные заказы (≤5), callback_data короткие ({datas})")
        check(not any(m.text.startswith("Вопрос") for m in await msgs(customer_id=ids["all"])), "до выбора сообщения не сохранены")
        nonce = nonce_of(asks[0][1]) if asks else "x"
        sent.clear()
        await bot.handle(cq("all", f"c:thr:{nonce}:o{oB['id']}", mid=asks[0][0] if asks else 1))
        vb = [m.text for m in await msgs(order_id=oB["id"], customer_id=ids["all"])]
        check(vb == ["Вопрос раз", "Вопрос два"], f"оба сообщения ушли в выбранную ветку ({vb})")
        check(any(m == "editMessageText" and "Отправлено" in p.get("text", "") and "c:thrsw" in str(p.get("reply_markup"))
                  for m, p in sent), "вопрос превратился в подтверждение с кнопкой «Сменить ветку»")
        await bot.handle(upd("all", "Вопрос три"))
        check("Вопрос три" in [m.text for m in await msgs(order_id=oB["id"])], "выбор запомнен: третье — туда же")
        sent.clear()
        await bot.handle(cq("all", f"c:thr:{nonce}:c"))
        check(any(m == "answerCallbackQuery" and "устарела" in (p.get("text") or "") for m, p in sent), "старая кнопка не срабатывает")
        sent.clear()
        await bot.handle(cq("all", "c:thrsw"))
        sw = [p for _, p in last_to(7004) if "Куда отправлять" in p.get("text", "")]
        check(sw, "«Сменить ветку» — снова выбор")
        await bot.handle(cq("all", f"c:thr:{nonce_of(sw[0]) if sw else 'x'}:c"))
        await bot.handle(upd("all", "В общий"))
        vc = [m for m in await msgs(customer_id=ids["all"]) if m.text == "В общий"]
        check(vc and vc[0].order_id is None and vc[0].org_id == org["id"], "после смены — в общий чат ИП")
        # фото без подписи (без режима переписки) — тоже с выбором ветки
        await clear(7004)
        sent.clear()
        await bot.handle(upd("all", photo=[{"file_id": "F1", "file_size": 10}], caption="Фото витрины"))
        asks = [p for _, p in last_to(7004) if "Куда отправить" in p.get("text", "")]
        check(asks, "фото: вопрос «Куда отправить?»")
        await bot.handle(cq("all", f"c:thr:{nonce_of(asks[0]) if asks else 'x'}:o{oV['id']}"))
        vp = [m for m in await msgs(order_id=oV["id"], customer_id=ids["all"]) if "Фото витрины" in m.text]
        check(vp and vp[0].org_id == org["id"], "фото ушло в выбранную ветку")

        # видимость: Анна не может отправить в ветку чужого адреса ни кнопкой, ни реплаем
        await clear(7002)
        sent.clear()
        await bot.handle(upd("a", "/manager"))
        await bot.handle(upd("a", "Взлом"))
        asks = [p for _, p in last_to(7002) if "Куда отправить" in p.get("text", "")]
        datas = [b["callback_data"] for row in (asks[0]["reply_markup"]["inline_keyboard"] if asks else []) for b in row]
        check(asks and not any(d.endswith(f":o{oB['id']}") for d in datas) and any(d.endswith(f":o{oV['id']}") for d in datas),
              "Анне в выборе — заказы её адреса (свой и Веры), не Ленина")
        sent.clear()
        await bot.handle(cq("a", f"c:thr:{nonce_of(asks[0]) if asks else 'x'}:o{oB['id']}"))
        check(any(m == "answerCallbackQuery" and "недоступна" in (p.get("text") or "") for m, p in sent), "подделанная кнопка чужой ветки — отказ")
        await r.set(bot.thread_key(7002, 99999, "telegram"), f"o{oB['id']}", ex=60)
        await bot.handle(upd("a", "Взлом реплаем", reply_to=99999))
        check(not any(m.customer_id == ids["a"] for m in await msgs(order_id=oB["id"])), "в ветку чужого адреса ничего не попало")

        # список заказов в боте — видимые заказы ИП с адресом
        sent.clear()
        await bot.handle(upd("a", "/orders"))
        t = (last_to(7002) or [(0, {"text": ""})])[-1][1]["text"]
        check(f"№{oA['number']}" in t and f"№{oV['number']}" in t and f"№{oB['number']}" not in t and "Мира" in t,
              "«Мои заказы» Анны: заказы её адреса с адресом, без Ленина")
        sent.clear()
        await bot.handle(cq("a", f"c:o:{oV['id']}"))
        card = [p for _, p in last_to(7002) if "№" in p.get("text", "")]
        check(card and "c:oc?" not in str(card[-1].get("reply_markup")), "карточка заказа Веры видна Анне, но без «Отменить»")
        sent.clear()
        await bot.handle(cq("a", f"c:o:{oB['id']}"))
        check(any(m == "answerCallbackQuery" and "не найден" in (p.get("text") or "") for m, p in sent), "заказ Ленина Анне — «не найден»")

        # сообщение с сайта: у менеджера видна ветка, ответ реплаем — туда же
        sent.clear()
        async with SessionLocal() as db:
            mb = OrderMessage(tenant_id=tid, customer_id=ids["b"], order_id=oB["id"], org_id=org["id"], author="customer", text="С сайта")
            mc = OrderMessage(tenant_id=tid, customer_id=ids["a"], org_id=org["id"], author="customer", text="В общий с сайта")
            db.add_all([mb, mc])
            await db.commit()
            await ns.notify_order(db, oB["id"], f"chat:{mb.id}")
            await ns.notify_chat(db, mc.id)
        tm = last_to(MGR)
        hb = [(i, p) for i, p in tm if "С сайта" in p["text"]]
        hc = [(i, p) for i, p in tm if "В общий с сайта" in p["text"]]
        check(hb and f"ИП Петров · №{oB['number']}" in hb[0][1]["text"] and "Ленина" in hb[0][1]["text"], "ветка заказа с сайта подписана у менеджера")
        check(hb and await r.get(bot.reply_key("client", MGR, hb[0][0])) == f"7003|o{oB['id']}", "реплай на неё — в ветку Бориса")
        check(hc and "ИП Петров · общий чат" in hc[0][1]["text"] and await r.get(bot.reply_key("client", MGR, hc[0][0])) == "7002|c",
              "общий чат ИП подписан, реплай — в общий чат")
        queued.clear()
        await bot.handle(upd(MGR, "Ответ в общий", reply_to=hc[0][0] if hc else 1))
        oc = [m for m in await msgs(author="staff") if m.text == "Ответ в общий"]
        check(oc and oc[0].order_id is None and oc[0].org_id == org["id"] and ("notify_chat", oc[0].id) in queued,
              "ответ менеджера — в общий чат ИП, всем людям ИП")

        # MAX: «Завершить все сеансы» из уведомления о входе (c:outall) — та же логика, что в Telegram
        from app.notify import maxbot
        async with SessionLocal() as db:
            mc_ = Customer(tenant_id=tid, name="Клиент MAX")
            db.add(mc_)
            await db.flush()
            db.add(AuthIdentity(tenant_id=tid, customer_id=mc_.id, provider="max", provider_uid="9901", data={},
                                verified_at=func.now()))
            for _ in range(2):
                db.add(Session(token_hash=token_hash(new_token()), tenant_id=tid, subject_type="customer",
                               subject_id=mc_.id, expires_at=expires_in(days=1)))
            await db.commit()
            mxid = mc_.id
        sent.clear()
        await maxbot.handle({"update_type": "message_callback",
                             "callback": {"callback_id": f"cb-{uuid.uuid4().hex}", "user": {"user_id": 9901}, "payload": "c:outall"},
                             "message": {"body": {"mid": "mid.alert"}}})
        tg.current_bot.set("client")
        async with SessionLocal() as db:
            left = (await db.execute(select(func.count()).where(Session.subject_type == "customer", Session.subject_id == mxid))).scalar()
        check(left == 0 and any(m == "answerCallbackQuery" and "Завершено сеансов: 2" in (p.get("text") or "") for m, p in sent),
              f"MAX: «Завершить все сеансы» закрыл сеансы аккаунта ({left} осталось)")

        # обычный клиент — как раньше
        sent.clear()
        await bot.handle(upd("r", "/manager"))
        await bot.handle(upd("r", "Обычный вопрос"))
        rm = [m for m in await msgs(customer_id=ids["r"]) if m.text == "Обычный вопрос"]
        check(rm and rm[0].org_id is None and rm[0].order_id == oR["id"], "обычный клиент: в свой диалог с меткой заказа")
        hr = [p for _, p in last_to(7101) if "Обычный вопрос" in p["text"]]
        check(hr and "🏢" not in hr[0]["text"] and not any("Куда отправить" in p.get("text", "") for _, p in last_to(7005)),
              "обычному клиенту — без вопроса о ветке и без подписи ИП")
    finally:
        settings.default_tenant = real_default
        bot.try_enqueue = real_enqueue
        await clear(*(p[1] for p in PEOPLE.values()))
        async with SessionLocal() as db:  # дальше шаг 9 проверяет диалог обычного клиента с нуля
            await db.execute(delete(OrderMessage).where(OrderMessage.customer_id == ids["r"]))
            await db.commit()


async def main(path):
    tid, ids, toks = await setup()
    try:
        adm = client()
        adm.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "own@example.com")
        mgr = client()
        mgr.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "mgr@example.com")
        mgr2 = client()
        mgr2.headers["Authorization"] = "Bearer " + await staff_token(SLUG, "mgr2@example.com")
        O, A, B, ALL, R, X = (client(toks[k]) for k in ("owner", "a", "b", "all", "r", "x"))
        guest = client()
        mgr_id = next(s["id"] for s in adm.get("/admin/team").json()["staff"] if s["name"] == "Менеджер Ольга")

        print("0. Прайс")
        r = adm.post("/admin/prices/upload", files={"file": ("price.xls", open(path, "rb").read(), "application/octet-stream")})
        v = wait_ready(adm, r.json()["id"])
        adm.post(f"/admin/prices/{v['id']}/publish").raise_for_status()
        p1 = guest.get("/catalog/products", params={"limit": 3, "sort": "price_desc"}).json()["items"][0]
        items = [{"product_id": p1["id"], "qty": 1}]
        check(bool(p1), "каталог опубликован")

        print("1. Владелец создаёт ИП, менеджер и скидка")
        r = O.post("/me/org", json={"name": "ИП Петров", "inn": "770000000000"})
        check(r.status_code == 201 and r.json()["org"]["me"]["owner"], f"ИП создана ({r.status_code})")
        check(O.post("/me/org", json={"name": "Второе ИП"}).status_code == 409, "второе ИП тому же аккаунту — 409")
        check(O.get("/me").json()["org"]["role"] == "owner", "/me показывает роль в ИП")
        check(mgr.put(f"/admin/customers/{ids['owner']}/manager", json={"manager_id": mgr_id}).status_code in (403, 404),
              "менеджер не может сам закрепить чужого клиента")
        check(adm.put(f"/admin/customers/{ids['owner']}/manager", json={"manager_id": mgr_id}).status_code == 200, "владелец ИП закреплён за менеджером")
        check(adm.patch(f"/admin/customers/{ids['owner']}", json={"discount_pct": 10}).status_code == 200, "скидка ИП 10% (у владельца)")
        P1 = O.post("/me/points", json={"title": "Магазин на Мира", "address": "ул. Мира 1", "contact_name": "Анна"}).json()
        P2 = O.post("/me/points", json={"title": "Магазин на Ленина", "address": "ул. Ленина 5"}).json()
        check(P1.get("id") and P2.get("id"), "у ИП два адреса")
        RP = R.post("/me/points", json={"title": "Свой", "address": "ул. Чужая 9"}).json()

        print("2. Приглашения")
        bad = O.post("/me/org/invites", json={"point_ids": [RP["id"]]})
        check(bad.status_code == 422, "чужой адрес в приглашении → 422")
        check(O.post("/me/org/invites", json={"point_ids": []}).status_code == 422, "приглашение без адресов → 422")
        check(A.post("/me/org/invites", json={"all_points": True}).status_code == 404, "без ИП приглашать нельзя")
        inv = {}
        for k, body in (("a", {"label": "Анна", "point_ids": [P1["id"]]}), ("b", {"label": "Борис", "point_ids": [P2["id"]]}),
                        ("all", {"label": "Вера", "all_points": True}), ("spare", {"point_ids": [P1["id"]]}),
                        ("revoked", {"point_ids": [P1["id"]]})):
            r = O.post("/me/org/invites", json=body)
            check(r.status_code == 201, f"приглашение «{k}» ({r.status_code})")
            url = r.json()["url"]
            inv[k] = url.split("#", 1)[1]
            inv[k + "_id"] = r.json()["id"]
        check("/org-invite#" in url and inv["a"] not in url.split("#")[0], "токен — во фрагменте ссылки, не в пути")
        async with SessionLocal() as db:
            from app.models import CustomerOrgInvite

            raw = (await db.execute(select(func.count()).where(CustomerOrgInvite.token_hash == inv["a"]))).scalar()
        check(raw == 0, "в БД хранится хеш, не токен")
        pv = guest.post("/org-invite/preview", json={"token": inv["a"]}).json()
        check(pv.get("org") == "ИП Петров" and [p["id"] for p in pv["points"]] == [P1["id"]], "превью приглашения: ИП и адрес")
        check(guest.post("/org-invite/accept", json={"token": inv["a"]}).status_code == 401, "принять без входа нельзя")
        r = A.post("/org-invite/accept", json={"token": inv["a"]})
        check(r.status_code == 200 and r.json()["org"]["me"]["point_ids"] == [P1["id"]], f"Анна вступила на адрес Мира ({r.status_code})")
        check(B.post("/org-invite/accept", json={"token": inv["a"]}).status_code == 410, "приглашение одноразовое")
        check(B.post("/org-invite/accept", json={"token": inv["b"]}).status_code == 200, "Борис — на адрес Ленина")
        check(ALL.post("/org-invite/accept", json={"token": inv["all"]}).status_code == 200, "Вера — на все адреса")
        check(A.post("/org-invite/accept", json={"token": inv["spare"]}).status_code == 409, "второе ИП тому же аккаунту — 409")
        check(O.post("/org-invite/accept", json={"token": inv["spare"]}).status_code == 409, "владелец не вступает повторно")
        O.delete(f"/me/org/invites/{inv['revoked_id']}")
        check(X.post("/org-invite/accept", json={"token": inv["revoked"]}).status_code == 410, "отозванное приглашение не работает")
        check(X.post("/org-invite/accept", json={"token": "x" * 40}).status_code == 404, "выдуманный токен → 404")
        check(A.delete(f"/me/org/invites/{inv['spare_id']}").status_code == 403, "участник не отзывает приглашения")
        org = O.get("/me/org").json()["org"]
        check(len(org["members"]) == 4 and any(i["id"] == inv["spare_id"] for i in org["invites"]),
              f"владелец видит 4 человек и неиспользованное приглашение ({len(org['members'])})")
        a_me = A.get("/me/org").json()["org"]
        check("members" not in a_me and [p["id"] for p in a_me["points"]] == [P1["id"]], "человек на адресе видит свои адреса, не состав")
        async with SessionLocal() as db:
            mids = {c.id: c.manager_id for c in (await db.execute(select(Customer).where(Customer.id.in_(list(ids.values()))))).scalars()}
        check(mids[ids["a"]] == mgr_id and mids[ids["all"]] == mgr_id, "люди ИП закреплены за менеджером ИП")
        check(A.get("/me").json()["discount_pct"] == 10, "скидка ИП видна участнику")

        print("3. Адреса участника")
        pts = A.get("/me/points").json()["items"]
        check([p["id"] for p in pts] == [P1["id"]], "Анна видит только адрес Мира")
        check(len(ALL.get("/me/points").json()["items"]) == 2, "«все адреса» видит оба")
        check(A.post("/me/points", json={"address": "ул. Новая 1"}).status_code == 403, "участник не добавляет адреса ИП")
        check(A.put(f"/me/points/{P1['id']}", json={"address": "взлом"}).status_code == 403, "участник не меняет адрес ИП")
        check(A.delete(f"/me/points/{P2['id']}").status_code == 403, "участник не удаляет адрес ИП")
        check(X.put(f"/me/points/{P1['id']}", json={"address": "взлом"}).status_code == 404, "посторонний — 404")

        print("4. Заказы на адреса")

        def order(c, delivery, **kw):
            q = guest.post("/cart/quote", json={"items": items}).json()
            body = {"items": items, "name": "Имя", "phone": "+79990001122", "idempotency_key": uuid.uuid4().hex,
                    "expected_total": q["total"], **kw}
            if delivery is not None:
                body["delivery"] = delivery
            return c.post("/orders", json=body)
        check(order(A, None).status_code == 422, "участник без адреса — 422")
        check(order(A, {"type": "internal", "address": "ул. Левая 1"}).status_code == 422, "свободный адрес участнику нельзя")
        check(order(A, {"type": "internal", "point_id": P2["id"]}).status_code == 404, "чужой адрес ИП — 404")
        check(order(A, {"type": "internal", "point_id": RP["id"]}).status_code == 404, "адрес другого клиента — 404")
        rA = order(A, {"type": "internal", "point_id": P1["id"]})
        oA = rA.json()
        check(rA.status_code == 201 and oA.get("point_id") == P1["id"] and oA.get("org_id") == org["id"],
              f"заказ Анны на Мира ({rA.status_code} {rA.text[:150]})")
        check(oA["discount_pct"] == 10, "скидка ИП применена к заказу участника")
        oB = order(B, {"type": "pickup", "point_id": P2["id"]}).json()
        check(oB.get("point_id") == P2["id"] and oB["delivery"]["type"] == "pickup", "самовывоз Бориса для Ленина")
        oV = order(ALL, {"type": "internal", "point_id": P1["id"]}).json()
        oO = order(O, {"type": "internal", "point_id": P2["id"]}).json()
        oR = order(R, None).json()
        check(oR.get("id") and "org_id" not in oR, "обычный клиент оформляет как раньше (без доставки)")
        d = mgr.get(f"/admin/orders/{oA['id']}").json()
        check(d.get("manager_id") == mgr_id and d["org"]["name"] == "ИП Петров" and d["org"]["point"]["id"] == P1["id"]
              and d["org"]["person"]["id"] == ids["a"], "менеджер ИП видит заказ: ИП, адрес, человек")
        check(mgr2.get(f"/admin/orders/{oA['id']}").status_code == 404, "чужой менеджер заказ ИП не видит")
        check(len(mgr.get(f"/admin/customers/{ids['a']}/points").json()["items"]) == 2, "менеджеру в карточке человека — все адреса ИП")
        r = mgr.put(f"/admin/orders/{oV['id']}/delivery", json={"type": "internal", "point_id": P2["id"]})
        check(r.status_code == 200 and r.json()["org"]["point"]["id"] == P2["id"], "менеджер перенёс заказ Веры на адрес Ленина")
        r = mgr.put(f"/admin/orders/{oV['id']}/delivery", json={"type": "internal", "point_id": RP["id"]})
        check(r.status_code == 404, "адрес не из ИП в заказ ИП не поставить")
        mgr.put(f"/admin/orders/{oV['id']}/delivery", json={"type": "internal", "point_id": P1["id"]})

        print("5. Видимость и IDOR")
        seen = lambda c: sorted(o["id"] for o in c.get("/orders").json()["items"])  # noqa: E731
        check(seen(A) == sorted([oA["id"], oV["id"]]), "Анна: заказы своего адреса (свой и Веры на Мира)")
        check(seen(B) == sorted([oB["id"], oO["id"]]), "Борис: заказы Ленина")
        check(seen(O) == sorted([oA["id"], oB["id"], oV["id"], oO["id"]]), "владелец: все заказы ИП")
        check(seen(ALL) == seen(O), "«все адреса»: все заказы ИП")
        check(seen(R) == [oR["id"]], "обычный клиент: только свои")
        for path in (f"/orders/{oB['id']}", f"/orders/{oB['id']}/messages"):
            check(A.get(path).status_code == 404, f"Анна → {path}: 404")
        check(A.post(f"/orders/{oB['id']}/messages", json={"text": "взлом"}).status_code == 404, "в ветку чужого адреса не написать")
        check(A.post("/me/chat", json={"text": "взлом", "order_id": oB["id"]}).status_code == 404, "через общий чат — тоже 404")
        check(A.get("/me/chat", params={"thread": oB["id"]}).status_code == 404, "ветку чужого адреса не открыть")
        check(R.get(f"/orders/{oA['id']}").status_code == 404 and X.get(f"/orders/{oA['id']}").status_code == 404, "посторонние не видят заказ ИП")
        check(A.post(f"/orders/{oV['id']}/cancel").status_code == 403, "Анна видит заказ Веры, но не отменяет его")
        check(A.post(f"/orders/{oA['id']}/repeat").status_code == 200, "повтор своего заказа")
        check(A.post(f"/orders/{oB['id']}/photos", files={"file": ("a.jpg", b"x", "image/jpeg")}).status_code == 404, "фото в чужую ветку — 404")

        print("6. Ветки, общий чат и непрочитанное у каждого своё")
        from app.core.deps import get_redis

        ps = get_redis().pubsub()
        await ps.subscribe(f"ev:c:{ids['owner']}", f"ev:c:{ids['b']}", f"ev:c:{ids['all']}")
        await ps.get_message(timeout=1)
        r = mgr.post(f"/admin/chats/{ids['a']}/messages", json={"text": "По заказу Мира", "order_id": oA["id"]})
        check(r.status_code == 201 and r.json()["order_id"] == oA["id"], "менеджер пишет в ветку заказа Анны")
        got = set()
        for _ in range(20):
            m = await ps.get_message(ignore_subscribe_messages=True, timeout=0.3)
            if m and m.get("type") == "message" and '"kind": "message"' in str(m["data"]):  # не фоновые события воркера
                got.add(m["channel"].decode() if isinstance(m["channel"], bytes) else m["channel"])
        await ps.aclose()
        check(got == {f"ev:c:{ids['owner']}", f"ev:c:{ids['all']}"}, f"событие ветки — владельцу и «всем адресам», не Борису ({got})")
        un = {k: c.get("/me/chat/unread").json()["unread"] for k, c in (("a", A), ("b", B), ("o", O), ("all", ALL))}
        check(un == {"a": 1, "b": 0, "o": 1, "all": 1}, f"непрочитано: автор, владелец, «все адреса»; Борису — нет ({un})")
        th = A.get("/me/chat", params={"thread": oA["id"]}).json()
        check(any(m["text"] == "По заказу Мира" for m in th["items"]) and th["org"]["name"] == "ИП Петров", "Анна открыла ветку")
        check(A.get("/me/chat/unread").json()["unread"] == 0 and O.get("/me/chat/unread").json()["unread"] == 1,
              "Анна прочитала — у владельца по-прежнему непрочитано")
        mgr.post(f"/admin/chats/{ids['owner']}/messages", json={"text": "Всем точкам: завтра без доставки"})
        check(B.get("/me/chat/unread").json()["unread"] == 1, "сообщение в общий чат ИП дошло до Бориса")
        cm = A.get("/me/chat").json()
        check([m["text"] for m in cm["items"]] == ["Всем точкам: завтра без доставки"], "общий чат Анны: без веток")
        thr = {t["id"]: t for t in cm["org"]["threads"]}
        check(set(thr) == {oA["id"], oV["id"]}, "в навигации Анны — ветки её адреса")
        r = A.post("/me/chat", json={"text": "Анна в общий чат"})
        check(r.status_code == 201 and r.json()["order_id"] is None and r.json()["who"] == "Анна Мира", "Анна пишет в общий чат (подпись автора)")
        r = B.post(f"/orders/{oB['id']}/messages", json={"text": "Борис по своему заказу"})
        check(r.status_code == 201, "Борис пишет в ветку своего заказа")
        check(not any(m["text"] == "Борис по своему заказу" for m in A.get("/me/chat").json()["items"]), "ветка Бориса не видна Анне")
        lst = mgr.get("/admin/chats").json()["items"]
        rows = [x for x in lst if x["org"]]
        check(len(rows) == 1 and rows[0]["customer"]["id"] == ids["owner"] and rows[0]["unread"] == 2,
              f"у менеджера одна запись ИП с суммарным непрочитанным ({[(x['org'], x['unread']) for x in rows]})")
        check(not any(x["customer"]["id"] in (ids["a"], ids["b"], ids["all"]) for x in lst), "люди ИП не дублируются в списке")
        check(any(x["customer"]["id"] == ids["r"] and x["org"] is None for x in adm.get("/admin/chats").json()["items"]),
              "обычный клиент — своей строкой (у старшего)")
        check(any(x["org"] for x in mgr.get("/admin/chats", params={"q": "Борис"}).json()["items"]), "поиск по имени человека находит ИП")
        conv = mgr.get(f"/admin/chats/{ids['b']}").json()
        check(conv["org"] and conv["org"]["id"] == org["id"] and len(conv["org"]["threads"]) == 4, "из чата человека — вся ИП, 4 ветки")
        tb = next(t for t in conv["org"]["threads"] if t["id"] == oB["id"])
        check(tb["unread"] == 1 and tb["point"]["id"] == P2["id"] and tb["person"] == "Борис Ленина", "ветка: адрес, человек, непрочитанное")
        check(conv["org"]["common"]["unread"] == 1, "в общем чате ИП одно непрочитанное (Анна)")
        bm = mgr.get(f"/admin/chats/{ids['owner']}/messages", params={"thread": oB["id"]}).json()["items"]
        check([m["text"] for m in bm] == ["Борис по своему заказу"] and bm[0]["who"] == "Борис Ленина", "менеджер читает ветку Бориса")
        check(mgr.get(f"/admin/chats/{ids['owner']}/messages", params={"thread": oR["id"]}).status_code == 404, "ветка заказа не из ИП — 404")
        check(mgr2.get(f"/admin/chats/{ids['owner']}").status_code == 404, "чужой менеджер чат ИП не видит")
        check(mgr.get("/admin/chats/unread").json()["unread"] >= 1, "счётчик диалогов с непрочитанным")

        print("7. Переключатель «в общем чате»")
        check(A.patch(f"/orders/{oA['id']}/chat", json={"in_common": True}).status_code == 403, "человек на адресе не переключает")
        check(mgr.patch(f"/admin/chats/orders/{oB['id']}/mode", json={"in_common": True}).json()["chat_in_common"], "менеджер включил для ветки Бориса")
        check(any(m["text"] == "Борис по своему заказу" for m in A.get("/me/chat").json()["items"]), "сообщения ветки видны в общем чате")
        check(A.get(f"/orders/{oB['id']}").status_code == 404, "но сам заказ другого адреса по-прежнему закрыт")
        check(O.patch(f"/orders/{oB['id']}/chat", json={"in_common": False}).status_code == 200, "владелец выключил")
        check(not any(m["text"] == "Борис по своему заказу" for m in A.get("/me/chat").json()["items"]), "ветка снова отдельно")
        check(adm.patch(f"/admin/chats/orders/{oR['id']}/mode", json={"in_common": True}).status_code == 422, "у обычного клиента веток нет")

        print("8. Уведомления: кому и без дублей")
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
            ida = (await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == ids["all"]))).scalar_one()
            ida.data = {**ida.data, "notify": {"chat": False}}  # Вера выключила «Сообщения менеджера»
            mgr_row = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tid, StaffUser.email == "mgr@example.com"))).scalar_one()
            m1 = OrderMessage(tenant_id=tid, customer_id=ids["a"], order_id=oA["id"], org_id=org["id"], author="staff",
                              staff_user_id=mgr_row.id, text="ветка")
            m2 = OrderMessage(tenant_id=tid, customer_id=ids["owner"], org_id=org["id"], author="staff",
                              staff_user_id=mgr_row.id, text="общий")
            db.add_all([m1, m2])
            await db.commit()
            m1id, m2id = m1.id, m2.id
        async with SessionLocal() as db:
            await ns.notify_order(db, oA["id"], f"chat:{m1id}")
        async with SessionLocal() as db:
            await ns.notify_order(db, oA["id"], f"chat:{m1id}")  # повтор задачи
        to = sorted(p["chat_id"] for m, p in sent if m == "sendMessage")
        check(to == ["7001", "7002"], f"ветка: автору и владельцу (Вера выключила), Борису нет, без дублей ({to})")
        sent.clear()
        async with SessionLocal() as db:
            await ns.notify_chat(db, m2id)
        to = sorted(p["chat_id"] for m, p in sent if m == "sendMessage")
        check(to == ["7001", "7002", "7003"], f"общий чат: всем людям ИП, кроме выключивших ({to})")

        # Смена статуса по заказу Анны (адрес Мира) — автору, владельцу и «всем адресам»; Борису (Ленина) — нет
        from app.models import OrderStatusHistory

        sent.clear()
        async with SessionLocal() as db:
            db.add(OrderStatusHistory(order_id=oA["id"], from_status="new", to_status="accepted",
                                      staff_user_id=mgr_row.id, source="admin"))
            await db.commit()
            await ns.notify_order(db, oA["id"], "status")
        async with SessionLocal() as db:
            await ns.notify_order(db, oA["id"], "status")  # повтор задачи
        to = sorted(p["chat_id"] for m, p in sent if m == "sendMessage")
        check(to == ["7001", "7002", "7004"], f"статус: автор, владелец, «все адреса»; Борису нет, без дублей ({to})")

        # Претензия по заказу Анны — тем же получателям, Борису (другой адрес) — нет
        sent.clear()
        async with SessionLocal() as db:
            m3 = OrderMessage(tenant_id=tid, customer_id=ids["a"], order_id=oA["id"], org_id=org["id"],
                              author="customer", text="⚠️ Претензия: цветы", kind="claim")
            db.add(m3)
            await db.commit()
            await ns.notify_order(db, oA["id"], f"claim:{m3.id}")
        async with SessionLocal() as db:
            await ns.notify_order(db, oA["id"], f"claim:{m3.id}")  # повтор задачи
        to = sorted(p["chat_id"] for m, p in sent if m == "sendMessage")
        check(to == ["7001", "7002", "7004"], f"претензия: автор, владелец, «все адреса»; Борису нет, без дублей ({to})")

        await bots_threads(tid, ids, org, oA, oB, oV, oR, sent)
        settings.telegram_bot_token = ""
        integrations.invalidate()

        print("9. Обычный клиент — как раньше")
        r = R.post("/me/chat", json={"text": "Здравствуйте"})
        check(r.status_code == 201 and r.json()["order_id"] == oR["id"], "единственный активный заказ подставлен меткой")
        rc = R.get("/me/chat").json()
        check("org" not in rc and len(rc["items"]) == 1, "диалог обычного клиента без ИП")
        conv = adm.get(f"/admin/chats/{ids['r']}").json()
        check(conv["org"] is None and conv["default_order"] == oR["id"], "карточка диалога обычного клиента")
        check(mgr.get(f"/admin/chats/{ids['r']}").status_code == 404, "незакреплённый клиент менеджеру не виден")
        adm.post(f"/admin/chats/{ids['r']}/messages", json={"text": "Добрый день"})
        check(R.get("/me/chat/unread").json()["unread"] == 1, "ответ менеджера — непрочитан у клиента")
        rm = adm.get(f"/admin/chats/{ids['r']}/messages").json()["items"]
        check([m["text"] for m in rm] == ["Здравствуйте", "Добрый день"], "менеджер видит диалог целиком")

        print("10. CRM: состав ИП — только просмотр; адреса и отзыв участника")
        cd = mgr.get(f"/admin/customers/{ids['a']}").json()
        check(cd["org"] and cd["org"]["name"] == "ИП Петров" and len(cd["org"]["members"]) == 4, "карточка клиента показывает ИП и людей")
        r = O.put(f"/me/org/members/{next(m['id'] for m in org['members'] if m['customer_id'] == ids['a'])}",
                  json={"point_ids": [P1["id"], P2["id"]]})
        check(r.status_code == 200, "владелец добавил Анне адрес Ленина")
        check(A.get(f"/orders/{oB['id']}").status_code == 200, "теперь Анна видит заказы Ленина")
        check(O.put(f"/me/org/members/{next(m['id'] for m in org['members'] if m['customer_id'] == ids['a'])}",
                    json={"point_ids": [RP["id"]]}).status_code == 422, "чужой адрес участнику не назначить")
        check(A.put(f"/me/org/members/{next(m['id'] for m in org['members'] if m['customer_id'] == ids['b'])}",
                    json={"all_points": True}).status_code == 403, "участник не меняет чужие адреса")
        bid = next(m["id"] for m in org["members"] if m["customer_id"] == ids["b"])
        check(O.delete(f"/me/org/members/{bid}").status_code == 200, "владелец убрал Бориса")
        check(B.get("/me/chat").json().get("org") is None, "у Бориса больше нет чатов ИП")
        check(B.get(f"/orders/{oO['id']}").status_code == 404, "заказы чужих людей ИП ему закрыты")
        check(B.get(f"/orders/{oB['id']}").status_code == 200, "свой заказ остался виден")
        check(seen(O).count(oB["id"]) == 1, "заказ Бориса остался в ИП у владельца")
        check(O.post("/me/org/leave").status_code == 422, "владелец не выходит из своей ИП")
        check(A.post("/me/org/leave").status_code == 200 and A.get("/me").json()["org"] is None, "Анна вышла из ИП")
        check(mgr.post(f"/admin/customers/{ids['x']}/org", json={"name": "ИП Пост"}).status_code == 404, "чужого клиента — нельзя")
        r = adm.post(f"/admin/customers/{ids['x']}/org", json={"name": "ИП Пост"})
        check(r.status_code == 201 and X.get("/me").json()["org"]["owner"], "менеджер сделал клиента владельцем ИП")

        print("11. Объединение аккаунтов не теряет ИП")
        from app.auth.service import merge_customers
        from app.models import CustomerOrg, CustomerOrgMember
        async with SessionLocal() as db:
            k = Customer(tenant_id=tid, name="Новый вход владельца")
            db.add(k)
            await db.flush()
            await merge_customers(db, k, await db.get(Customer, ids["owner"]))
            await db.commit()
            own = (await db.execute(select(CustomerOrg).where(CustomerOrg.id == org["id"]))).scalar_one_or_none()
            mem = (await db.execute(select(CustomerOrgMember).where(CustomerOrgMember.customer_id == k.id))).scalar_one_or_none()
            check(own is not None and own.owner_customer_id == k.id and mem and mem.role == "owner",
                  "владелец объединён с новым входом — ИП и роль на месте")
            from app.models import CustomerPoint
            pcount = (await db.execute(select(func.count()).where(CustomerPoint.org_id == org["id"],
                                                                 CustomerPoint.customer_id == k.id))).scalar()
            check(pcount == 2, "адреса ИП переехали на оставшийся аккаунт")

        print("12. Передача владения")
        check(R.post("/me/org", json={"name": "ИП Романова", "inn": "7711"}).status_code == 201, "Романова создала ИП")
        inv_a = R.post("/me/org/invites", json={"label": "Анна", "all_points": True}).json()
        inv_b = R.post("/me/org/invites", json={"label": "Борис", "point_ids": [RP["id"]]}).json()
        check(A.post("/org-invite/accept", json={"token": inv_a["url"].split("#", 1)[1]}).status_code == 200, "Анна вступила (все адреса)")
        check(B.post("/org-invite/accept", json={"token": inv_b["url"].split("#", 1)[1]}).status_code == 200, "Борис вступил на адрес")
        mem = R.get("/me/org").json()["org"]["members"]
        mids = {m["customer_id"]: m["id"] for m in mem}
        a_mid, b_mid, r_mid = mids[ids["a"]], mids[ids["b"]], mids[ids["r"]]
        check(A.post("/me/org/transfer", json={"member_id": b_mid}).status_code == 403, "участник не передаёт владение")
        check(B.post("/me/org/transfer", json={"member_id": a_mid}).status_code == 403, "не владелец — 403")
        check(R.post("/me/org/transfer", json={"member_id": 999999}).status_code == 404, "чужой участник — 404")
        check(R.post("/me/org/transfer", json={"member_id": a_mid}).status_code == 200, "владелец передал владение Анне")
        check(A.get("/me").json()["org"]["role"] == "owner", "Анна — владелец")
        check(A.get("/me/org").json()["org"]["me"]["all_points"], "новый владелец видит все адреса")
        r_me = R.get("/me/org").json()["org"]["me"]
        check(r_me["role"] == "member" and r_me["all_points"], "прежний владелец — участник на всех адресах")
        check(oR["id"] in [o["id"] for o in A.get("/orders").json()["items"]], "новый владелец видит заказы ИП")
        check(any(m["text"] == "Владелец ИП теперь — Анна Мира" for m in A.get("/me/chat").json()["items"]),
              "системное сообщение о новом владельце в общем чате")
        check(adm.post(f"/admin/customers/{ids['a']}/org/transfer", json={"member_id": r_mid}).status_code == 200,
              "менеджер передал владение обратно Романовой")
        check(R.get("/me").json()["org"]["role"] == "owner", "Романова снова владелец")

        print("13. Роспуск ИП")
        check(R.request("DELETE", "/me/org", json={"confirm_name": "Опечатка"}).status_code == 422, "неверное название — 422")
        check(R.request("DELETE", "/me/org", json={"confirm_name": "ИП Романова"}).status_code == 409, "есть открытый заказ — 409")
        check(R.post(f"/orders/{oR['id']}/cancel").status_code == 200, "открытый заказ закрыт")
        B.post("/me/chat", json={"text": "Борис пишет в общий чат"})
        check(R.request("DELETE", "/me/org", json={"confirm_name": "ИП Романова"}).status_code == 200, "ИП распущена")
        check(R.get("/me").json()["org"] is None and A.get("/me").json()["org"] is None and B.get("/me").json()["org"] is None,
              "участники стали обычными клиентами")
        check(oR["id"] in [o["id"] for o in R.get("/orders").json()["items"]], "заказ остался у автора")
        check(oR["id"] not in [o["id"] for o in A.get("/orders").json()["items"]], "чужой заказ больше не виден Анне")
        check(any(m["text"] == "Борис пишет в общий чат" for m in B.get("/me/chat").json()["items"]), "переписка осталась у автора")
        check(any(p["id"] == RP["id"] for p in R.get("/me/points").json()["items"]), "адрес остался у владельца")
        check(R.post("/me/org", json={"name": "ИП Романова 2"}).status_code == 201, "после роспуска ИП можно создать заново")
    finally:
        await teardown()
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    return ok


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main(sys.argv[1])) else 1)
