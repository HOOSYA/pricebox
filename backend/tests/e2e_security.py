"""Регрессия по аудиту безопасности: захват аккаунта через неподтверждённую почту, аккаунт сотрудника в CRM,
адрес push-подписки.

Всё в процессе (ASGI), очередь задач подменена — письма никуда не уходят. Отдельный тестовый магазин, удаляется в конце.

docker compose exec -T api python -m tests.e2e_security
"""
import asyncio
import sys
import uuid

import httpx
from sqlalchemy import delete, func, select

import app.core.queue as queue
from app.core.config import settings
from app.core.db import SessionLocal
from app.core.deps import get_redis
from app.core.security import expires_in, hash_password, new_token, token_hash
from app.main import app
from app.models import AuthIdentity, Customer, EmailToken, Session, StaffUser, Tenant
from tests.staff_session import staff_token

SLUG = "e2e-security"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def fake_enqueue(fn, *args, **kw):
    pass


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Session).where(Session.tenant_id == t.id))
            await db.execute(delete(StaffUser).where(StaffUser.tenant_id == t.id))
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(EmailToken).where(EmailToken.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def customer(tid: int, name: str, email: str | None = None, password: str | None = None,
                   verified: bool = True) -> tuple[int, str]:
    """Клиент (с входом по почте, если задан email) и его сессия."""
    async with SessionLocal() as db:
        c = Customer(tenant_id=tid, name=name, email=email, access="approved", contacts=[])
        db.add(c)
        await db.flush()
        if email:
            db.add(AuthIdentity(tenant_id=tid, customer_id=c.id, provider="email", provider_uid=email, data={},
                                secret_hash=hash_password(password) if password else None,
                                verified_at=func.now() if verified else None))
        tok = new_token()
        db.add(Session(token_hash=token_hash(tok), tenant_id=tid, subject_type="customer", subject_id=c.id,
                       expires_at=expires_in(days=1)))
        await db.commit()
        return c.id, tok


async def email_token(tid: int, email: str, purpose: str, customer_id: int | None = None) -> str:
    tok = new_token()
    async with SessionLocal() as db:
        db.add(EmailToken(tenant_id=tid, email=email, purpose=purpose, token_hash=token_hash(tok),
                          expires_at=expires_in(hours=1), customer_id=customer_id))
        await db.commit()
    return tok


async def main():
    real_default = settings.default_tenant
    settings.default_tenant = SLUG
    queue.enqueue = fake_enqueue
    r = get_redis()
    for k in await r.keys("rl:*"):
        await r.delete(k)
    try:
        await teardown()
        async with SessionLocal() as db:
            t = Tenant(slug=SLUG, name="E2E безопасность", title="Тест", settings={})
            db.add(t)
            await db.flush()
            tid = t.id
            await db.commit()
        tr = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=tr, base_url="http://t/api", headers={"X-Tenant": SLUG}, timeout=30) as h:
            A = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731

            print("1. Чужая почта, зарегистрированная заранее без подтверждения")
            evil_id, evil_tok = await customer(tid, "Злоумышленник", "victim@ex.ru", "evil-pass-1", verified=False)
            vic_id, vic_tok = await customer(tid, "Владелец почты")
            bind = await email_token(tid, "victim@ex.ru", "bind", vic_id)
            res = await h.post("/auth/email/bind", json={"token": bind})
            check(res.status_code == 200 and res.json()["customer"]["id"] == vic_id, "почта привязана к аккаунту владельца")
            async with SessionLocal() as db:
                check(await db.get(Customer, evil_id) is not None, "аккаунты НЕ объединены")
                ident = (await db.execute(select(AuthIdentity).where(AuthIdentity.tenant_id == tid,
                                                                     AuthIdentity.provider_uid == "victim@ex.ru"))).scalar_one()
                check(ident.customer_id == vic_id and ident.secret_hash is None, "вход перешёл владельцу, без чужого пароля")
            lg = await h.post("/auth/email/login", json={"email": "victim@ex.ru", "password": "evil-pass-1"})
            check(lg.status_code != 200, "пароль злоумышленника больше не подходит")
            check((await h.get("/me", headers=A(evil_tok))).json()["id"] == evil_id, "сессия злоумышленника — в его пустом аккаунте")

            print("2. Вход по ссылке из письма в неподтверждённый вход с паролем")
            c2, old_tok = await customer(tid, "Без подтверждения", "late@ex.ru", "pass-12345", verified=False)
            magic = await email_token(tid, "late@ex.ru", "magic")
            res = await h.post("/auth/email/magic/consume", json={"token": magic})
            check(res.status_code == 200 and res.json()["customer"]["id"] == c2, "вход по ссылке выполнен")
            check((await h.get("/me", headers=A(old_tok))).status_code == 401, "прежние сессии сброшены")
            lg = await h.post("/auth/email/login", json={"email": "late@ex.ru", "password": "pass-12345"})
            check(lg.status_code != 200, "пароль, заданный до подтверждения, сброшен")

            print("3. Аккаунт сайта сотрудника в CRM")
            own_cid, _ = await customer(tid, "Владелец", "owner@ex.ru", "owner-pass-1")
            adm_cid, _ = await customer(tid, "Старший", "admin@ex.ru", "admin-pass-1")
            other_cid, _ = await customer(tid, "Клиент", "client@ex.ru", "client-pass-1")
            async with SessionLocal() as db:
                for email, role, cid in (("owner@sec", "owner", own_cid), ("admin@sec", "admin", adm_cid)):
                    db.add(StaffUser(tenant_id=tid, email=email, password_hash=hash_password(uuid.uuid4().hex), role=role,
                                     name=role, customer_id=cid, is_active=True))
                await db.commit()
            adm = A(await staff_token(SLUG, "admin@sec"))
            own = A(await staff_token(SLUG, "owner@sec"))
            check((await h.post(f"/admin/customers/{own_cid}/password", headers=adm)).status_code == 403,
                  "старший менеджер не задаёт пароль аккаунту владельца")
            check((await h.patch(f"/admin/customers/{own_cid}", json={"email": "mine@ex.ru"}, headers=adm)).status_code == 403,
                  "и не меняет его почту")
            check((await h.patch(f"/admin/customers/{own_cid}", json={"notes": "заметка"}, headers=adm)).status_code == 200,
                  "заметку в карточке менять можно")
            check((await h.post(f"/admin/customers/{own_cid}/merge", json={"other_id": other_cid}, headers=adm)).status_code == 403,
                  "не объединяет с ним другой аккаунт")
            check((await h.delete(f"/admin/customers/{own_cid}", headers=adm)).status_code == 403, "не удаляет его")
            check((await h.post(f"/admin/customers/{other_cid}/password", headers=adm)).status_code == 200,
                  "обычному клиенту временный пароль задаётся")
            check((await h.post(f"/admin/customers/{adm_cid}/password", headers=own)).status_code == 200,
                  "владелец может задать пароль аккаунту старшего менеджера")

            print("4. Push-подписка только на серверы push браузеров")
            sub = {"p256dh": "B" + "A" * 86, "auth": "A" * 22}
            res = await h.post("/push/subscribe", json={"endpoint": "https://192.168.1.1/admin", **sub}, headers=A(vic_tok))
            check(res.status_code == 422, "адрес внутренней сети отклонён")
    finally:
        await teardown()
        settings.default_tenant = real_default
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


asyncio.run(main())
