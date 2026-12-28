from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from app.auth.service import bearer, issue_session, revoke_all
from app.core.audit import audit
from app.core.deps import DB, CurrentStaff, CurrentTenant, clear_hits, hit, hits, rate_limit
from app.core.security import utcnow, verify_password
from app.models import StaffUser

router = APIRouter(prefix="/api/admin/auth", tags=["admin-auth"])


class StaffLoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


def staff_out(u: StaffUser) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": u.role}


@router.post("/login", dependencies=[rate_limit("staff-login", 8, 300)])
async def staff_login(body: StaffLoginIn, request: Request, db: DB, tenant: CurrentTenant):
    from app.core.config import settings

    if not settings.staff_password_login:
        raise HTTPException(403, "Вход по паролю отключён — войдите на сайте своим аккаунтом (Telegram, VK, email)")
    fails = f"staff-login-fail:{tenant.id}:{body.email.lower()}"
    if await hits(fails) >= 10:  # перебор пароля сотрудника с многих IP
        raise HTTPException(429, "Слишком много неверных паролей — подождите 15 минут")
    u = (await db.execute(select(StaffUser).where(
        StaffUser.tenant_id == tenant.id, StaffUser.email == body.email.lower(),
    ))).scalar_one_or_none()
    if not u or not u.is_active or not verify_password(u.password_hash, body.password):
        await hit(fails, 11, 900)
        await audit(db, tenant.id, None, "staff.login_failed", data={"email": body.email.lower()}, request=request)
        await db.commit()
        raise HTTPException(401, "Неверный email или пароль")
    await clear_hits(fails)
    u.last_login_at = utcnow()
    token = await issue_session(db, request, tenant, "staff", u.id)
    await audit(db, tenant.id, u.id, "staff.login", request=request)
    await db.commit()
    await _remember(u, request)
    return {"token": token, "user": staff_out(u)}


async def _remember(u: StaffUser, request: Request) -> None:
    """Знакомое устройство сотрудника: вход через бота с него не потребует кнопки в Telegram (app.auth.bot_guard)."""
    from app.auth import bot_guard

    await bot_guard.remember("s", u.id, request.headers.get("x-device"))


@router.get("/me")
async def staff_me(user: CurrentStaff):
    from app.orders import team as _team

    return staff_out(user) | {"perms": sorted(p if (p := getattr(user, "_perms", None)) is not None else _team.role_perms(None, user.role))}


# ---------- Свой аккаунт ----------
from app.core.deps import StaffAdmin  # noqa: E402
from app.core.security import hash_password  # noqa: E402

from app.orders import team  # noqa: E402
from app.orders.team import ROLES  # noqa: E402


class MeIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    email: EmailStr | None = None
    telegram_id: str | None = Field(default=None, max_length=20)
    current_password: str | None = Field(default=None, max_length=128)
    new_password: str | None = Field(default=None, min_length=10, max_length=128)
    notify: bool | None = None  # получать заказы в Telegram (берётся Telegram аккаунта сайта)


async def _email_taken(db, tenant_id: int, email: str, except_id: int) -> bool:
    return (await db.execute(select(StaffUser.id).where(
        StaffUser.tenant_id == tenant_id, StaffUser.email == email, StaffUser.id != except_id))).first() is not None


def _tg_id(v: str | None):
    v = (v or "").strip()
    if not v:
        return None
    if not v.lstrip("-").isdigit():
        raise HTTPException(422, "Telegram ID — это число (бот присылает его по команде /id)")
    return int(v)


def staff_full(u: StaffUser) -> dict:
    return {**staff_out(u), "telegram_id": str(u.telegram_id) if u.telegram_id else None, "is_active": u.is_active,
            "last_login_at": u.last_login_at, "role_label": ROLES.get(u.role, u.role)}


async def _account(db, user: StaffUser) -> dict:
    from app.models import Customer as _C

    c = await db.get(_C, user.customer_id) if user.customer_id else None
    perms = sorted(p if (p := getattr(user, "_perms", None)) is not None else team.role_perms(None, user.role))
    return staff_full(user) | {"account": (c.name or c.email or c.phone or f"#{c.id}") if c else None, "perms": perms}


@router.get("/account")
async def my_account(db: DB, user: CurrentStaff):
    return await _account(db, user)


@router.patch("/account", dependencies=[rate_limit("staff-account", 20, 300)])
async def update_account(body: MeIn, request: Request, db: DB, tenant: CurrentTenant, user: CurrentStaff):
    """Смена имени, email, Telegram ID и пароля. Email и пароль — только с текущим паролем."""
    sensitive = body.email is not None and body.email.lower() != user.email or body.new_password
    if sensitive and (not body.current_password or not verify_password(user.password_hash, body.current_password)):
        raise HTTPException(403, "Неверный текущий пароль")
    if body.name is not None:
        user.name = body.name.strip()
    if body.email is not None and body.email.lower() != user.email:
        if await _email_taken(db, tenant.id, body.email.lower(), user.id):
            raise HTTPException(409, "Этот email уже занят другим сотрудником")
        user.email = body.email.lower()
    if body.telegram_id is not None:
        user.telegram_id = _tg_id(body.telegram_id)
    if body.notify is not None:
        if body.notify:
            from app.models import AuthIdentity

            tg = (await db.execute(select(AuthIdentity.provider_uid).where(
                AuthIdentity.customer_id == user.customer_id, AuthIdentity.provider == "telegram"))).scalars().first() \
                if user.customer_id else None
            if not tg:
                raise HTTPException(422, "Войдите на сайт через Telegram (или напишите боту /start) — тогда заказы будут приходить вам в Telegram")
            user.telegram_id = int(tg)
        else:
            user.telegram_id = None
    if body.new_password:
        user.password_hash = hash_password(body.new_password)
        # сменили пароль — остальные сессии админки закрываются (текущая остаётся)
        await revoke_all(db, tenant.id, "staff", user.id, keep_token=bearer(request))
    await audit(db, tenant.id, user.id, "staff.account", "staff", user.id,
                {"email": body.email is not None, "password": bool(body.new_password)}, request)
    await db.commit()
    return await _account(db, user)


# ---------- Сотрудники (владелец/администратор) ----------

class StaffIn(BaseModel):
    email: EmailStr
    name: str = Field(default="", max_length=200)
    role: str = Field(pattern="^(developer|owner|admin|manager|purchasing|storekeeper)$")
    password: str = Field(min_length=10, max_length=128)
    telegram_id: str | None = Field(default=None, max_length=20)


class StaffPatch(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    role: str | None = Field(default=None, pattern="^(developer|owner|admin|manager|purchasing|storekeeper)$")
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=128)
    telegram_id: str | None = Field(default=None, max_length=20)


staff_admin = APIRouter(prefix="/api/admin/staff", tags=["admin-staff"])


@staff_admin.get("")
async def list_staff(db: DB, tenant: CurrentTenant, user: CurrentStaff):
    from app.models import Customer as _C

    rows = list((await db.execute(select(StaffUser).where(StaffUser.tenant_id == tenant.id).order_by(StaffUser.id))).scalars())
    names = {c.id: c.name or c.email or c.phone or f"#{c.id}" for c in (await db.execute(
        select(_C).where(_C.id.in_([u.customer_id for u in rows if u.customer_id])))).scalars()}
    return {"items": [staff_full(u) | {"customer_id": u.customer_id, "account": names.get(u.customer_id)} for u in rows],
            "roles": ROLES, "me": user.id}


@staff_admin.post("")
async def create_staff(body: StaffIn, request: Request, db: DB, tenant: CurrentTenant, user: StaffAdmin):
    if not team.can_touch(user.role, body.role):
        raise HTTPException(403, "Недостаточно прав, чтобы назначить эту роль")
    if await _email_taken(db, tenant.id, body.email.lower(), 0):
        raise HTTPException(409, "Сотрудник с таким email уже есть")
    u = StaffUser(tenant_id=tenant.id, email=body.email.lower(), name=body.name.strip(), role=body.role,
                  password_hash=hash_password(body.password), telegram_id=_tg_id(body.telegram_id))
    db.add(u)
    await db.flush()
    await audit(db, tenant.id, user.id, "staff.create", "staff", u.id, {"email": u.email, "role": u.role}, request)
    await db.commit()
    return staff_full(u)


@staff_admin.patch("/{sid}")
async def patch_staff(sid: int, body: StaffPatch, request: Request, db: DB, tenant: CurrentTenant, user: StaffAdmin):
    u = await db.get(StaffUser, sid)
    if not u or u.tenant_id != tenant.id:
        raise HTTPException(404, "Сотрудник не найден")
    if not team.can_touch(user.role, u.role) or not team.can_touch(user.role, body.role):
        raise HTTPException(403, "Недостаточно прав, чтобы менять этого сотрудника")
    if u.id == user.id and (body.is_active is False or (body.role and body.role != u.role)):
        raise HTTPException(409, "Нельзя отключить себя или сменить свою роль")
    if body.name is not None:
        u.name = body.name.strip()
    if body.role is not None:
        u.role = body.role
    if body.is_active is not None:
        u.is_active = body.is_active
    if body.telegram_id is not None:
        u.telegram_id = _tg_id(body.telegram_id)
    if body.password:
        u.password_hash = hash_password(body.password)
    if body.password or body.is_active is False:
        # новый пароль или отключение — старые сессии не действуют (свою текущую не закрываем)
        await revoke_all(db, tenant.id, "staff", u.id, keep_token=bearer(request) if u.id == user.id else None)
    await audit(db, tenant.id, user.id, "staff.edit", "staff", u.id,
                body.model_dump(exclude_none=True, exclude={"password"}) | {"password": bool(body.password)}, request)
    await db.commit()
    return staff_full(u)


# ---------- Единый вход: клиентский аккаунт ↔ сотрудник ----------
from app.core.deps import CurrentCustomer  # noqa: E402
from app.core.security import token_hash  # noqa: E402
from app.models import Customer, Session  # noqa: E402


class LinkIn(BaseModel):
    customer_token: str = Field(max_length=200)


@router.get("/link")
async def link_status(db: DB, user: CurrentStaff):
    if not user.customer_id and user.telegram_id:  # автопривязка: аккаунт сайта с тем же Telegram ID
        from app.auth.staff_link import staff_for_customer
        from app.models import AuthIdentity

        ident = (await db.execute(select(AuthIdentity).where(
            AuthIdentity.tenant_id == user.tenant_id, AuthIdentity.provider == "telegram",
            AuthIdentity.provider_uid == str(user.telegram_id)))).scalar_one_or_none()
        if ident:
            c = await db.get(Customer, ident.customer_id)
            if await staff_for_customer(db, c) is user:
                await db.commit()
    c = await db.get(Customer, user.customer_id) if user.customer_id else None
    return {"linked": bool(c), "customer": {"id": c.id, "name": c.name, "email": c.email, "phone": c.phone} if c else None}


@router.post("/link")
async def link_customer(body: LinkIn, request: Request, db: DB, tenant: CurrentTenant, user: CurrentStaff):
    """Привязать клиентский аккаунт, в который вы вошли на сайте в этом же браузере.
    Привязка только явная: доказательство — действующие сессии и сотрудника, и клиента."""
    s = (await db.execute(select(Session).where(Session.token_hash == token_hash(body.customer_token)))).scalar_one_or_none()
    if not s or s.subject_type != "customer" or s.tenant_id != tenant.id or s.expires_at < utcnow():
        raise HTTPException(422, "Сначала войдите на сайте как покупатель (например через Telegram) в этом же браузере")
    other = (await db.execute(select(StaffUser).where(StaffUser.customer_id == s.subject_id, StaffUser.id != user.id))).scalar_one_or_none()
    if other:
        raise HTTPException(409, "Этот аккаунт уже привязан к другому сотруднику")
    user.customer_id = s.subject_id
    await audit(db, tenant.id, user.id, "staff.link_customer", "customer", s.subject_id, None, request)
    await db.commit()
    return await link_status(db, user)


@router.delete("/link")
async def unlink_customer(request: Request, db: DB, tenant: CurrentTenant, user: CurrentStaff):
    user.customer_id = None
    await audit(db, tenant.id, user.id, "staff.unlink_customer", "staff", user.id, None, request)
    await db.commit()
    return {"linked": False, "customer": None}


@router.post("/switch", dependencies=[rate_limit("staff-switch", 20, 300)])
async def switch_to_admin(request: Request, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    """Кнопка «Управление магазином» в профиле: вход в админку по уже выполненному входу на сайте."""
    from app.auth.staff_link import staff_for_customer

    u = await staff_for_customer(db, customer)
    if not u:
        raise HTTPException(403, "Нет доступа к управлению")
    u.last_login_at = utcnow()
    token = await issue_session(db, request, tenant, "staff", u.id)
    await audit(db, tenant.id, u.id, "staff.login", data={"via": "customer_account"}, request=request)
    await db.commit()
    await _remember(u, request)
    return {"token": token, "user": staff_out(u)}


# ---------- Приглашения сотрудников (одноразовая ссылка) ----------
import json  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.deps import get_redis  # noqa: E402
from app.core.security import new_token  # noqa: E402

INVITE_TTL = 7 * 86400


class InviteIn(BaseModel):
    role: str = Field(pattern="^(developer|owner|admin|manager|purchasing|storekeeper)$")


@staff_admin.post("/invites")
async def create_invite(body: InviteIn, request: Request, db: DB, tenant: CurrentTenant, user: StaffAdmin):
    """Ссылка-приглашение: человек открывает её, входит на сайте своим аккаунтом — и становится сотрудником."""
    if not team.can_touch(user.role, body.role):
        raise HTTPException(403, "Недостаточно прав, чтобы пригласить с этой ролью")
    token = new_token()
    await get_redis().set(f"invite:{token_hash(token)}", json.dumps({"t": tenant.id, "role": body.role, "by": user.id}), ex=INVITE_TTL)
    await audit(db, tenant.id, user.id, "staff.invite", data={"role": body.role}, request=request)
    await db.commit()
    return {"url": settings.public_url.rstrip("/") + f"/invite/{token}", "role_label": ROLES[body.role], "days": INVITE_TTL // 86400}


invite_router = APIRouter(prefix="/api/staff-invite", tags=["staff-invite"])


async def _invite(token: str, tenant) -> dict:
    raw = await get_redis().get(f"invite:{token_hash(token)}")
    data = json.loads(raw) if raw else None
    if not data or data["t"] != tenant.id:
        raise HTTPException(404, "Приглашение не найдено или уже использовано")
    return data


@invite_router.get("/{token}", dependencies=[rate_limit("invite", 30, 300)])
async def invite_info(token: str, tenant: CurrentTenant):
    d = await _invite(token, tenant)
    return {"role": d["role"], "role_label": ROLES[d["role"]], "shop": tenant.title}


@invite_router.post("/{token}/accept", dependencies=[rate_limit("invite", 30, 300)])
async def invite_accept(token: str, request: Request, db: DB, tenant: CurrentTenant, customer: CurrentCustomer):
    from app.auth.staff_link import grant_access, staff_for_customer

    d = await _invite(token, tenant)
    if not await get_redis().delete(f"invite:{token_hash(token)}"):  # одноразовое: второй раз не сработает
        raise HTTPException(404, "Приглашение уже использовано")
    cur = await staff_for_customer(db, customer, link=False)
    # приглашение никогда не понижает: остаётся более высокая из ролей
    role = d["role"] if not cur or team.RANK[d["role"]] <= team.RANK.get(cur.role, 9) else cur.role
    u = await grant_access(db, customer, role)
    await audit(db, tenant.id, d["by"], "staff.invite_accept", "staff", u.id, {"role": role, "customer": customer.id}, request)
    await db.commit()
    return {"ok": True, "role": u.role, "role_label": ROLES[u.role]}




# ---------- Telegram сотрудника: привязка и вход через бота сотрудников ----------
import secrets  # noqa: E402

from app.core import integrations  # noqa: E402
from app.core.security import TelegramAuthError, verify_webapp_init_data  # noqa: E402

LINK_TTL = 900


async def _bot_username() -> str:
    cfg = await integrations.get()
    # без отдельного бота сотрудников — клиентский; его имя сверяем с Telegram (имя в .env могло устареть)
    name = cfg.username("staff") if cfg.staff_bot else await integrations.client_username()
    if not name:
        raise HTTPException(422, "Telegram-бот не подключён: Настройки → Telegram")
    return name


@router.post("/telegram-link", dependencies=[rate_limit("staff-tglink", 10, 300)])
async def telegram_link(user: CurrentStaff):
    """Ссылка «открой бота и нажми Старт» — бот запишет ваш Telegram в профиль. Живёт 15 минут."""
    name = await _bot_username()
    code = secrets.token_urlsafe(18)
    await get_redis().set(f"tg:link:{code}", user.id, ex=LINK_TTL)
    return {"url": f"https://t.me/{name}?start=link_{code}", "bot": name, "code": code, "ttl": LINK_TTL}


class TgWebAppIn(BaseModel):
    init_data: str = Field(max_length=8192)


async def _login_staff(db, request: Request, tenant, u: StaffUser, via: str) -> dict:
    u.last_login_at = utcnow()
    token = await issue_session(db, request, tenant, "staff", u.id)
    await audit(db, tenant.id, u.id, "staff.login", data={"via": via}, request=request)
    await db.commit()
    await _remember(u, request)
    return {"token": token, "user": staff_out(u)}


async def _staff_by_tg(db, tenant, tg_id) -> StaffUser | None:
    return (await db.execute(select(StaffUser).where(
        StaffUser.tenant_id == tenant.id, StaffUser.telegram_id == int(tg_id), StaffUser.is_active))).scalars().first()


@router.post("/telegram", dependencies=[rate_limit("staff-tg", 20, 300)])
async def telegram_webapp_login(body: TgWebAppIn, request: Request, db: DB, tenant: CurrentTenant):
    """Вход в админку из Mini App бота сотрудников (кнопка «Админка»): initData подписана токеном бота."""
    from app.core.config import settings

    cfg = await integrations.get()
    data = None
    for token in dict.fromkeys(t for t in (cfg.staff_token, cfg.tg_token) if t):
        try:
            data = verify_webapp_init_data(body.init_data, token, settings.telegram_initdata_max_age)
            break
        except TelegramAuthError:
            continue
    if not data:
        raise HTTPException(401, "Не удалось проверить данные Telegram")
    u = await _staff_by_tg(db, tenant, data["user"]["id"])
    if not u:
        raise HTTPException(403, "Этот Telegram не подключён ни к одному сотруднику")
    return await _login_staff(db, request, tenant, u, "telegram_webapp")


TG_LOGIN_TTL = 180


@router.post("/tg-login", dependencies=[rate_limit("staff-tglogin", 10, 300)])
async def tg_login_start(request: Request, tenant: CurrentTenant):
    """Вход на другом устройстве: сайт показывает ссылку на бота и код сверки, сотрудник подтверждает вход в боте.
    На знакомое устройство (здесь уже входили) — сессия сразу; на новое — бот присылает кнопку «Открыть управление»
    с одноразовой ссылкой, и вход происходит там, где её нажали (защита от подсунутой ссылки, app.auth.bot_guard)."""
    import time

    from app.auth import bot_guard
    from app.auth.router import device_of

    name = await _bot_username()
    code = secrets.token_urlsafe(24)
    pin = bot_guard.new_pin()
    await get_redis().set(f"tg:login:{code}", json.dumps({
        "t": tenant.id, "s": "wait", "pin": pin, "ts": time.time(),
        "dev": device_of(request.headers.get("user-agent") or ""),
        "dev_id": bot_guard.device_ok(request.headers.get("x-device"))}), ex=TG_LOGIN_TTL)
    return {"url": f"https://t.me/{name}?start=login_{code}", "bot": name, "code": code, "ttl": TG_LOGIN_TTL, "pin": pin}


def tg_login_state(raw) -> dict | None:
    try:
        st = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return st if isinstance(st, dict) else None


async def _tg_alert(u: StaffUser, st: dict, request: Request, was: bool) -> None:
    from app.auth import bot_guard
    from app.auth.router import device_of

    if not was and st.get("uid"):
        bot_guard.login_alert(st.get("bot") or "staff", st["uid"], device_of(request.headers.get("user-agent") or ""),
                              "s:outall", "в управление")


@router.post("/tg-login/{code}", dependencies=[rate_limit("staff-tgpoll", 150, 300)])
async def tg_login_poll(code: str, request: Request, db: DB, tenant: CurrentTenant):
    from app.auth import bot_guard

    r = get_redis()
    raw = await r.get(f"tg:login:{code}") if len(code) <= 64 else None
    st = tg_login_state(raw) if raw is not None else None
    if not st or st.get("t") != tenant.id:
        raise HTTPException(410, "Ссылка для входа устарела — обновите страницу")
    if st["s"] == "wait":
        return {"pending": True}
    if not await r.delete(f"tg:login:{code}"):  # одноразово: два опроса не получат две сессии
        return {"pending": True}
    if st["s"] == "no":
        raise HTTPException(410, "Вход отменён в Telegram" if st.get("why") == "notme"
                            else "Код не совпал — вход отменён. Начните заново")
    if st["s"] == "away":
        return {"elsewhere": True}
    u = await db.get(StaffUser, int(st.get("sid") or 0))
    if not u or not u.is_active or u.tenant_id != tenant.id:
        raise HTTPException(403, "Доступ закрыт")
    was = await bot_guard.is_known("s", u.id, request.headers.get("x-device"))
    out = await _login_staff(db, request, tenant, u, "telegram_bot")
    await _tg_alert(u, st, request, was)
    return out


class HandoffIn(BaseModel):
    token: str = Field(max_length=100)


@router.post("/tg-handoff", dependencies=[rate_limit("staff-handoff", 20, 300)])
async def tg_handoff(body: HandoffIn, request: Request, db: DB, tenant: CurrentTenant):
    """Кнопка «Открыть управление» из бота: вход на устройстве, где её нажали (у владельца Telegram)."""
    from app.auth import bot_guard

    d = await bot_guard.handoff_take(body.token)
    if not d or d.get("t") != tenant.id or d.get("kind") != "staff":
        raise HTTPException(410, "Ссылка устарела или уже использована — войдите заново")
    u = await db.get(StaffUser, int(d.get("sid") or 0))
    if not u or not u.is_active or u.tenant_id != tenant.id:
        raise HTTPException(403, "Доступ закрыт")
    was = await bot_guard.is_known("s", u.id, request.headers.get("x-device"))
    out = await _login_staff(db, request, tenant, u, "telegram_handoff")
    await _tg_alert(u, d, request, was)
    return out
