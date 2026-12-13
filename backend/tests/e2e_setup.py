"""Мастер первой настройки (/setup): ключ установщика, компания, модуль, владелец, повторный запуск.

Запросы — внутри процесса (ASGI), отдельный тестовый магазин, удаляется в конце.
docker compose exec -T api python -m tests.e2e_setup
"""
import asyncio
import sys

import httpx
from sqlalchemy import delete, select

import app.core.queue as queue
from app.core.db import SessionLocal
from app.core.deps import get_redis
from app.main import app
from app.models import Category, Customer, StaffUser, Tenant
from app.setup import new_key

SLUG = "e2e-setup"
ok = True


def check(cond, msg):
    global ok
    print(("  ✓ " if cond else "  ✗ ") + msg)
    ok &= bool(cond)


async def fake_enqueue(*a, **k):
    pass


async def teardown():
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one_or_none()
        if t:
            await db.execute(delete(Customer).where(Customer.tenant_id == t.id))
            await db.execute(delete(Tenant).where(Tenant.id == t.id))
        await db.commit()


async def tenant() -> Tenant:
    async with SessionLocal() as db:
        return (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one()


async def main():
    queue.enqueue = fake_enqueue
    for k in await get_redis().keys("rl:*"):
        await get_redis().delete(k)
    await teardown()
    async with SessionLocal() as db:
        db.add(Tenant(slug=SLUG, name="Моя компания", title="Актуальный прайс", settings={}))
        await db.commit()
    tr = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(transport=tr, base_url="http://setup.test/api", headers={"X-Tenant": SLUG}, timeout=30) as h:
            print("1. Без ключа мастер закрыт")
            check((await h.get("/setup")).json()["needed"] is False, "компания без ключа — мастер не нужен")
            body = {"key": "x" * 20, "company": "Оптторг", "tagline": "Стройматериалы оптом", "phone": "+7 900 000-00-00",
                    "flowers": True, "name": "Иван", "email": "Owner@Optstroy-e2e.ru", "password": "секрет-12345"}
            check((await h.post("/setup", json=body)).status_code == 409, "без ключа настроить нельзя")

            print("2. Ключ от установщика")
            async with SessionLocal() as db:
                t = (await db.execute(select(Tenant).where(Tenant.slug == SLUG))).scalar_one()
                key = new_key(t)
                await db.commit()
            check((await h.get("/setup")).json()["needed"] is True, "с ключом — мастер открыт")
            check((await h.post("/setup", json=body)).status_code == 403, "чужой ключ — 403")
            check((await h.post("/setup", json={**body, "password": "123"})).status_code == 422, "короткий пароль — 422")

            print("3. Настройка")
            r = await h.post("/setup", json={**body, "key": key})
            check(r.status_code == 200 and r.json().get("token"), f"готово, выдан вход ({r.status_code})")
            tok = r.json()["token"]
            t = await tenant()
            s = t.settings
            check(t.name == "Оптторг" and s["brand"]["tagline"] == "Стройматериалы оптом" and s["brand"]["phone"], "компания и контакты")
            check(s["modules"]["flowers"] is True and "setup" not in s, "модуль «Цветы» включён, ключ стёрт")
            check(t.domain == "setup.test", "домен запомнен по адресу сайта")
            async with SessionLocal() as db:
                names = set((await db.execute(select(Category.name).where(Category.tenant_id == t.id))).scalars())
                owner = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == t.id))).scalars().all()
            check({"Розы", "Хризантемы"} <= names, f"стартовое дерево категорий ({len(names)})")
            check(len(owner) == 1 and owner[0].role == "owner" and owner[0].name == "Иван", "владелец создан")
            sw = await h.post("/admin/auth/switch", headers={"Authorization": f"Bearer {tok}"})
            check(sw.status_code == 200 and sw.json().get("token"), "владелец входит в управление")

            print("4. Повторно — нельзя")
            check((await h.get("/setup")).json()["needed"] is False, "мастер закрыт")
            check((await h.post("/setup", json={**body, "key": key})).status_code == 409, "тот же ключ второй раз — 409")
            r = await h.post("/auth/email/login", json={"email": "owner@optstroy-e2e.ru", "password": "секрет-12345"})
            check(r.status_code == 200, "вход по почте и паролю работает без настроенной почты")
    finally:
        await teardown()
    print("\nИТОГ:", "OK" if ok else "ЕСТЬ ОШИБКИ")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
