"""Регрессия по аудиту безопасности: захват аккаунта через неподтверждённую почту, аккаунт сотрудника в CRM,
адрес push-подписки; аудит 27.12 — привязка к аккаунту сотрудника, вход по почте из CRM, адрес сайта, сессии
после смены пароля, лимиты по email; «подтвердил один — вошёл другой» для ссылок из писем и VK, уведомление о входе.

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


jobs: list = []


async def fake_enqueue(fn, *args, **kw):
    jobs.append((fn, *args))


def link_from(purpose_path: str) -> str:
    """Токен из последнего письма со ссылкой …/<purpose_path>?<param>=<токен>."""
    import re

    for j in reversed(jobs):
        if j[0] == "send_email":
            m = re.search(re.escape(purpose_path) + r"\?\w+=([A-Za-z0-9_\-]+)", j[3])
            if m:
                return m.group(1)
    raise AssertionError(f"нет письма {purpose_path}")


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


async def phishing_steps(h, tid: int, A) -> None:
    """«Подтвердил один — вошёл другой»: ссылки из писем, VK, рассылка; уведомление о входе."""
    from app.auth import bot_guard

    alerts: list = []
    real_alert = bot_guard.login_alert
    bot_guard.login_alert = lambda bot, chat, dev, cb, what="на сайт": alerts.append((bot, chat, cb))
    DA, DB_, DC = ({"X-Device": f"e2e-sec-browser-{x}-0000", "X-Real-IP": f"10.7.{i}.1"} for i, x in enumerate("abc"))
    try:
        print("10. Вход по ссылке, открытой в другом браузере")
        cid, _ = await customer(tid, "Мария", "maria@ex.ru")
        async with SessionLocal() as db:
            db.add(AuthIdentity(tenant_id=tid, customer_id=cid, provider="telegram", provider_uid="777000111", data={},
                                verified_at=func.now()))
            await db.execute(Customer.__table__.update().where(Customer.id == cid)
                             .values(created_at=func.now() - func.make_interval(0, 0, 0, 1)))
            await db.commit()
        w = (await h.post("/auth/email/magic", json={"email": "maria@ex.ru"}, headers=DA)).json()
        check(w.get("rid") and w.get("pin"), "запросившее устройство ждёт и видит код сверки")
        tok = link_from("/auth/email/magic")
        res = (await h.post("/auth/email/magic/consume", json={"token": tok}, headers=DB_)).json()
        check(res.get("status") == "ok" and res["customer"]["id"] == cid, "вход выполнен там, где ссылку открыли")
        other = res.get("other") or {}
        check(other.get("k") and w["pin"] in other.get("choices", []), "открывшему предлагают «войти и там» по коду")
        p1 = (await h.get("/auth/email/magic/poll", params={"rid": w["rid"]}, headers=DA)).json()
        check(p1.get("status") == "elsewhere" and "token" not in p1, "запросившее устройство НЕ вошло само")
        p2 = (await h.get("/auth/email/magic/poll", params={"rid": w["rid"]}, headers=DC)).json()
        check(p2.get("status") == "expired", "чужой браузер не может ждать чужой вход")
        check(any(a[1] == "777000111" and a[2] == "c:outall" for a in alerts), "вход с нового устройства — сообщение в бот")
        wrong = next(n for n in other["choices"] if n != w["pin"])
        r = await h.post("/auth/email/magic/approve", json={"k": other["k"], "pin": wrong}, headers={**DB_, **A(res["token"])})
        check(r.status_code == 400, "не тот код — вход на том устройстве отменён")
        p3 = (await h.get("/auth/email/magic/poll", params={"rid": w["rid"]}, headers=DA)).json()
        check(p3.get("status") == "cancelled" and "token" not in p3, "ждущее устройство получило отказ, без сессии")

        w = (await h.post("/auth/email/magic", json={"email": "maria@ex.ru"}, headers=DA)).json()
        res = (await h.post("/auth/email/magic/consume", json={"token": link_from("/auth/email/magic")}, headers=DB_)).json()
        r = await h.post("/auth/email/magic/approve", json={"k": res["other"]["k"], "pin": w["pin"]}, headers={**DB_, **A(res["token"])})
        p4 = (await h.get("/auth/email/magic/poll", params={"rid": w["rid"]}, headers=DA)).json()
        check(r.status_code == 200 and p4.get("status") == "ok" and p4["customer"]["id"] == cid,
              "верный код на открывшем устройстве — вход и на запросившем")

        w = (await h.post("/auth/email/magic", json={"email": "maria@ex.ru"}, headers=DA)).json()
        res = (await h.post("/auth/email/magic/consume", json={"token": link_from("/auth/email/magic")}, headers=DA)).json()
        p5 = (await h.get("/auth/email/magic/poll", params={"rid": w["rid"]}, headers=DA)).json()
        check(res.get("status") == "ok" and not res.get("other") and p5.get("status") == "here",
              "открыли в том же браузере — вход без лишних вопросов")

        scid, _ = await customer(tid, "Сотрудник", "boss-mail@ex.ru")
        async with SessionLocal() as db:
            db.add(StaffUser(tenant_id=tid, email="boss-mail@sec", password_hash=hash_password(uuid.uuid4().hex),
                             role="owner", name="boss", customer_id=scid, is_active=True))
            await db.commit()
        w = (await h.post("/auth/email/magic", json={"email": "boss-mail@ex.ru"}, headers=DA)).json()
        res = (await h.post("/auth/email/magic/consume", json={"token": link_from("/auth/email/magic")}, headers=DB_)).json()
        p6 = (await h.get("/auth/email/magic/poll", params={"rid": w["rid"]}, headers=DA)).json()
        check(res.get("status") == "ok" and not res.get("other") and p6.get("status") == "elsewhere",
              "аккаунт сотрудника — вход только там, где открыли ссылку")

        print("11. Уведомление о входе письмом и «Завершить все сеансы»")
        ocid, otok = await customer(tid, "Только почта", "only-mail@ex.ru", "only-pass-123")
        async with SessionLocal() as db:
            await db.execute(Customer.__table__.update().where(Customer.id == ocid)
                             .values(created_at=func.now() - func.make_interval(0, 0, 0, 1)))
            await db.commit()
        await get_redis().delete(f"auth:alert:mail:{ocid}")
        jobs.clear()
        await h.post("/auth/email/login", json={"email": "only-mail@ex.ru", "password": "only-pass-123"}, headers=DA)
        mails = [j for j in jobs if j[0] == "send_email" and j[1] == "only-mail@ex.ru"]
        check(len(mails) == 1 and "Вход в аккаунт" in mails[0][2], "вход с нового устройства — письмо владельцу")
        await h.post("/auth/email/login", json={"email": "only-mail@ex.ru", "password": "only-pass-123"}, headers=DC)
        check(len([j for j in jobs if j[0] == "send_email" and j[1] == "only-mail@ex.ru"]) == 1,
              "второе письмо о входе в течение 10 минут не отправляется")
        jobs[:] = mails
        rv = await h.post("/auth/revoke-all", json={"token": link_from("/auth/done")})
        check(rv.status_code == 200 and rv.json()["sessions"] >= 2, "ссылка из письма завершила все сеансы")
        check((await h.get("/me", headers=A(otok))).status_code == 401, "старая сессия закрыта")
        check((await h.post("/auth/revoke-all", json={"token": link_from("/auth/done")})).status_code == 410,
              "ссылка «Завершить все сеансы» одноразовая")

        print("12. VK: возврат в чужом браузере")
        cfg_vk = await h.get("/auth/vk/start", headers=DA)
        if cfg_vk.status_code == 200:
            check((await h.get("/auth/vk/start")).status_code == 400, "без метки браузера вход VK не начинается")
        c = secrets_token()
        await get_redis().set(f"auth:done:{c}", '{"t": %d, "p": "vk", "u": "vk-phish-1", "pr": {}, "link": null, "dh": "%s"}'
                              % (tid, bot_guard.dev_hash(DA["X-Device"])), ex=60)
        r = await h.post("/auth/done", json={"c": c}, headers=DB_)
        check(r.status_code == 403 and r.json()["detail"]["code"] == "other_browser", "чужой браузер с подсунутой ссылкой VK не входит")
        c = secrets_token()
        await get_redis().set(f"auth:done:{c}", '{"t": %d, "p": "vk", "u": "vk-phish-1", "pr": {}, "link": null, "dh": "%s"}'
                              % (tid, bot_guard.dev_hash(DA["X-Device"])), ex=60)
        r = await h.post("/auth/done", json={"c": c}, headers=DA)
        check(r.status_code == 200 and r.json()["status"] in ("new", "ok"), "браузер, начавший вход VK, — входит")

        print("13. Подтверждение почты, открытое не там, где регистрировались")
        real_ev = settings.email_verification
        settings.email_verification = True
        try:
            jobs.clear()
            reg = (await h.post("/auth/email/register", json={"email": "phish-reg@ex.ru", "password": "evil-pass-777"},
                                headers=DA)).json()
            vt = link_from("/auth/email/verify")
            ask = (await h.post("/auth/email/verify", json={"token": vt}, headers=DB_)).json()
            check(ask.get("status") == "confirm" and "token" not in ask, "другое устройство — вопрос «это вы регистрировались?»")
            den = (await h.post("/auth/email/verify", json={"token": vt, "deny": True}, headers=DB_)).json()
            check(den.get("status") == "denied", "«Это не я» — регистрация отменена")
            check((await h.get("/me", headers=A(reg["token"]))).status_code == 401, "сессия зарегистрировавшего закрыта")
            lg = await h.post("/auth/email/login", json={"email": "phish-reg@ex.ru", "password": "evil-pass-777"})
            check(lg.status_code == 401, "чужой пароль к почте больше не работает")
            jobs.clear()
            await h.post("/auth/email/register", json={"email": "own-reg@ex.ru", "password": "own-pass-777"}, headers=DA)
            vt = link_from("/auth/email/verify")
            ok2 = (await h.post("/auth/email/verify", json={"token": vt, "confirm": True}, headers=DB_)).json()
            check(ok2.get("status") == "ok" and ok2.get("token"), "«Да, это я» — почта подтверждена, вход на этом устройстве")
        finally:
            settings.email_verification = real_ev

        print("14. Ссылка из рассылки не открывает аккаунт сотрудника")
        mt = await email_token(tid, "boss-mail@ex.ru", "mail")
        r = await h.post("/mail/enter", json={"token": mt}, headers=DB_)
        check(r.status_code == 403, "аккаунт сотрудника по ссылке из рассылки не открывается")
    finally:
        bot_guard.login_alert = real_alert


def secrets_token() -> str:
    import secrets

    return secrets.token_urlsafe(16)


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
            check(res.status_code == 409 and res.json()["detail"]["code"] == "bind_elsewhere",
                  "ссылку привязки открыли не в аккаунте, начавшем её, — не привязываем")
            res = await h.post("/auth/email/bind", json={"token": bind}, headers=A(vic_tok))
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

            print("5. Привязка (бот/VK/письмо) не сливает с аккаунтом сотрудника")
            from fastapi import HTTPException

            from app.auth.service import complete
            async with SessionLocal() as db:
                db.add(AuthIdentity(tenant_id=tid, customer_id=own_cid, provider="telegram", provider_uid="990001",
                                    data={}, verified_at=func.now()))
                await db.commit()
            ph_id, _ = await customer(tid, "Фишер")
            async with SessionLocal() as db:
                t = await db.get(Tenant, tid)
                try:
                    await complete(db, t, "telegram", "990001", {"name": "Владелец"}, await db.get(Customer, ph_id), link=True)
                    code = 200
                except HTTPException as e:
                    code = e.status_code
                await db.rollback()
            check(code == 409, "подтверждённый в боте Telegram владельца не объединяет его аккаунт с чужим")
            async with SessionLocal() as db:
                check(await db.get(Customer, own_cid) is not None and await db.get(Customer, ph_id) is not None,
                      "оба аккаунта на месте")
            # обычный клиент по-прежнему объединяется
            tgc_id, _ = await customer(tid, "Клиент из бота")
            async with SessionLocal() as db:
                db.add(AuthIdentity(tenant_id=tid, customer_id=tgc_id, provider="telegram", provider_uid="990002",
                                    data={}, verified_at=func.now()))
                await db.commit()
            web_id, _ = await customer(tid, "Тот же клиент на сайте")
            async with SessionLocal() as db:
                t = await db.get(Tenant, tid)
                status, c = await complete(db, t, "telegram", "990002", {}, await db.get(Customer, web_id), link=True)
                await db.commit()
            check(status == "linked", "аккаунт обычного клиента из бота объединяется, как раньше")

            print("6. Ссылка из письма не открывает аккаунт по почте, вписанной в CRM")
            crm_id, crm_tok = await customer(tid, "Клиент с Telegram")
            async with SessionLocal() as db:
                c = await db.get(Customer, crm_id)
                c.email = "manager-box@ex.ru"  # так её мог вписать менеджер в карточке
                db.add(AuthIdentity(tenant_id=tid, customer_id=crm_id, provider="telegram", provider_uid="990003",
                                    data={}, verified_at=func.now()))
                await db.commit()
            magic = await email_token(tid, "manager-box@ex.ru", "magic")
            res = (await h.post("/auth/email/magic/consume", json={"token": magic})).json()
            check(res.get("status") == "new", "вместо входа — выбор «создать / есть аккаунт»")
            vk_id, _ = await customer(tid, "Клиент из VK")
            async with SessionLocal() as db:
                c = await db.get(Customer, vk_id)
                c.email = "vkmail@ex.ru"
                db.add(AuthIdentity(tenant_id=tid, customer_id=vk_id, provider="vk", provider_uid="vk-77",
                                    data={"email": "vkmail@ex.ru"}, verified_at=func.now()))
                await db.commit()
            magic = await email_token(tid, "vkmail@ex.ru", "magic")
            res = (await h.post("/auth/email/magic/consume", json={"token": magic})).json()
            check(res.get("status") == "ok" and res["customer"]["id"] == vk_id, "почта, подтверждённая VK, входит в свой аккаунт")
            crm2_id, _ = await customer(tid, "Заведён в CRM")
            async with SessionLocal() as db:
                (await db.get(Customer, crm2_id)).email = "fromcrm@ex.ru"
                await db.commit()
            magic = await email_token(tid, "fromcrm@ex.ru", "magic")
            res = (await h.post("/auth/email/magic/consume", json={"token": magic})).json()
            check(res.get("status") == "ok" and res["customer"]["id"] == crm2_id, "карточка из CRM без входов открывается по ссылке")

            print("7. Адрес сайта — только владелец")
            async with SessionLocal() as db:
                t = await db.get(Tenant, tid)
                t.settings = {**(t.settings or {}), "permissions": {"manager": {"company": True}}}
                db.add(StaffUser(tenant_id=tid, email="mgr@sec", password_hash=hash_password(uuid.uuid4().hex),
                                 role="manager", name="mgr", is_active=True))
                await db.commit()
            mgr = A(await staff_token(SLUG, "mgr@sec"))
            check((await h.get("/admin/company", headers=mgr)).status_code == 200, "менеджер с правом «Компания» видит оформление")
            check((await h.put("/admin/site", json={"domain": "evil.example.com"}, headers=mgr)).status_code == 403,
                  "но домен и HTTPS не меняет")
            check((await h.get("/admin/site", headers=own)).status_code == 200, "владелец видит адрес сайта")

            print("8. Смена пароля закрывает другие сессии")
            pw_id, s1 = await customer(tid, "Пароль", "pw@ex.ru", "old-pass-123")
            s2 = new_token()
            async with SessionLocal() as db:
                db.add(Session(token_hash=token_hash(s2), tenant_id=tid, subject_type="customer", subject_id=pw_id,
                               expires_at=expires_in(days=1)))
                await db.commit()
            r8 = await h.post("/me/password", json={"password": "new-pass-456", "current_password": "old-pass-123"}, headers=A(s1))
            check(r8.status_code == 200, "пароль сменён")
            check((await h.get("/me", headers=A(s1))).status_code == 200, "текущее устройство осталось в аккаунте")
            check((await h.get("/me", headers=A(s2))).status_code == 401, "другое устройство вышло")
            async with SessionLocal() as db:
                db.add(StaffUser(tenant_id=tid, email="pw@sec", password_hash=hash_password("staff-old-pass-1"),
                                 role="manager", name="pw", is_active=True))
                await db.commit()
            st1, st2 = await staff_token(SLUG, "pw@sec"), await staff_token(SLUG, "pw@sec")
            r8 = await h.patch("/admin/auth/account", json={"current_password": "staff-old-pass-1",
                                                           "new_password": "staff-new-pass-2"}, headers=A(st1))
            check(r8.status_code == 200 and (await h.get("/admin/auth/me", headers=A(st1))).status_code == 200,
                  "сотрудник сменил пароль и остался в админке")
            check((await h.get("/admin/auth/me", headers=A(st2))).status_code == 401, "другая сессия сотрудника закрыта")

            print("9. Перебор пароля с разных IP и засыпание письмами")
            for i in range(20):
                await h.post("/auth/email/login", json={"email": "pw@ex.ru", "password": f"wrong-{i}"},
                             headers={"X-Real-IP": f"10.9.{i}.1"})
            r9 = await h.post("/auth/email/login", json={"email": "pw@ex.ru", "password": "new-pass-456"},
                              headers={"X-Real-IP": "10.9.99.1"})
            check(r9.status_code == 429, "после 20 неверных паролей к почте — пауза даже с нового IP")
            settings.smtp_host = settings.smtp_host or "smtp.e2e.invalid"  # письма уходят в подменённую очередь
            from app.core import integrations
            integrations.invalidate()
            codes = [(await h.post("/auth/email/magic", json={"email": "target@ex.ru"},
                                   headers={"X-Real-IP": f"10.8.{i}.1"})).status_code for i in range(6)]
            check(codes[:5] == [200] * 5 and codes[5] == 429, f"на один адрес — не больше 5 писем в час ({codes})")

            await phishing_steps(h, tid, A)
    finally:
        await teardown()
        settings.default_tenant = real_default
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


asyncio.run(main())
