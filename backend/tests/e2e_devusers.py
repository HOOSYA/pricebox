"""Раздел «Пользователи» (только разработчик): список, поиск, правка, способы входа, сессии, удаление.
Отдельный тестовый магазин, удаляется в конце.

docker compose exec -T api python -m tests.e2e_devusers
"""
import asyncio
import os
import sys
import uuid

import httpx
from sqlalchemy import delete, func, select

from app.core.db import SessionLocal
from app.core.deps import get_redis
from app.main import app
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.models import AuditLog, AuthIdentity, Customer, Session, StaffUser, Tenant
from tests.staff_session import staff_token

API = os.environ.get("E2E_API", "")
SLUG = "e2e-devusers"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def setup():
    await teardown()
    async with SessionLocal() as db:
        t = Tenant(slug=SLUG, name="E2E", title="Тест", settings={})
        db.add(t)
        await db.flush()
        c1 = Customer(tenant_id=t.id, name="Анна Клиент", phone="+79990001122")
        c2 = Customer(tenant_id=t.id, name="Борис Менеджер")
        db.add_all([c1, c2])
        await db.flush()
        db.add(AuthIdentity(tenant_id=t.id, customer_id=c1.id, provider="telegram", provider_uid="424242",
                            data={"username": "anna_flowers"}))
        db.add(AuthIdentity(tenant_id=t.id, customer_id=c1.id, provider="email", provider_uid="anna@ex.ru",
                            secret_hash=hash_password("старый-пароль-123")))
        ids = {}
        for email, role, cust in (("dev@d", "developer", None), ("own@d", "owner", None), ("sen@d", "admin", None),
                                  ("mgr@d", "manager", c2.id)):
            s = StaffUser(tenant_id=t.id, email=email, password_hash=hash_password(uuid.uuid4().hex), role=role,
                          name=email.split("@")[0], customer_id=cust)
            db.add(s)
            await db.flush()
            ids[email] = s.id
        tok = new_token()
        db.add(Session(token_hash=token_hash(tok), tenant_id=t.id, subject_type="customer", subject_id=c1.id,
                       expires_at=expires_in(days=1)))
        await db.commit()
        return t.id, ids, c1.id, c2.id, tok


async def main():
    for k in await get_redis().keys("rl:*"):
        await get_redis().delete(k)
    tid, ids, c1, c2, ctok = await setup()
    dev = await staff_token(SLUG, "dev@d")
    own = await staff_token(SLUG, "own@d")
    sen = await staff_token(SLUG, "sen@d")
    H = lambda t: {"X-Tenant": SLUG, "Authorization": f"Bearer {t}"}
    # Без E2E_API — приложение в этом же процессе (ASGI), живой сервер не нужен
    tr = httpx.ASGITransport(app=app) if not API else None
    async with httpx.AsyncClient(base_url=API or "http://t/api", transport=tr, timeout=30) as h:
        print("1. Доступ")
        check((await h.get("/admin/dev/users", headers=H(own))).status_code == 403, "владельцу раздел закрыт")
        check((await h.get("/admin/dev/users", headers=H(sen))).status_code == 403, "старшему менеджеру — тоже")
        r = (await h.get("/admin/dev/users", headers=H(dev)))
        check(r.status_code == 200, "разработчику открыт")
        j = r.json()
        check(j["counts"] == {"all": 5, "staff": 4, "clients": 1}, f"счётчики: все аккаунты и сотрудники ({j['counts']})")
        keys = {x["key"] for x in j["items"]}
        check({f"c:{c1}", f"c:{c2}", f"s:{ids['dev@d']}", f"s:{ids['own@d']}"} <= keys, "в списке клиенты и сотрудники без аккаунта")
        mgr_row = next(x for x in j["items"] if x["key"] == f"c:{c2}")
        check(mgr_row["staff"]["role"] == "manager", "у аккаунта-сотрудника видна роль")

        print("2. Поиск и фильтры")
        for q in ("anna_flowers", "424242", "0001122", "анна", str(c1)):
            items = (await h.get("/admin/dev/users", headers=H(dev), params={"q": q})).json()["items"]
            check(any(x["customer_id"] == c1 for x in items), f"находится по «{q}»")
        cl = (await h.get("/admin/dev/users", headers=H(dev), params={"kind": "clients"})).json()["items"]
        check([x["customer_id"] for x in cl] == [c1], "фильтр «Клиенты»")
        st = (await h.get("/admin/dev/users", headers=H(dev), params={"kind": "staff"})).json()["items"]
        check(len(st) == 4 and all(x["staff"] for x in st), "фильтр «Сотрудники»")

        print("3. Карточка и правка")
        d = (await h.get(f"/admin/dev/users/c/{c1}", headers=H(dev))).json()
        check(len(d["identities"]) == 2 and d["sessions"] == 1, "способы входа и сессии видны")
        check("secret_hash" not in str(d) and "старый" not in str(d), "хеш пароля не отдаётся")
        r = (await h.patch(f"/admin/dev/users/c/{c1}", headers=H(dev), json={"name": "Анна Петрова", "phone": "8 (916) 123-45-67",
                                                                     "manager_id": ids["mgr@d"], "company": "Флора"}))
        check(r.status_code == 200 and r.json()["phone"] == "+79161234567" and r.json()["manager_id"] == ids["mgr@d"],
              "имя, телефон (нормализован), менеджер, компания")
        check((await h.patch(f"/admin/dev/users/c/{c1}", headers=H(dev), json={"phone": "abc"})).status_code == 422, "кривой телефон — 422")
        check((await h.patch(f"/admin/dev/users/c/{c1}", headers=H(dev), json={"clear_manager": True})).json()["manager_id"] is None,
              "снять менеджера")

        print("4. Пароль, сессии, способы входа")
        check((await h.post(f"/admin/dev/users/c/{c1}/password", headers=H(dev), json={"password": "короткий"})).status_code == 422,
              "короткий пароль отклонён")
        r = (await h.post(f"/admin/dev/users/c/{c1}/password", headers=H(dev), json={"password": "новый-пароль-2026"}))
        check(r.status_code == 200, "новый пароль задан")
        check((await h.get("/me", headers={"X-Tenant": SLUG, "Authorization": f"Bearer {ctok}"})).status_code == 401,
              "старые сессии клиента закрыты")
        lg = (await h.post("/auth/email/login", headers={"X-Tenant": SLUG}, json={"email": "anna@ex.ru", "password": "новый-пароль-2026"}))
        check(lg.status_code == 200, "клиент входит с новым паролем")
        r = (await h.post(f"/admin/dev/users/c/{c1}/logout", headers=H(dev)))
        check(r.status_code == 200 and r.json()["sessions"] >= 1, "выйти на всех устройствах")
        iid = next(i["id"] for i in d["identities"] if i["provider"] == "telegram")
        r = (await h.delete(f"/admin/dev/users/c/{c1}/identities/{iid}", headers=H(dev)))
        check(r.status_code == 200 and [i["provider"] for i in r.json()["identities"]] == ["email"], "Telegram отвязан")
        check((await h.post(f"/admin/dev/users/s/{ids['dev@d']}/logout", headers=H(dev))).status_code == 422, "себя так не разлогинить")

        print("5. Сотрудники")
        r = (await h.patch(f"/admin/dev/users/s/{ids['sen@d']}", headers=H(dev), json={"role": "manager", "telegram_id": "5550001"}))
        check(r.status_code == 200 and r.json()["staff"]["role"] == "manager", "роль и Telegram изменены")
        check((await h.patch(f"/admin/dev/users/s/{ids['own@d']}", headers=H(dev), json={"telegram_id": "5550001"})).status_code == 409,
              "один Telegram — один сотрудник")
        check((await h.patch(f"/admin/dev/users/s/{ids['dev@d']}", headers=H(dev), json={"role": "manager"})).status_code == 422,
              "свою роль сменить нельзя")
        check((await h.delete(f"/admin/dev/users/s/{ids['own@d']}", headers=H(dev))).status_code == 422, "последнего владельца не удалить")
        check((await h.delete(f"/admin/dev/users/s/{ids['dev@d']}", headers=H(dev))).status_code == 422, "себя не удалить")

        print("6. Удаление")
        r = (await h.delete(f"/admin/dev/users/c/{c2}", headers=H(dev)))
        check(r.status_code == 200, "аккаунт-сотрудник удалён без сотрудника")
        async with SessionLocal() as db:
            m = await db.get(StaffUser, ids["mgr@d"])
            check(m is not None and m.customer_id is None, "сотрудник остался, без аккаунта сайта")
        r = (await h.delete(f"/admin/dev/users/s/{ids['mgr@d']}", headers=H(dev)))
        check(r.status_code == 200, "сотрудник удалён полностью")
        r = (await h.delete(f"/admin/dev/users/c/{c1}", headers=H(dev)))
        check(r.status_code == 200, "клиент удалён")
        async with SessionLocal() as db:
            n = (await db.execute(select(func.count()).select_from(AuthIdentity).where(AuthIdentity.tenant_id == tid))).scalar()
            check(n == 0, "способы входа удалены вместе с аккаунтом")
            acts = set((await db.execute(select(AuditLog.action).where(AuditLog.tenant_id == tid))).scalars())
            check({"dev.user_edit", "dev.password_set", "dev.identity_unlink", "dev.staff_delete", "customer.delete"} <= acts,
                  "всё записано в журнал")
    await teardown()
    print("ИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
