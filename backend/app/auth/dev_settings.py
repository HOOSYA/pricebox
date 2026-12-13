"""Настройки разработчика: почта (SMTP), правила доступа клиентов, права ролей. Только роль «Разработчик»."""
import logging

import aiosmtplib
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field

from app.auth.mailer import send_mail
from app.core import integrations
from app.core.audit import audit
from app.core.config import settings
from app.core.deps import DB, CurrentTenant, DevStaff, rate_limit
from app.core.security import utcnow
from app.customers import access
from app.orders import team

log = logging.getLogger("dev-settings")
router = APIRouter(prefix="/api/admin/dev", tags=["dev-settings"])

PRESETS = [
    {"id": "regru", "label": "reg.ru (почта на хостинге)", "host": "mail.hosting.reg.ru", "port": 465, "security": "ssl"},
    {"id": "yandex", "label": "Яндекс 360", "host": "smtp.yandex.ru", "port": 465, "security": "ssl"},
    {"id": "mailru", "label": "Mail.ru для бизнеса", "host": "smtp.mail.ru", "port": 465, "security": "ssl"},
    {"id": "gmail", "label": "Gmail / Google Workspace", "host": "smtp.gmail.com", "port": 465, "security": "ssl"},
]


def _save(tenant, key: str, value) -> None:
    if tenant.slug != settings.default_tenant:  # интеграции общие на сервер — живут в основном магазине
        raise HTTPException(422, "Эти настройки меняются в основном магазине")
    tenant.settings = {**(tenant.settings or {}), key: value}


# ---------------- Почта ----------------

def _smtp_out(stored: dict, cfg: integrations.Integrations) -> dict:
    return {
        "mode": stored.get("mode") or "builtin",
        "host": stored.get("host") or "", "port": stored.get("port") or 465, "security": stored.get("security") or "ssl",
        "user": stored.get("user") or "", "has_password": bool(stored.get("password")),
        "from_name": stored.get("from_name") or "Актуальный прайс", "from_email": stored.get("from_email") or "",
        "active": {"host": cfg.smtp_host, "port": cfg.smtp_port, "from": cfg.smtp_from,
                   "security": "ssl" if cfg.smtp_ssl else "starttls" if cfg.smtp_tls else "none",
                   "source": "admin" if stored.get("mode") == "external" and stored.get("host") else "server"},
        "presets": PRESETS,
        "can_store": bool(settings.secrets_key),
    }


@router.get("/smtp")
async def get_smtp(tenant: CurrentTenant, me: DevStaff):
    return _smtp_out(await integrations.stored_smtp(), await integrations.get())


class SmtpIn(BaseModel):
    mode: str = Field(pattern="^(builtin|external)$")
    host: str = Field(default="", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(default=465, ge=1, le=65535)
    security: str = Field(default="ssl", pattern="^(ssl|starttls|none)$")
    user: str = Field(default="", max_length=254)
    password: str | None = Field(default=None, max_length=256)  # None — оставить прежний
    from_name: str = Field(default="", max_length=120)
    from_email: EmailStr | None = None


@router.put("/smtp")
async def put_smtp(body: SmtpIn, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    old = dict((tenant.settings or {}).get("smtp") or {})
    if body.mode == "external" and not body.host:
        raise HTTPException(422, "Укажите адрес SMTP-сервера")
    if body.password and not settings.secrets_key:
        raise HTTPException(422, "На сервере не задан SECRETS_KEY — пароль сохранить нельзя")
    new = {"mode": body.mode, "host": body.host.strip().lower(), "port": body.port, "security": body.security,
           "user": body.user.strip(), "from_name": body.from_name.strip(),
           "from_email": (body.from_email or "").lower(),
           "password": integrations.encrypt(body.password) if body.password else old.get("password")}
    _save(tenant, "smtp", new)
    await audit(db, tenant.id, me.id, "settings.smtp", "tenant", tenant.id,
                {k: v for k, v in new.items() if k != "password"} | {"password_changed": bool(body.password)}, request)
    await db.commit()
    integrations.invalidate()
    return _smtp_out(new, await integrations.get())


class SmtpTestIn(BaseModel):
    to: EmailStr | None = None


@router.post("/smtp/check", dependencies=[rate_limit("smtp-test", 20, 300)])
async def check_smtp(me: DevStaff):
    """Подключиться и войти, ничего не отправляя."""
    cfg = await integrations.get()
    if not cfg.smtp_host:
        raise HTTPException(422, "Почта не настроена")
    try:
        smtp = aiosmtplib.SMTP(hostname=cfg.smtp_host, port=cfg.smtp_port, use_tls=cfg.smtp_ssl,
                               start_tls=cfg.smtp_tls and not cfg.smtp_ssl, timeout=15)
        await smtp.connect()
        if cfg.smtp_user:
            await smtp.login(cfg.smtp_user, cfg.smtp_password)
        await smtp.quit()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Не удалось: {type(e).__name__}: {str(e)[:200]}")
    return {"ok": True, "host": cfg.smtp_host, "login": bool(cfg.smtp_user)}


@router.post("/smtp/test", dependencies=[rate_limit("smtp-test", 20, 300)])
async def test_smtp(body: SmtpTestIn, me: DevStaff):
    """Тестовое письмо на указанный адрес (по умолчанию — себе). Отправляется сразу, ошибка видна здесь же."""
    to = body.to or me.email
    if not to or to.endswith(".local"):
        raise HTTPException(422, "Укажите адрес, куда отправить письмо")
    try:
        await send_mail(to, "Проверка почты",
                        "Это тестовое письмо из админки. Если оно пришло во «Входящие» — письма клиентам "
                        "(подтверждение email, восстановление пароля, уведомления) тоже доходят.")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Сервер не принял письмо: {type(e).__name__}: {str(e)[:200]}")
    return {"ok": True, "to": to}


# ---------------- Доступ клиентов ----------------

class AccessIn(BaseModel):
    email_verify: bool
    approval: bool
    notify_email: bool = True  # сообщать клиенту об одобрении письмом (если есть email)


@router.get("/access")
async def get_access(tenant: CurrentTenant, me: DevStaff):
    return {**access.settings_of(tenant), "email_ready": (await integrations.get()).email}


@router.put("/access")
async def put_access(body: AccessIn, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    old = access.settings_of(tenant)
    new = {**old, **body.model_dump()}
    if body.email_verify and not old.get("email_verify"):
        new["email_verify_since"] = utcnow().isoformat()  # уже зарегистрированных не блокируем
    if body.email_verify and not (await integrations.get()).email:
        raise HTTPException(422, "Сначала настройте почту — иначе письмо с подтверждением не уйдёт")
    _save(tenant, "access", new)
    await audit(db, tenant.id, me.id, "settings.access", "tenant", tenant.id, body.model_dump(), request)
    await db.commit()
    return {**new, "email_ready": (await integrations.get()).email}


# ---------------- Права ролей ----------------

def _perms_out(tenant) -> dict:
    return {
        "perms": [{"key": k, "label": v[0], "hint": v[1]} for k, v in team.PERMS.items()],
        "roles": [{"role": r, "label": team.ROLES[r], "perms": sorted(team.role_perms(tenant, r)),
                   "defaults": sorted(team.DEFAULT_PERMS[r]),
                   "custom": r in ((tenant.settings or {}).get("permissions") or {})} for r in team.EDITABLE_ROLES],
    }


@router.get("/permissions")
async def get_permissions(tenant: CurrentTenant, me: DevStaff):
    return _perms_out(tenant)


class PermsIn(BaseModel):
    roles: dict[str, list[str]]


@router.put("/permissions")
async def put_permissions(body: PermsIn, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    out = {}
    for role, perms in body.roles.items():
        if role not in team.EDITABLE_ROLES:
            raise HTTPException(422, f"Роль «{role}» не настраивается")
        bad = set(perms) - set(team.PERMS)
        if bad:
            raise HTTPException(422, f"Неизвестные права: {', '.join(sorted(bad))}")
        out[role] = {k: k in perms for k in team.PERMS}
    tenant.settings = {**(tenant.settings or {}), "permissions": {**((tenant.settings or {}).get("permissions") or {}), **out}}
    await audit(db, tenant.id, me.id, "settings.permissions", "tenant", tenant.id,
                {r: sorted(k for k, v in p.items() if v) for r, p in out.items()}, request)
    await db.commit()
    return _perms_out(tenant)


@router.delete("/permissions")
async def reset_permissions(request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    st = dict(tenant.settings or {})
    st.pop("permissions", None)
    tenant.settings = st
    await audit(db, tenant.id, me.id, "settings.permissions_reset", "tenant", tenant.id, {}, request)
    await db.commit()
    return _perms_out(tenant)


# ---------------- Вход и регистрация ----------------
# Значения по умолчанию — из .env (VK_CLIENT_ID, MAX_BOT_TOKEN, MAX_BOT_USERNAME). Сохранённое здесь их перекрывает:
# хранится в БД, секреты — зашифрованными (SECRETS_KEY). Файл .env приложение не переписывает: он принадлежит
# серверу, а контейнер с кодом не должен иметь права менять свои же секреты.

AUTH_METHODS = [
    ("email", "Почта", "Вход и регистрация по почте"),
    ("email_password", "Почта + пароль", "Классическая регистрация с паролем"),
    ("email_magic", "Вход по ссылке из письма", "Без пароля: ссылка на почту, действует 30 минут"),
    ("telegram", "Telegram", "Вход через бота: работает в любом браузере, домен боту не нужен"),
    ("telegram_widget", "Кнопка-виджет Telegram", "Нужна команда /setdomain у @BotFather; иначе виджет не войдёт"),
    ("vk", "VK ID", "Вход через ВКонтакте / Одноклассники / Mail"),
    ("vk_email", "VK: запрашивать почту", "Почта из VK сохраняется как дополнительная"),
    ("vk_phone", "VK: запрашивать телефон", "Нужен подтверждённый профиль бизнеса в VK ID"),
    ("max", "MAX", "Вход через бота MAX и в мини-приложении MAX"),
]


def _auth_out(stored: dict, cfg: integrations.Integrations, tg_name: str = "") -> dict:
    from app.auth.router import vk_redirect
    from app.notify.maxbot import webhook_url

    src = dict(cfg.sources)
    mx = stored.get("max") or {}
    return {
        "methods": [{"key": k, "label": l, "hint": h, "on": cfg.auth_on(k)} for k, l, h in AUTH_METHODS],
        "vk": {"client_id": cfg.vk_client_id, "source": src.get("vk_client_id") or "",
               "redirect_uri": vk_redirect(), "ready": bool(cfg.vk_client_id)},
        "max": {"username": cfg.max_username, "has_token": bool(cfg.max_token), "source": src.get("max_token") or "",
                "webhook": webhook_url(), "connected_at": mx.get("connected_at"), "error": mx.get("error"),
                "ready": bool(cfg.max_token and cfg.max_username)},
        "telegram": {"ready": cfg.telegram, "username": tg_name},
        "email_ready": cfg.email,
        "can_store": bool(settings.secrets_key),
    }


@router.get("/auth")
async def get_auth(tenant: CurrentTenant, me: DevStaff):
    return _auth_out((tenant.settings or {}).get("auth") or {}, await integrations.get(), await integrations.client_username())


class AuthIn(BaseModel):
    methods: dict[str, bool] = Field(default_factory=dict)
    vk_client_id: str | None = Field(default=None, max_length=40, pattern=r"^\d*$")  # "" — вернуть значение из .env
    max_token: str | None = Field(default=None, max_length=300)  # "" — удалить сохранённый (вернуться к .env)


@router.put("/auth")
async def put_auth(body: AuthIn, request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    from app.notify import maxbot

    st = dict((tenant.settings or {}).get("auth") or {})
    keys = {k for k, *_ in AUTH_METHODS}
    if bad := set(body.methods) - keys:
        raise HTTPException(422, f"Неизвестные способы входа: {', '.join(sorted(bad))}")
    methods = {**(st.get("methods") or {}), **body.methods}
    if not any(methods.get(k, integrations.AUTH_DEFAULTS[k]) for k in ("email", "telegram", "vk", "max")):
        raise HTTPException(422, "Оставьте хотя бы один способ входа — иначе клиенты не смогут войти")
    st["methods"] = methods
    if body.vk_client_id is not None:
        st["vk"] = {**(st.get("vk") or {}), "client_id": body.vk_client_id.strip()} if body.vk_client_id.strip() else {}
    if body.max_token is not None:
        token = body.max_token.strip()
        old = integrations.decrypt((st.get("max") or {}).get("token") or "")
        if old and old != token:
            await maxbot.unsubscribe(old)
        if token:
            if not settings.secrets_key:
                raise HTTPException(422, "На сервере не задан SECRETS_KEY — токен можно задать только в .env (MAX_BOT_TOKEN)")
            try:
                info = await maxbot.bot_info(token)
            except maxbot.MaxError as e:
                raise HTTPException(422, f"MAX не принял токен: {e}")
            st["max"] = {"token": integrations.encrypt(token), "username": info["username"], "name": info["name"]}
        else:
            st["max"] = {}
    _save(tenant, "auth", st)
    await audit(db, tenant.id, me.id, "settings.auth", "tenant", tenant.id,
                {"methods": body.methods, "vk_client_id": body.vk_client_id,
                 "max_token": None if body.max_token is None else ("set" if body.max_token else "cleared")}, request)
    await db.commit()
    integrations.invalidate()
    return _auth_out(st, await integrations.get(), await integrations.client_username())


@router.post("/auth/max/connect", dependencies=[rate_limit("max-connect", 10, 300)])
async def connect_max(request: Request, db: DB, tenant: CurrentTenant, me: DevStaff):
    """Проверить токен MAX, узнать имя бота и подписать вебхук на события (вход через бота)."""
    from app.notify import maxbot

    cfg = await integrations.get()
    if not cfg.max_token:
        raise HTTPException(422, "Сначала задайте токен бота MAX")
    st = dict((tenant.settings or {}).get("auth") or {})
    mx = dict(st.get("max") or {})
    try:
        info = await maxbot.bot_info(cfg.max_token)
        await maxbot.subscribe(cfg.max_token)
        mx.update({"username": info["username"] or mx.get("username"), "name": info["name"],
                   "connected_at": utcnow().isoformat(), "error": None})
    except maxbot.MaxError as e:
        mx["error"] = str(e)
    if mx.get("token") or not cfg.max_token:
        st["max"] = mx
    else:  # токен из .env: имя бота и статус всё равно запоминаем
        st["max"] = {k: v for k, v in mx.items() if k != "token"}
    _save(tenant, "auth", st)
    await audit(db, tenant.id, me.id, "settings.auth_max_connect", "tenant", tenant.id, {"error": mx.get("error")}, request)
    await db.commit()
    integrations.invalidate()
    if mx.get("error"):
        raise HTTPException(502, f"MAX: {mx['error']}")
    return _auth_out(st, await integrations.get(), await integrations.client_username())
