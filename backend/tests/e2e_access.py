"""Права ролей, одобрение регистраций, подтверждение email, настройки SMTP.

Запросы идут в приложение внутри процесса (ASGI), очередь задач подменена — ни одно письмо
и ни одно сообщение Telegram никуда не отправляется. Отдельный тестовый магазин, удаляется в конце.

docker compose exec -T api python -m tests.e2e_access /tmp/price.xls
"""
import asyncio
import sys
import uuid

import httpx
from sqlalchemy import delete, select

import app.core.queue as queue
from app.core.db import SessionLocal
from app.core.deps import get_redis
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.main import app
from app.models import Customer, EmailToken, Product, PriceItem, PriceVersion, Session, StaffUser, Tenant
from app.orders import team
from tests.staff_session import staff_token

SLUG = "e2e-access"
ok = True
jobs: list[tuple] = []


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def fake_enqueue(fn, *args, **kw):
    jobs.append((fn, *args))


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(EmailToken).where(EmailToken.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def setup():
    """Магазин с одним товаром в опубликованном прайсе (копия позиции из основного магазина не нужна —
    создаём минимальную версию прайса вручную)."""
    await teardown()
    async with SessionLocal() as db:
        t = Tenant(slug=SLUG, name="E2E", title="Тест доступа", settings={})
        db.add(t)
        await db.flush()
        v = PriceVersion(tenant_id=t.id, status="published", file_name="t.xls", file_sha256=uuid.uuid4().hex * 2 if False else uuid.uuid4().hex + uuid.uuid4().hex, stats={})
        db.add(v)
        await db.flush()
        p = Product(tenant_id=t.id, title="Роза Тест 60 см", kind="Роза", search_text="роза тест 60")
        db.add(p)
        await db.flush()
        db.add(PriceItem(version_id=v.id, product_id=p.id, raw_name="Роза Тест 60", price_per_stem=100, price_per_pack=1000, pack_qty=10,
                         price_unit="pack", is_new=False))
        t.current_price_version_id = v.id
        ids = {}
        for email, role in (("dev@a.local", "developer"), ("own@a.local", "owner"), ("sen@a.local", "admin"), ("mgr@a.local", "manager"),
                            ("buy@a.local", "purchasing")):
            s = StaffUser(tenant_id=t.id, email=email, password_hash=hash_password(uuid.uuid4().hex), role=role,
                          name=email.split("@")[0])
            db.add(s)
            await db.flush()
            ids[email] = s.id
        await db.commit()
        return t.id, ids, p.id


async def main():
    queue.enqueue = fake_enqueue
    # Письма в тесте только ставятся в подменённую очередь, но код отправляет их, лишь если почта настроена.
    # На стенде SMTP пустой — подставляем адрес-заглушку (только в этом процессе, соединений нет).
    from app.core import integrations
    from app.core.config import settings
    if not settings.smtp_host:
        settings.smtp_host = "smtp.e2e.invalid"
    integrations.invalidate()
    for k in await get_redis().keys("rl:*"):
        await get_redis().delete(k)
    tid, ids, pid = await setup()
    tok = {e: await staff_token(SLUG, e) for e in ids}
    H = lambda e: {"Authorization": f"Bearer {tok[e]}"}  # noqa: E731
    tr = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=tr, base_url="http://t/api", headers={"X-Tenant": SLUG}, timeout=30) as h:
        print("1. Права ролей: значения по умолчанию")
        me = (await h.get("/admin/auth/account", headers=H("mgr@a.local"))).json()
        check(set(me["perms"]) == {"orders", "items", "mailing"}, f"менеджер: {me['perms']}")
        me = (await h.get("/admin/auth/account", headers=H("dev@a.local"))).json()
        check({"dev", "orders", "staff", "warehouse", "catalog"} <= set(me["perms"]), f"разработчик: все права ({sorted(set(team.PERMS) - set(me['perms']))} выключены модулями)")
        check((await h.get("/admin/dev/permissions", headers=H("own@a.local"))).status_code == 403, "владелец права не настраивает")
        r = await h.get("/admin/dev/permissions", headers=H("dev@a.local"))
        check(r.status_code == 200 and len(r.json()["roles"]) == len(team.EDITABLE_ROLES), "разработчик видит матрицу прав")
        check((await h.get("/admin/supply", headers=H("mgr@a.local"))).status_code == 403, "менеджеру «Закупка» закрыта")
        check((await h.get("/admin/catalog/categories", headers=H("buy@a.local"))).status_code == 200, "закупке каталог открыт")
        check((await h.post("/admin/prices/upload", headers=H("mgr@a.local"), files={"file": ("x.xls", b"x")})).status_code == 403,
              "менеджер по умолчанию прайс не загружает")

        print("2. Права ролей: изменение")
        r = await h.put("/admin/dev/permissions", headers=H("dev@a.local"),
                        json={"roles": {"manager": ["orders", "items", "supply", "catalog"], "purchasing": ["supply", "items"]}})
        check(r.status_code == 200, "сохранено")
        check((await h.get("/admin/supply", headers=H("mgr@a.local"))).status_code == 200, "менеджеру открыли «Закупку»")
        check((await h.get("/admin/catalog/categories", headers=H("mgr@a.local"))).status_code == 200, "и каталог")
        check((await h.post("/admin/catalog/categories", headers=H("buy@a.local"), json={"name": "Х"})).status_code == 403,
              "у закупки каталог забрали")
        r = await h.put("/admin/dev/permissions", headers=H("dev@a.local"), json={"roles": {"admin": ["orders"]}})
        check((await h.get("/admin/staff", headers=H("sen@a.local"))).status_code in (200, 403), "список сотрудников (просмотр)")
        check((await h.post("/admin/staff/invites", headers=H("sen@a.local"), json={"role": "manager"})).status_code == 403,
              "старшему без права «Сотрудники» приглашать нельзя")
        check((await h.get("/admin/customers", headers=H("sen@a.local"))).json()["total"] == 0, "без «Заказы всех» — только свои клиенты")
        check((await h.put("/admin/dev/permissions", headers=H("dev@a.local"), json={"roles": {"developer": []}})).status_code == 422,
              "права разработчика не урезать")
        check((await h.put("/admin/dev/permissions", headers=H("dev@a.local"), json={"roles": {"manager": ["хак"]}})).status_code == 422,
              "неизвестное право отклонено")
        r = await h.delete("/admin/dev/permissions", headers=H("dev@a.local"))
        check(r.status_code == 200 and (await h.get("/admin/supply", headers=H("mgr@a.local"))).status_code == 403,
              "сброс к значениям по умолчанию")

        print("3. Одобрение регистраций")
        check((await h.put("/admin/dev/access", headers=H("own@a.local"), json={"email_verify": False, "approval": True})).status_code == 403,
              "владелец правила доступа не меняет")
        r = await h.put("/admin/dev/access", headers=H("dev@a.local"), json={"email_verify": False, "approval": True})
        check(r.status_code == 422, "в тестовом магазине нельзя (интеграции — только основной)")
        async with SessionLocal() as db:  # включаем напрямую: правила доступа у тестового магазина
            t = await db.get(Tenant, tid)
            t.settings = {**t.settings, "access": {"approval": True, "email_verify": False}}
            await db.commit()
        info = (await h.get("/public/info")).json()
        check(info["access"]["approval"] is True, "/public/info сообщает про одобрение")
        g = (await h.get("/catalog/products")).json()
        check(g["items"] and g["items"][0]["price_per_pack"] is None and g["items"][0]["price_hidden"] and g["prices"] is False,
              "гость видит каталог без цен")
        check((await h.get(f"/catalog/products/{pid}")).json()["price_per_stem"] is None, "и в карточке товара")
        check((await h.get("/catalog/facets")).json()["price"] is None, "и в фильтрах")
        check((await h.post("/cart/quote", json={"items": [{"product_id": pid, "qty": 1}]})).status_code == 403,
              "расчёт корзины закрыт")
        jobs.clear()
        r = await h.post("/auth/email/register", json={"email": "new-client@example.com", "password": "пароль-12345",
                                                       "name": "Новый Клиент"})
        check(r.status_code == 200 and r.json()["customer"]["access"] == "pending", "новый аккаунт ждёт одобрения")
        ctok, cid = r.json()["token"], r.json()["customer"]["id"]
        check(any(j[0] == "notify_access" and j[1] == cid and j[2] == "new" for j in jobs), "одобряющим уходит уведомление")
        C = {"Authorization": f"Bearer {ctok}"}
        g = (await h.get("/catalog/products", headers=C)).json()
        check(g["items"][0]["price_per_pack"] is None, "неодобренный не видит цен")
        r = await h.post("/orders", headers=C, json={"items": [{"product_id": pid, "qty": 1}], "name": "Н", "phone": "+79990000000",
                                                     "idempotency_key": uuid.uuid4().hex, "expected_total": 1000})
        check(r.status_code == 403 and r.json()["detail"]["code"] == "not_approved", "и не может заказать")
        lst = (await h.get("/admin/customers", headers=H("sen@a.local"), params={"access": "pending"})).json()
        check(lst["pending"] == 1 and lst["items"][0]["id"] == cid, "в админке фильтр «Ждут одобрения»")
        check((await h.post(f"/admin/customers/{cid}/access", headers=H("mgr@a.local"), json={"status": "approved"})).status_code == 403,
              "менеджер без права одобрять не может")
        lst = (await h.get("/admin/customers", headers=H("mgr@a.local"))).json()
        check(all(i["id"] != cid for i in lst["items"]), "менеджер без права не видит чужие регистрации")
        await h.put("/admin/dev/permissions", headers=H("dev@a.local"), json={"roles": {"manager": ["orders", "items", "approve"]}})
        lst = (await h.get("/admin/customers", headers=H("mgr@a.local"))).json()
        check(lst["pending"] == 1 and any(i["id"] == cid for i in lst["items"]), "менеджер с правом одобрять видит ожидающих")
        check((await h.get(f"/admin/customers/{cid}", headers=H("mgr@a.local"))).status_code == 200, "и открывает карточку")
        await h.delete("/admin/dev/permissions", headers=H("dev@a.local"))
        jobs.clear()
        r = await h.post(f"/admin/customers/{cid}/access", headers=H("sen@a.local"), json={"status": "approved"})
        check(r.status_code == 200 and r.json()["access"] == "approved" and r.json()["access_by"] == "sen", "старший одобрил")
        check(("notify_access", cid, "approved") in jobs, "клиенту уходит уведомление")
        await h.put("/admin/dev/permissions", headers=H("dev@a.local"), json={"roles": {"manager": ["orders", "items", "approve"]}})
        check((await h.get(f"/admin/customers/{cid}", headers=H("mgr@a.local"))).status_code in (403, 404),
              "одобренный чужой клиент менеджеру снова не виден")
        await h.delete("/admin/dev/permissions", headers=H("dev@a.local"))
        g = (await h.get("/catalog/products", headers=C)).json()
        check(g["items"][0]["price_per_pack"] == 1000.0 and g["prices"] is True, "после одобрения цены видны")
        check((await h.post("/cart/quote", headers=C, json={"items": [{"product_id": pid, "qty": 1}]})).status_code == 200,
              "и корзина считается")
        r = await h.post(f"/admin/customers/{cid}/access", headers=H("sen@a.local"), json={"status": "rejected"})
        check((await h.get(f"/catalog/products/{pid}", headers=C)).json()["price_per_stem"] is None, "отклонённый снова без цен")

        print("4. Подтверждение email")
        async with SessionLocal() as db:
            t = await db.get(Tenant, tid)
            t.settings = {**t.settings, "access": {"approval": False, "email_verify": True,
                                                   "email_verify_since": "2000-01-01T00:00:00+00:00"}}
            await db.commit()
        jobs.clear()
        DV = {"X-Device": "e2e-access-device-0001"}  # метка браузера: подтверждение в том же браузере — сразу вход
        r = await h.post("/auth/email/register", json={"email": "verify-me@example.com", "password": "пароль-12345"}, headers=DV)
        j = r.json()
        check(r.status_code == 200 and j.get("verify") and "token" not in j, "регистрация без входа — ждём подтверждения")
        check(any(x[0] == "send_email" and x[1] == "verify-me@example.com" for x in jobs), "письмо со ссылкой поставлено")
        r = await h.post("/auth/email/login", json={"email": "verify-me@example.com", "password": "пароль-12345"})
        check(r.status_code == 403 and r.json()["detail"]["code"] == "email_unverified", "войти до подтверждения нельзя")
        jobs.clear()
        await h.post("/auth/email/resend", json={"email": "verify-me@example.com"}, headers=DV)
        check(any(x[0] == "send_email" for x in jobs), "повторное письмо")
        link = next(x[3] for x in jobs if x[0] == "send_email")
        token = link.split("token=")[1].split()[0]
        r = await h.post("/auth/email/verify", json={"token": token}, headers={"X-Device": "e2e-access-other-0002"})
        check(r.status_code == 200 and r.json().get("status") == "confirm" and "token" not in r.json(),
              "ссылку открыли в другом браузере — сначала вопрос «это вы регистрировались?»")
        r = await h.post("/auth/email/verify", json={"token": token}, headers=DV)
        check(r.status_code == 200 and r.json()["token"], "переход по ссылке — вход выполнен")
        r = await h.post("/auth/email/login", json={"email": "verify-me@example.com", "password": "пароль-12345"})
        check(r.status_code == 200, "после подтверждения вход по паролю работает")
        prov = (await h.get("/auth/providers")).json()
        check(prov["email_verification"] is True, "фронтенд знает про подтверждение")

        print("5. SMTP (только разработчик)")
        check((await h.get("/admin/dev/smtp", headers=H("own@a.local"))).status_code == 403, "владельцу закрыто")
        s = (await h.get("/admin/dev/smtp", headers=H("dev@a.local"))).json()
        check("password" not in s and "presets" in s and s["active"]["host"], "статус без пароля, с пресетами")
        r = await h.put("/admin/dev/smtp", headers=H("dev@a.local"), json={"mode": "external", "host": "smtp.example.test",
                                                                    "port": 465, "security": "ssl", "user": "u", "password": "x"})
        check(r.status_code == 422, "в тестовом магазине не сохраняется")
        check((await h.put("/admin/dev/smtp", headers=H("dev@a.local"), json={"mode": "external", "host": "bad host!"})).status_code == 422,
              "кривой адрес сервера отклонён")
        check((await h.post("/admin/dev/smtp/test", headers=H("dev@a.local"), json={})).status_code == 422,
              "письмо себе на служебный адрес не отправляется")
    await teardown()
    print("ИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
