"""Команды управления.

python -m app.cli init-tenant [НАЗВАНИЕ] [--flowers] — создать компанию по умолчанию; --flowers — модуль «Цветы»
                                                     и его стартовые категории
python -m app.cli setup-key                       — ссылка на мастер первой настройки (/setup?key=…), действует 7 дней,
                                                     пока у компании нет владельца
python -m app.cli site [ДОМЕН] [--https|--no-https] — адрес сайта и HTTPS Let's Encrypt (Настройки → Адрес сайта);
python -m app.cli site ДОМЕН --cert ФАЙЛ.crt --key ФАЙЛ.key — HTTPS со своим сертификатом;
                                                     без аргументов — показать текущее
python -m app.cli create-staff EMAIL ROLE [NAME]   — создать сотрудника (пароль спрашивается в консоли)
python -m app.cli import-price FILE               — загрузить прайс как черновик (публикация — в админке)
python -m app.cli telegram-setup                   — webhook, кнопка Mini App и команды бота
python -m app.cli staff-telegram EMAIL TG_ID       — привязать Telegram сотрудника (уведомления + кнопки)
python -m app.cli recategorize [--apply]           — пересчитать вид, категорию и фото-заглушку карточек
                                                     (ручные правки не трогаются; без --apply — только отчёт)
python -m app.cli restructure-categories [--apply]  — дерево категорий магазина (эквадорская/кенийская/кустовая роза,
                                                     плантации, лилии, без «Прочего») и раскладка всех карточек
python -m app.cli grant-owner EMAIL|TG_ID         — сделать владельцем аккаунт сайта с этой почтой или Telegram ID
                                                     (человек должен хотя бы раз войти на сайт/в бота через Telegram)
python -m app.cli reset-access TG_ID --apply       — удалить всех сотрудников и сделать единственным владельцем
                                                     того, кто войдёт через Telegram с этим ID
python -m app.cli cleanup-crm --apply              — удалить ВСЕ заказы и клиентов (перед запуском), нумерация с №1;
                                                     каталог, прайсы и сотрудники остаются. Сначала сделайте бэкап!
"""
import asyncio
import getpass
import os
import re
import sys

from sqlalchemy import select

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.security import hash_password
from app.models import Category, StaffUser, Tenant

from app.modules.flowers.catalog import DEFAULT_CATEGORIES, ensure_tree as ensure_default_tree  # noqa: E402,F401  (команды модуля «Цветы»)
from app.modules.flowers.hooks import PARSE as FLOWERS_PARSE  # noqa: E402


def slugify(s: str) -> str:
    tr = str.maketrans("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                       "abvgdeejziiklmnoprstufhccss_y_eua")
    s = s.lower().translate(tr)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


async def init_tenant(name: str = "", flowers: bool = False):
    """Компания по умолчанию (DEFAULT_TENANT). --flowers: включить модуль «Цветы» и его стартовые категории."""
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one_or_none()
        if not t:
            t = Tenant(slug=settings.default_tenant, name=name or "Моя компания", title="Актуальный прайс", manager_name="")
            db.add(t)
            await db.flush()
            print("tenant created:", t.slug)
        if not flowers:
            await db.commit()
            return
        t.settings = {**(t.settings or {}), "modules": {**((t.settings or {}).get("modules") or {}), "flowers": True}}
        cats = list((await db.execute(select(Category).where(Category.tenant_id == t.id))).scalars())
        before = len(cats)
        await ensure_default_tree(db, t, cats, log=lambda *_: None)
        await db.commit()
        print("module flowers on, categories added:", len(cats) - before)


async def setup_key():
    from app.setup import _has_owner, new_key

    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one_or_none()
        if not t:
            sys.exit("Компании ещё нет — сначала: python -m app.cli init-tenant")
        if await _has_owner(db, t):
            sys.exit("Сайт уже настроен: владелец есть. Потеряли доступ — ./manage.sh owner EMAIL")
        key = new_key(t)
        await db.commit()
    print(f"{settings.public_url.rstrip('/')}/setup?key={key}")


async def site_cmd(args: list[str]):
    from fastapi import HTTPException

    from app.core import site

    st = await site.status()
    if not args:
        until = f", сертификат до {st['cert_until'][:10]}" if st["cert_until"] else ""
        return print(f"{st['public_url']}{until}" + ("" if st["proxy"] else " (HTTPS — на внешнем прокси)"))
    opt = {k: args[i + 1] for i, k in enumerate(args[:-1]) if k in ("--cert", "--key")}
    rest = [a for i, a in enumerate(args) if not a.startswith("--") and (i == 0 or args[i - 1] not in ("--cert", "--key"))]
    domain = rest[0] if rest else st["domain"]
    https = True if ("--https" in args or opt) else False if "--no-https" in args else st["https"]
    cert = open(opt["--cert"], encoding="utf-8").read() if "--cert" in opt else ""
    key = open(opt["--key"], encoding="utf-8").read() if "--key" in opt else ""
    mode = "own" if cert else "auto" if "--https" in args else st["mode"]
    try:
        st = await site.apply(domain, https, mode, cert, key)
    except HTTPException as e:
        sys.exit(f"✗ {e.detail}")
    print(f"ok: {st['public_url']}" + (f", сертификат до {st['cert_until'][:10]}" + (" — свой, продлевать вручную" if st["mode"] == "own" else ", продлевается автоматически") if st["cert_until"] else ""))


async def create_staff(email: str, role: str, name: str = ""):
    if role not in ("developer", "owner", "admin", "manager", "purchasing", "storekeeper"):
        sys.exit("role: developer | owner | admin | manager | purchasing | storekeeper")
    password = os.environ.get("STAFF_PASSWORD") or getpass.getpass("Пароль: ")
    if len(password) < 10:
        sys.exit("Пароль должен быть не короче 10 символов")
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one()
        u = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == t.id,
                                                      StaffUser.email == email.lower()))).scalar_one_or_none()
        if u:
            u.password_hash, u.role = hash_password(password), role
            print("staff updated:", email)
        else:
            db.add(StaffUser(tenant_id=t.id, email=email.lower(), password_hash=hash_password(password),
                             role=role, name=name))
            print("staff created:", email)
        await db.commit()


async def import_price(path: str):
    from app.models import PriceVersion
    from app.pricing import service

    data = open(path, "rb").read()
    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one()
        sha, key = service.store_upload(data, os.path.basename(path))
        await service.discard_drafts(db, t.id)  # как при загрузке в админке: черновик — один
        v = PriceVersion(tenant_id=t.id, status="parsing", file_name=os.path.basename(path)[:300], file_sha256=sha, storage_key=key)
        db.add(v)
        await db.commit()
        v = await service.process_version(db, v.id)
        print("version", v.id, v.status, v.stats if v.status == "review" else v.error)


async def telegram_setup():
    from app.notify import telegram as tg

    from app.core import integrations

    cfg = await integrations.get()
    if not cfg.tg_webhook_secret:
        sys.exit("Подключите бота в админке (Настройки → Telegram) или задайте TELEGRAM_WEBHOOK_SECRET в .env")
    base = settings.public_url.rstrip("/")
    me = await tg.call("getMe")
    print("бот:", "@" + str(me.get("username")))
    await tg.call("setWebhook", url=f"{base}/api/telegram/webhook", secret_token=cfg.tg_webhook_secret,
                  allowed_updates=["message", "callback_query"], drop_pending_updates=True)
    await tg.call("setChatMenuButton", menu_button={"type": "web_app", "text": "Прайс", "web_app": {"url": base + "/"}})
    await tg.call("setMyCommands", commands=[{"command": "start", "description": "Открыть актуальный прайс"}])
    info = await tg.call("getWebhookInfo")
    print("webhook:", info.get("url"), "| ошибок:", info.get("last_error_message") or "нет")


async def staff_telegram(email: str, tg_id: str):
    if not tg_id.lstrip("-").isdigit():
        sys.exit("TG_ID — число (бот покажет его по команде /id)")
    async with SessionLocal() as db:
        tenant = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one()
        u = (await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id,
                                                      StaffUser.email == email.lower()))).scalar_one_or_none()
        if not u:
            sys.exit("Сотрудник не найден")
        u.telegram_id = int(tg_id)
        await db.commit()
        print("ok")


async def recategorize(apply: bool):
    from types import SimpleNamespace

    from sqlalchemy import delete

    from app.catalog.admin import invalidate_catalog
    from app.models import Product, ProductCategory, ProductImage
    from app.pricing.normalize import guess_categories
    from app.pricing.service import _library_credit
    from app.modules.flowers.species import SPECIES, classify, image_key

    async with SessionLocal() as db:
        tenant = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one()
        cats = list((await db.execute(select(Category).where(Category.tenant_id == tenant.id))).scalars())
        by_id = {c.id: c.name for c in cats}
        prods = list((await db.execute(select(Product).where(Product.tenant_id == tenant.id))).scalars())
        changed = 0
        for p in prods:
            locked = set(p.locked_fields or [])
            name = (p.aliases or [p.title])[0]
            sp = classify(name)
            attrs = dict(p.attributes or {})
            if sp == attrs.get("species"):
                continue
            notes = [f"{attrs.get('species')} → {sp}"]
            attrs["species"] = sp
            if "kind" not in locked:
                p.kind = SPECIES[sp][0] if sp else None
            if "categories" not in locked:
                new_ids, _ = guess_categories(SimpleNamespace(species=sp), None, name, cats, FLOWERS_PARSE)
                old = list((await db.execute(select(ProductCategory.category_id).where(ProductCategory.product_id == p.id))).scalars())
                if set(old) != set(new_ids):
                    notes.append(f"{', '.join(by_id.get(i, '?') for i in old)} → {', '.join(by_id.get(i, '?') for i in new_ids)}")
                    if apply:
                        await db.execute(delete(ProductCategory).where(ProductCategory.product_id == p.id))
                        for i, cid in enumerate(new_ids):
                            db.add(ProductCategory(product_id=p.id, category_id=cid, is_primary=i == 0))
            _, _, key = image_key(name)
            if "images" not in locked and key != attrs.get("image_key") and all(i.is_placeholder for i in p.images):
                attrs["image_key"] = key
                storage, credit = _library_credit(key) if key else (None, None)
                notes.append("фото-заглушка заменена")
                if apply:
                    await db.execute(delete(ProductImage).where(ProductImage.product_id == p.id, ProductImage.is_placeholder.is_(True)))
                    if storage:
                        db.add(ProductImage(tenant_id=tenant.id, product_id=p.id, storage_key=storage, is_main=True,
                                            is_placeholder=True, credit=credit))
            p.attributes = attrs
            changed += 1
            print(f"#{p.id} {p.title}: " + "; ".join(notes))
        if apply:
            await db.commit()
            await invalidate_catalog(tenant.id)
        print(f"{'исправлено' if apply else 'будет исправлено (запустите с --apply)'}: {changed} из {len(prods)}")


async def restructure_categories(apply: bool):
    """Привести дерево категорий к DEFAULT_CATEGORIES/DEFAULT_SUBCATEGORIES и разложить карточки заново.
    Карточки с ручной категорией (locked «categories») не трогаются. Пустое «Прочее» удаляется."""
    from types import SimpleNamespace

    from sqlalchemy import delete, func

    from app.catalog import tree
    from app.catalog.admin import invalidate_catalog
    from app.models import Product, ProductCategory
    from app.pricing.normalize import guess_categories

    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one()
        cats = list((await db.execute(select(Category).where(Category.tenant_id == t.id))).scalars())
        top = await ensure_default_tree(db, t, cats)
        order = [n for n, _ in DEFAULT_CATEGORIES]
        for c in cats:  # прочие категории (созданные вручную) — после стандартных
            if c.parent_id is None and c.name not in order and c.name != "Прочее":
                c.sort = max(c.sort, len(order) * 10)
        await db.flush()

        idx = {c.id: c for c in cats}
        by_id = {c.id: " / ".join([a.name for a in reversed(tree.ancestors(c, idx))] + [c.name]) for c in cats}
        prods = list((await db.execute(select(Product).where(Product.tenant_id == t.id))).scalars())
        moved = 0
        for p in prods:
            if "categories" in set(p.locked_fields or []):
                continue
            a = p.attributes or {}
            name = (p.aliases or [p.title])[0]
            new_ids, _ = guess_categories(SimpleNamespace(species=a.get("species")), a.get("line"), name, cats, FLOWERS_PARSE)
            old = list((await db.execute(select(ProductCategory.category_id).where(ProductCategory.product_id == p.id))).scalars())
            if set(old) == set(new_ids):
                continue
            moved += 1
            print(f"#{p.id} {p.title}: {', '.join(by_id.get(i, '?') for i in old) or '—'} → "
                  f"{', '.join(by_id.get(i, '?') for i in new_ids) or 'без категории'}")
            await db.execute(delete(ProductCategory).where(ProductCategory.product_id == p.id))
            for i, cid in enumerate(new_ids):
                db.add(ProductCategory(product_id=p.id, category_id=cid, is_primary=i == 0))
        await db.flush()
        other = top.get("Прочее")
        if other:
            left = (await db.execute(select(func.count()).select_from(ProductCategory)
                                     .where(ProductCategory.category_id == other.id))).scalar()
            if left:
                print(f"«Прочее» оставлено: в нём {left} карточек с ручной категорией")
            else:
                await db.delete(other)
                print("удалить: Прочее")
        print(f"перенесено карточек: {moved} из {len(prods)}")
        if not apply:
            await db.rollback()
            return print("ничего не изменено — запустите с --apply")
        await db.commit()
        await invalidate_catalog(t.id)
        print("готово")


async def cleanup_crm(apply: bool):
    from sqlalchemy import delete, func

    from app.models import AuditLog, Customer, EmailToken, NotificationLog, Order, Session

    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant).with_for_update())).scalar_one()
        n_o = (await db.execute(select(func.count()).select_from(Order).where(Order.tenant_id == t.id))).scalar()
        n_c = (await db.execute(select(func.count()).select_from(Customer).where(Customer.tenant_id == t.id))).scalar()
        print(f"заказов: {n_o}, клиентов: {n_c}")
        if not apply:
            return print("ничего не удалено — запустите с --apply")
        await db.execute(delete(NotificationLog).where(NotificationLog.tenant_id == t.id, NotificationLog.kind.like("order%")))
        await db.execute(delete(Order).where(Order.tenant_id == t.id))
        await db.execute(delete(Session).where(Session.tenant_id == t.id, Session.subject_type == "customer"))
        await db.execute(delete(EmailToken).where(EmailToken.tenant_id == t.id))
        await db.execute(delete(Customer).where(Customer.tenant_id == t.id))  # способы входа и заметки — каскадом
        t.settings = {**(t.settings or {}), "order_seq": 0}
        db.add(AuditLog(tenant_id=t.id, staff_user_id=None, action="crm.cleanup", entity="tenant", entity_id=str(t.id),
                        data={"orders": n_o, "customers": n_c}))
        await db.commit()
        print("готово: заказы и клиенты удалены, следующий заказ — №1")


async def grant_owner(tg_id: str):
    from app.auth.staff_link import grant_access
    from app.core.audit import audit
    from app.models import AuthIdentity, Customer

    async with SessionLocal() as db:
        tenant = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one()
        provider, uid = ("email", tg_id.strip().lower()) if "@" in tg_id else ("telegram", tg_id)
        ident = (await db.execute(select(AuthIdentity).where(
            AuthIdentity.tenant_id == tenant.id, AuthIdentity.provider == provider, AuthIdentity.provider_uid == uid))).scalar_one_or_none()
        if not ident:
            sys.exit("Нет аккаунта с такой почтой или Telegram ID — сначала зарегистрируйтесь на сайте")
        u = await grant_access(db, await db.get(Customer, ident.customer_id), "owner")
        await audit(db, tenant.id, None, "staff.grant_cli", "staff", u.id, {"role": "owner"})
        await db.commit()
        print("ok: владелец, вход — кнопкой «Управление» на сайте")


async def reset_access(tg_id: str, apply: bool):
    import secrets

    from sqlalchemy import delete

    from app.models import AuditLog, Session

    async with SessionLocal() as db:
        t = (await db.execute(select(Tenant).where(Tenant.slug == settings.default_tenant))).scalar_one()
        staff = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == t.id))).scalars())
        print(f"сотрудников сейчас: {len(staff)} — будут удалены; владелец: Telegram ID {tg_id}")
        if not apply:
            return print("ничего не изменено — запустите с --apply")
        await db.execute(delete(Session).where(Session.tenant_id == t.id, Session.subject_type == "staff"))
        await db.execute(delete(StaffUser).where(StaffUser.tenant_id == t.id))
        db.add(StaffUser(tenant_id=t.id, email=f"tg{tg_id}@staff.local", name="", role="owner", telegram_id=int(tg_id),
                         password_hash=hash_password(secrets.token_urlsafe(32)), is_active=True))
        db.add(AuditLog(tenant_id=t.id, staff_user_id=None, action="staff.reset_access", entity="tenant", entity_id=str(t.id),
                        data={"removed": len(staff), "owner_tg": tg_id}))
        await db.commit()
        print("готово: войдите на сайт или в Mini App через Telegram — аккаунт сразу станет владельцем")


async def photos_family(apply: bool):
    """Карточкам без своего фото — фото того же сорта (другой длины или линейки). Без --apply — только список."""
    from sqlalchemy.orm import selectinload

    from app.catalog import photos
    from app.models import Product

    async with SessionLocal() as db:
        ps = (await db.execute(select(Product).options(selectinload(Product.images)))).scalars().all()
        n = 0
        for p in ps:
            if photos.own(p):
                continue
            if await photos.borrow(db, p.tenant_id, p):
                n += 1
                print("  +", p.title)
        print(f"карточек получат фото сорта: {n}")
        if apply:
            await db.commit()
            print("сохранено")
        else:
            await db.rollback()


async def merge_duplicates(apply: bool):
    """Склеить дубли карточек (тот же вид, название, длина и фасовка) в самую старую: она сохраняет фото, правки,
    историю заказов; дубль удаляется. Заодно убрать «линейку» чужого вида (заголовок группы роз у статицы).
    Без --apply — только список."""
    from sqlalchemy import delete, update
    from sqlalchemy.orm import selectinload

    from app.catalog import photos
    from app.models import Cart, MatchMemory, OrderItem, PriceItem, PriceRow, Product, SupplyMark

    ext = FLOWERS_PARSE
    async with SessionLocal() as db:
        ps = (await db.execute(select(Product).options(selectinload(Product.images)).order_by(Product.id))).scalars().all()
        # 1) чужая линейка
        fixed = 0
        for p in ps:
            a = dict(p.attributes or {})
            line, sp = a.get("line") or "", a.get("species")
            if line and sp:
                g = ext.classify(line, line)[0]
                if g and g != sp:
                    a["line"] = ""
                    p.attributes = a
                    fixed += 1
        print(f"чужая линейка убрана у {fixed} карточек")
        # 2) дубли
        groups: dict[tuple, list] = {}
        for p in ps:
            a = p.attributes or {}
            nn = a.get("name_norm")
            if nn:
                groups.setdefault((p.tenant_id, a.get("species") or "", nn,
                                   p.stem_length_cm or 0, p.pack_qty or 0), []).append(p)
        merged = 0
        for key, g in groups.items():
            if len(g) < 2:
                continue
            keep = g[0]
            kl = (keep.attributes or {}).get("line") or ""
            # разные линейки (плантации) — разные товары; пустая линейка совместима с любой
            lines = {(x.attributes or {}).get("line") or "" for x in g} - {""}
            if len(lines) > 1:  # несколько плантаций — склеиваем только одинаковые линейки
                dups = [d for d in g[1:] if ((d.attributes or {}).get("line") or "") == kl]
            else:
                dups = g[1:]
            if not dups:
                continue
            print(f"  {keep.title} [{keep.id}] ← {', '.join(str(d.id) for d in dups)}")
            for d in dups:
                if d.is_active and not keep.is_active:
                    keep.is_active = True
                if not photos.own(keep) and photos.own(d):
                    photos.share(photos.own(d), keep)
                keep_versions = set((await db.execute(select(PriceItem.version_id).where(PriceItem.product_id == keep.id))).scalars())
                await db.execute(delete(PriceItem).where(PriceItem.product_id == d.id, PriceItem.version_id.in_(keep_versions or {0})))
                await db.execute(update(PriceItem).where(PriceItem.product_id == d.id).values(product_id=keep.id))
                await db.execute(update(OrderItem).where(OrderItem.product_id == d.id).values(product_id=keep.id))
                await db.execute(update(PriceRow).where(PriceRow.match_product_id == d.id).values(match_product_id=keep.id))
                await db.execute(update(MatchMemory).where(MatchMemory.product_id == d.id).values(product_id=keep.id))
                if (await db.execute(select(SupplyMark.id).where(SupplyMark.product_id == keep.id))).first():
                    await db.execute(delete(SupplyMark).where(SupplyMark.product_id == d.id))
                else:
                    await db.execute(update(SupplyMark).where(SupplyMark.product_id == d.id).values(product_id=keep.id))
                for c in (await db.execute(select(Cart))).scalars():
                    for f in ("lines", "pre_lines"):
                        ls = getattr(c, f) or []
                        if any(x.get("id") == d.id for x in ls):
                            setattr(c, f, [{**x, "id": keep.id} if x.get("id") == d.id else x for x in ls])
                keep.aliases = list(dict.fromkeys([*(keep.aliases or []), *(d.aliases or [])]))[-20:]
                await db.flush()
                await db.delete(d)
                merged += 1
        print(f"дублей склеено: {merged}")
        if apply:
            await db.commit()
            from app.catalog.admin import invalidate_catalog
            for t in {p.tenant_id for p in ps}:
                await invalidate_catalog(t)
            print("сохранено")
        else:
            await db.rollback()


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["help"]
    if cmd == "init-tenant":
        asyncio.run(init_tenant(" ".join(a for a in args if not a.startswith("--")), "--flowers" in args))
    elif cmd == "site":
        asyncio.run(site_cmd(args))
    elif cmd == "setup-key":
        asyncio.run(setup_key())
    elif cmd == "create-staff" and len(args) >= 2:
        asyncio.run(create_staff(*args[:3]))
    elif cmd == "import-price" and args:
        asyncio.run(import_price(args[0]))
    elif cmd == "telegram-setup":
        asyncio.run(telegram_setup())
    elif cmd == "staff-telegram" and len(args) == 2:
        asyncio.run(staff_telegram(*args))
    elif cmd == "grant-owner" and len(args) == 1 and (args[0].isdigit() or "@" in args[0]):
        asyncio.run(grant_owner(args[0]))
    elif cmd == "reset-access" and args and args[0].isdigit():
        asyncio.run(reset_access(args[0], "--apply" in args))
    elif cmd == "cleanup-crm":
        asyncio.run(cleanup_crm("--apply" in args))
    elif cmd == "restructure-categories":
        asyncio.run(restructure_categories("--apply" in args))
    elif cmd == "photos-family":
        asyncio.run(photos_family("--apply" in args))
    elif cmd == "images-md":
        from app.catalog.images import backfill_md

        asyncio.run(backfill_md("--apply" in args))
    elif cmd == "merge-duplicates":
        asyncio.run(merge_duplicates("--apply" in args))
    elif cmd == "recategorize":
        asyncio.run(recategorize("--apply" in args))
    else:
        print(__doc__)
