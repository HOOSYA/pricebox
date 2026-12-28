"""Аккаунт клиента и способы входа.

Один человек — один аккаунт (Customer). Способы входа (AuthIdentity) — почта, Telegram, VK, MAX — лишь ключи к нему.

Правила, которые защищают от дублей:
  • известный способ входа → вход в его аккаунт;
  • новый способ входа без сессии → аккаунт молча НЕ создаётся: выдаётся «билет» (ticket), и человек выбирает —
    «Создать аккаунт» или «У меня уже есть аккаунт» (входит старым способом, и новый привязывается к нему);
  • привязка из профиля / с флагом link → новый способ входа добавляется к текущему аккаунту; если он уже был
    у другого аккаунта — аккаунты объединяются (человек доказал владение обоими), заказы сохраняются.
Основная почта и телефон аккаунта при привязке не меняются: контакты из VK и т. п. записываются как дополнительные.
"""
import json
import secrets

from fastapi import HTTPException, Request
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import expires_in, new_token, token_hash, utcnow
from app.models import AuthIdentity, Cart, Customer, Order, Session, Tenant

PROVIDER_FIELD = {"telegram": "Telegram", "vk": "ВКонтакте", "max": "MAX", "email": "Почта"}
TICKET_TTL = 20 * 60


async def issue_session(db: AsyncSession, request: Request, tenant: Tenant, subject_type: str, subject_id: int) -> str:
    token = new_token()
    ttl = (
        {"days": settings.session_ttl_days} if subject_type == "customer" else {"hours": settings.staff_session_ttl_hours}
    )
    db.add(Session(
        token_hash=token_hash(token), tenant_id=tenant.id, subject_type=subject_type, subject_id=subject_id,
        expires_at=expires_in(**ttl), ip=request.headers.get("x-real-ip") or (request.client.host if request.client else None),
        user_agent=(request.headers.get("user-agent") or "")[:300],
    ))
    return token


async def revoke_all(db: AsyncSession, tenant_id: int, subject_type: str, subject_id: int,
                    keep_token: str | None = None) -> None:
    """Выйти на всех устройствах (кроме текущего): после смены или сброса пароля старые сессии не действуют."""
    from sqlalchemy import delete

    q = delete(Session).where(Session.tenant_id == tenant_id, Session.subject_type == subject_type,
                              Session.subject_id == subject_id)
    if keep_token:
        q = q.where(Session.token_hash != token_hash(keep_token))
    await db.execute(q)


def bearer(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    return auth[7:].strip() if auth.lower().startswith("bearer ") else None


# ---------------- Контакты ----------------

def _norm(kind: str, value: str | None) -> str | None:
    if not value:
        return None
    value = str(value).strip()
    if kind == "email":
        value = value.lower()
        return value if "@" in value else None
    from app.customers.phone import normalize_phone

    return normalize_phone(value)


def add_contact(c: Customer, kind: str, value: str | None, source: str, verified: bool = True) -> None:
    """Дополнительный контакт. Если основной пуст — контакт становится основным; основной не перезаписывается."""
    value = _norm(kind, value)
    if not value:
        return
    if not getattr(c, kind):
        setattr(c, kind, value)
        return
    if getattr(c, kind) == value:
        return
    items = list(c.contacts or [])
    for it in items:
        if it.get("kind") == kind and it.get("value") == value:
            it["verified"] = it.get("verified") or verified
            break
    else:
        items.append({"kind": kind, "value": value, "source": source, "verified": verified})
    c.contacts = items[:20]


def absorb_profile(c: Customer, provider: str, profile: dict) -> None:
    """Данные провайдера заполняют пустое имя; почта и телефон — в основные (если пусто) или в дополнительные."""
    if profile.get("name") and not c.name:
        c.name = profile["name"].strip()[:200]
    add_contact(c, "email", profile.get("email"), provider)
    add_contact(c, "phone", profile.get("phone"), provider)


# ---------------- Поиск, создание, объединение ----------------

async def find_identity(db: AsyncSession, tenant: Tenant, provider: str, uid: str) -> AuthIdentity | None:
    return (await db.execute(select(AuthIdentity).where(
        AuthIdentity.tenant_id == tenant.id, AuthIdentity.provider == provider, AuthIdentity.provider_uid == uid,
    ))).scalar_one_or_none()


async def new_customer(db: AsyncSession, tenant: Tenant, name: str = "") -> Customer:
    from app.customers.access import new_status

    customer = Customer(tenant_id=tenant.id, name=(name or "").strip()[:200], access=new_status(tenant), contacts=[])
    db.add(customer)
    await db.flush()
    if customer.access == "pending":  # сотрудникам с правом «Одобрение» — карточка с кнопками
        from app.core.queue import try_enqueue

        # с задержкой: к моменту запуска регистрация уже сохранена (иначе задача её просто не найдёт)
        await try_enqueue("notify_access", customer.id, "new", _defer_by=5)
    return customer


async def _orders_count(db: AsyncSession, cid: int) -> int:
    return (await db.execute(select(func.count()).select_from(Order).where(Order.customer_id == cid))).scalar() or 0


async def pick_keep(db: AsyncSession, a: Customer, b: Customer) -> tuple[Customer, Customer]:
    """Какой аккаунт оставить при объединении: с заказами, затем более старый. Его почта остаётся основной."""
    na, nb = await _orders_count(db, a.id), await _orders_count(db, b.id)
    if na != nb:
        return (a, b) if na > nb else (b, a)
    return (a, b) if a.id < b.id else (b, a)


def _merge_lines(a: list, b: list) -> list:
    by = {int(x["id"]): dict(x) for x in a or [] if isinstance(x, dict) and "id" in x}
    for x in b or []:
        if isinstance(x, dict) and "id" in x:
            i = int(x["id"])
            by[i] = {**x, "qty": max(int(x.get("qty") or 0), int((by.get(i) or {}).get("qty") or 0))}
    return list(by.values())[:300]


async def merge_customers(db: AsyncSession, keep: Customer, drop: Customer) -> Customer:
    """Объединение двух аккаунтов одного человека: способы входа, заказы, сессии и корзина переходят в keep.
    Основные контакты keep не меняются — контакты drop становятся дополнительными."""
    from app.models import CustomerNote, StaffUser

    if keep.id == drop.id:
        return keep
    await db.execute(update(AuthIdentity).where(AuthIdentity.customer_id == drop.id).values(customer_id=keep.id))
    await db.execute(update(Order).where(Order.customer_id == drop.id).values(customer_id=keep.id))
    await db.execute(update(CustomerNote).where(CustomerNote.customer_id == drop.id).values(customer_id=keep.id))
    from app.customers import orgs  # ИП и адреса — до удаления drop, иначе каскад снёс бы членство/организацию
    from app.models import OrderMessage  # общий чат переезжает вместе с заказами

    await orgs.on_merge(db, keep, drop)

    await db.execute(update(OrderMessage).where(OrderMessage.customer_id == drop.id).values(customer_id=keep.id))
    # Привязка сотрудника переезжает на оставшийся аккаунт (если у него своей нет)
    if not (await db.execute(select(StaffUser.id).where(StaffUser.customer_id == keep.id))).first():
        await db.execute(update(StaffUser).where(StaffUser.customer_id == drop.id).values(customer_id=keep.id))
    else:
        await db.execute(update(StaffUser).where(StaffUser.customer_id == drop.id).values(customer_id=None))
    await db.execute(update(Session).where(Session.subject_type == "customer", Session.subject_id == drop.id)
                     .values(subject_id=keep.id))
    # Корзины складываются
    ck, cd = await db.get(Cart, keep.id), await db.get(Cart, drop.id)
    if cd:
        if ck:
            ck.lines = _merge_lines(ck.lines, cd.lines)
        else:
            db.add(Cart(customer_id=keep.id, tenant_id=keep.tenant_id, lines=cd.lines))
        await db.delete(cd)
    for f in ("name", "company"):
        if not getattr(keep, f) and getattr(drop, f):
            setattr(keep, f, getattr(drop, f))
    add_contact(keep, "email", drop.email, "merge")
    add_contact(keep, "phone", drop.phone, "merge")
    for it in drop.contacts or []:
        add_contact(keep, it.get("kind", "email"), it.get("value"), it.get("source") or "merge", bool(it.get("verified")))
    if drop.notes:
        keep.notes = "\n".join(x for x in (keep.notes, drop.notes) if x)
    if drop.access == "approved" and keep.access != "approved":  # доступ к ценам при объединении не теряется
        keep.access, keep.access_at = "approved", drop.access_at
    if not keep.manager_id and drop.manager_id:
        keep.manager_id = drop.manager_id
    keep.last_seen_at = max(filter(None, (keep.last_seen_at, drop.last_seen_at)), default=None)
    await db.flush()
    await db.delete(drop)
    await db.flush()
    return keep


async def attach(db: AsyncSession, tenant: Tenant, customer: Customer, provider: str, uid: str, profile: dict,
                 verified: bool = True) -> Customer:
    """Привязать способ входа к аккаунту. Если он был у другого аккаунта — объединить. Возвращает итоговый аккаунт."""
    ident = await find_identity(db, tenant, provider, uid)
    if ident and ident.customer_id != customer.id and verified and not ident.verified_at:
        # Чужая неподтверждённая почта (регистрация без подтверждения): владение ею ничем не доказано —
        # не объединяем, а забираем вход себе без пароля. Иначе зарегистрировавший чужую почту получил бы аккаунт владельца.
        ident.customer_id, ident.secret_hash = customer.id, None
        await db.flush()
    elif ident and ident.customer_id != customer.id:
        other = await db.get(Customer, ident.customer_id)
        await _guard_staff_merge(db, customer, other)
        keep, drop = await pick_keep(db, customer, other)
        customer = await merge_customers(db, keep, drop)
        await db.refresh(ident)
    if ident:
        ident.data = {**(ident.data or {}), **_clean(profile)}
        if verified and not ident.verified_at:
            ident.verified_at = utcnow()
    else:
        db.add(AuthIdentity(tenant_id=tenant.id, customer_id=customer.id, provider=provider, provider_uid=uid,
                            data=_clean(profile), verified_at=utcnow() if verified else None))
    absorb_profile(customer, provider, profile)
    customer.last_seen_at = utcnow()
    await db.flush()
    return customer


async def claim_email(db: AsyncSession, ident: AuthIdentity) -> None:
    """Владение почтой доказано ссылкой из письма. Если вход был не подтверждён, пароль к нему мог задать кто угодно
    (регистрация чужой почты заранее) — пароль и сессии аккаунта сбрасываются, пароль задаётся заново в профиле."""
    if ident.verified_at:
        return
    if ident.secret_hash:
        ident.secret_hash = None
        await revoke_sessions(db, ident.customer_id)
    ident.verified_at = utcnow()


async def revoke_sessions(db: AsyncSession, customer_id: int) -> None:
    await db.execute(delete(Session).where(Session.subject_type == "customer", Session.subject_id == customer_id))


async def _guard_staff_merge(db: AsyncSession, current: Customer, other: Customer) -> None:
    """Самостоятельная привязка (бот, VK, письмо) не объединяет с аккаунтом сотрудника.

    Подтверждение в боте или клик по письму делает тот, кому пришло сообщение, а сессию получает тот, кто начал
    привязку. Если ссылку подсунули сотруднику («нажмите, чтобы войти»), объединение отдало бы чужому аккаунту
    доступ к управлению магазином. Такие аккаунты объединяет разработчик в админке."""
    from app.auth.staff_link import staff_for_customer

    theirs = await staff_for_customer(db, other, link=False)
    if not theirs:
        return
    mine = await staff_for_customer(db, current, link=False)
    if mine and mine.id == theirs.id:
        return
    raise HTTPException(409, "Этот способ входа уже у аккаунта сотрудника магазина. Объединить аккаунты "
                             "может разработчик: Настройки → Пользователи.")


def _clean(profile: dict) -> dict:
    return {k: v for k, v in (profile or {}).items() if v not in (None, "")}


async def known(db: AsyncSession, tenant: Tenant, provider: str, uid: str, profile: dict) -> Customer | None:
    """Аккаунт по известному способу входа (данные провайдера обновляются), иначе None."""
    ident = await find_identity(db, tenant, provider, uid)
    if not ident:
        return None
    ident.data = {**(ident.data or {}), **_clean(profile)}
    ident.verified_at = ident.verified_at or utcnow()
    customer = await db.get(Customer, ident.customer_id)
    absorb_profile(customer, provider, {k: v for k, v in profile.items() if k == "name"})
    customer.last_seen_at = utcnow()
    return customer


async def login_with_identity(db: AsyncSession, tenant: Tenant, provider: str, uid: str, profile: dict,
                              current: Customer | None = None, verified: bool = True) -> Customer:
    """Найти или создать аккаунт сразу (без выбора). Используется ботом: написавший боту попадает в CRM,
    чтобы менеджер мог ему ответить. Дубль с аккаунтом сайта объединяется при привязке Telegram в профиле."""
    if current:
        return await attach(db, tenant, current, provider, uid, profile, verified)
    c = await known(db, tenant, provider, uid, profile)
    if c:
        return c
    c = await new_customer(db, tenant, profile.get("name") or "")
    return await attach(db, tenant, c, provider, uid, profile, verified)


# ---------------- Билет первого входа ----------------

def _mask_email(e: str) -> str:
    name, _, dom = e.partition("@")
    return (name[:2] + "•••" if len(name) > 2 else name[:1] + "•••") + "@" + dom


async def make_ticket(db: AsyncSession, tenant: Tenant, provider: str, uid: str, profile: dict,
                      verified: bool = True) -> dict:
    """Новый способ входа: запоминаем его на 20 минут и спрашиваем, создать аккаунт или войти в существующий."""
    from app.core.deps import get_redis

    t = secrets.token_urlsafe(24)
    await get_redis().set(f"auth:ticket:{t}", json.dumps({"t": tenant.id, "p": provider, "u": uid, "pr": _clean(profile),
                                                          "v": verified}), ex=TICKET_TTL)
    # Подсказка: подтверждённая почта/телефон провайдера уже есть у аккаунта — скорее всего, это тот же человек
    hint = None
    email, phone = _norm("email", profile.get("email")), _norm("phone", profile.get("phone"))
    if email or phone:
        conds = []
        if email:
            conds.append(func.lower(Customer.email) == email)
        if phone:
            conds.append(Customer.phone == phone)
        from sqlalchemy import or_

        if (await db.execute(select(Customer.id).where(Customer.tenant_id == tenant.id, or_(*conds)).limit(1))).first():
            hint = f"Похоже, у вас уже есть аккаунт с {'почтой ' + _mask_email(email) if email else 'этим телефоном'}."
    return {"status": "new", "ticket": t, "provider": provider, "provider_label": PROVIDER_FIELD.get(provider, provider),
            "name": profile.get("name") or "", "hint": hint}


async def take_ticket(tenant: Tenant, ticket: str) -> dict:
    from app.core.deps import get_redis

    raw = await get_redis().getdel(f"auth:ticket:{ticket}")
    d = json.loads(raw) if raw else None
    if not d or d["t"] != tenant.id:
        raise HTTPException(400, "Время на выбор истекло — войдите ещё раз")
    return d


async def complete(db: AsyncSession, tenant: Tenant, provider: str, uid: str, profile: dict,
                   current: Customer | None, link: bool, verified: bool = True) -> tuple[str, Customer | dict]:
    """Итог входа через провайдера:
       ("linked", customer) — привязан к текущему аккаунту; ("ok", customer) — вход; ("new", ticket) — выбор."""
    if link:
        if not current:
            raise HTTPException(401, "Войдите в аккаунт, чтобы привязать способ входа")
        return "linked", await attach(db, tenant, current, provider, uid, profile, verified)
    c = await known(db, tenant, provider, uid, profile)
    if c:
        return "ok", c
    return "new", await make_ticket(db, tenant, provider, uid, profile, verified)


async def identities_of(db: AsyncSession, customer: Customer) -> list[AuthIdentity]:
    return list((await db.execute(select(AuthIdentity).where(AuthIdentity.customer_id == customer.id)
                                  .order_by(AuthIdentity.id))).scalars())


def require_configured(ok: bool, what: str):
    if not ok:
        raise HTTPException(503, f"{what} не настроен на сервере")
