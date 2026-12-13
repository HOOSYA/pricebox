"""Настройки подключений (Telegram-боты, почта).

Единая точка чтения: код не обращается к settings.telegram_*/smtp_* напрямую.
Почта и прокси — из окружения сервера (.env). Боты — два:
  client — бот клиентов (Mini App каталога, заказы, переписка);
  staff  — бот сотрудников (уведомления о заказах, ответы клиентам, вход в админку).
Токены ботов задаются в админке и хранятся в БД зашифрованными (SECRETS_KEY); токен клиентского
бота из .env — запасной вариант, пока в админке ничего не сохранено. Без бота сотрудников
уведомления сотрудникам идут через клиентского бота, как раньше.
"""
import base64
import hashlib
import time
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


@dataclass(frozen=True)
class Integrations:
    tg_token: str = ""
    tg_username: str = ""
    tg_proxy: str = ""
    tg_api_url: str = "https://api.telegram.org"
    tg_webhook_secret: str = ""
    staff_token: str = ""
    staff_username: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_tls: bool = True
    smtp_ssl: bool = False
    # Вход и регистрация (Настройки → Вход у разработчика): ключи из админки поверх .env
    vk_client_id: str = ""
    vk_secret: str = ""
    max_token: str = ""
    max_username: str = ""
    auth: tuple = ()  # ((метод, включён), …) — см. auth_on()
    sources: tuple = ()  # ((поле, "db"|"env"|""), …) — откуда взято значение, для админки

    def auth_on(self, method: str) -> bool:
        """Метод входа включён в админке (по умолчанию всё включено, кроме виджета Telegram)."""
        return dict(self.auth).get(method, AUTH_DEFAULTS.get(method, True))

    @property
    def vk(self) -> bool:
        return bool(self.vk_client_id) and self.auth_on("vk")

    @property
    def max(self) -> bool:
        return bool(self.max_token) and self.auth_on("max")

    @property
    def tg_login(self) -> bool:
        return self.telegram and self.auth_on("telegram")

    @property
    def telegram(self) -> bool:
        return bool(self.tg_token)

    @property
    def staff_bot(self) -> bool:
        """Отдельный бот сотрудников подключён."""
        return bool(self.staff_token)

    def token(self, bot: str) -> str:
        return self.staff_token if bot == "staff" and self.staff_token else self.tg_token

    def username(self, bot: str) -> str:
        return self.staff_username if bot == "staff" and self.staff_token else self.tg_username

    @property
    def email(self) -> bool:
        return bool(self.smtp_host)


# Способы входа по умолчанию. Виджет Telegram выключен: ему нужен /setdomain у @BotFather,
# а вход через бота работает в любом браузере без настройки домена.
AUTH_DEFAULTS = {"email": True, "email_password": True, "email_magic": True, "telegram": True,
                 "telegram_widget": False, "vk": True, "vk_email": True, "vk_phone": False, "max": True}

_cfg: Integrations | None = None
_loaded_at = 0.0
TTL = 15  # с; изменения из админки подхватываются всеми сервисами (api, worker, bot) не позже чем через TTL
BOTS = ("client", "staff")


class SecretsKeyMissing(RuntimeError):
    pass


def _fernet() -> Fernet:
    if not settings.secrets_key:
        raise SecretsKeyMissing("На сервере не задан SECRETS_KEY — сохранить токен нельзя")
    # любой строке-ключу ставим в соответствие корректный 32-байтный ключ Fernet
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings.secrets_key.encode()).digest()))


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except (InvalidToken, SecretsKeyMissing, ValueError):
        return ""


async def stored_bots() -> dict:
    """tenant.settings["bots"] основного магазина: {"client": {"token": <шифр>, "username": …}, "staff": {…}}."""
    return (await _stored()).get("bots") or {}


async def stored_smtp() -> dict:
    """tenant.settings["smtp"]: {"mode": "builtin"|"external", host, port, security, user, password (шифр),
    from_name, from_email}. Пароль наружу не отдаётся."""
    return (await _stored()).get("smtp") or {}


async def _stored() -> dict:
    from sqlalchemy import select

    from app.core.db import SessionLocal
    from app.models import Tenant

    try:
        async with SessionLocal() as db:
            s = (await db.execute(select(Tenant.settings).where(Tenant.slug == settings.default_tenant))).scalar_one_or_none()
    except Exception:  # noqa: BLE001 — БД недоступна: работаем на настройках из .env
        return {}
    return s or {}


def _sender() -> str:
    """Через relay почтовый хостинг примет письмо только от имени своего ящика — подставляем его адрес,
    сохраняя отображаемое имя из SMTP_FROM («Актуальный прайс <…>»)."""
    from email.utils import parseaddr

    name, addr = parseaddr(settings.smtp_from)
    if settings.mail_relayhost and "@" in settings.mail_relay_user:
        addr = settings.mail_relay_user
    return f"{name} <{addr}>" if name else addr


async def get() -> Integrations:
    global _cfg, _loaded_at
    if _cfg is None or time.monotonic() - _loaded_at > TTL:
        st = await _stored()
        bots, smtp = st.get("bots") or {}, st.get("smtp") or {}
        client, staff = bots.get("client") or {}, bots.get("staff") or {}
        ctoken = decrypt(client["token"]) if client.get("token") else ""
        stoken = decrypt(staff["token"]) if staff.get("token") else ""
        auth = st.get("auth") or {}
        vk, mx = auth.get("vk") or {}, auth.get("max") or {}
        vk_secret = decrypt(vk["secret"]) if vk.get("secret") else ""
        max_token = decrypt(mx["token"]) if mx.get("token") else ""
        _loaded_at = time.monotonic()
        _cfg = Integrations(
            vk_client_id=vk.get("client_id") or settings.vk_client_id,
            vk_secret=vk_secret or (settings.vk_client_secret if not vk.get("client_id") else ""),
            max_token=max_token or settings.max_bot_token,
            max_username=mx.get("username") or settings.max_bot_username,
            auth=tuple((k, bool(v)) for k, v in (auth.get("methods") or {}).items() if k in AUTH_DEFAULTS),
            sources=(("vk_client_id", "db" if vk.get("client_id") else ("env" if settings.vk_client_id else "")),
                     ("vk_secret", "db" if vk_secret else ("env" if settings.vk_client_secret and not vk.get("client_id") else "")),
                     ("max_token", "db" if max_token else ("env" if settings.max_bot_token else ""))),
            tg_token=ctoken or settings.telegram_bot_token,
            tg_username=(client.get("username") if ctoken else "") or settings.telegram_bot_username,
            staff_token=stoken, staff_username=(staff.get("username") or "") if stoken else "",
            tg_proxy=settings.telegram_proxy, tg_api_url=settings.telegram_api_url or "https://api.telegram.org",
            tg_webhook_secret=settings.telegram_webhook_secret,
            **_smtp_fields(smtp),
        )
    return _cfg


def _smtp_fields(smtp: dict) -> dict:
    """Почта: внешний SMTP из админки (разработчик) или встроенный сервер из .env."""
    if smtp.get("mode") == "external" and smtp.get("host"):
        sec = smtp.get("security") or "ssl"
        addr = smtp.get("from_email") or smtp.get("user") or ""
        name = smtp.get("from_name") or ""
        return {"smtp_host": smtp["host"], "smtp_port": int(smtp.get("port") or (465 if sec == "ssl" else 587)),
                "smtp_user": smtp.get("user") or "",
                "smtp_password": decrypt(smtp["password"]) if smtp.get("password") else "",
                "smtp_from": f"{name} <{addr}>" if name else addr,
                "smtp_ssl": sec == "ssl", "smtp_tls": sec == "starttls"}
    return {"smtp_host": settings.smtp_host, "smtp_port": settings.smtp_port, "smtp_user": settings.smtp_user,
            "smtp_password": settings.smtp_password, "smtp_from": _sender(),
            "smtp_ssl": settings.smtp_port == 465, "smtp_tls": settings.smtp_tls and settings.smtp_port != 465}


def invalidate() -> None:
    """Перечитать настройки (используется в тестах после подмены settings)."""
    global _cfg
    _cfg = None


async def client_username() -> str:
    """Настоящее имя клиентского бота — по getMe (кэш на час). Имя из .env могло устареть после смены бота,
    а ссылки t.me/<имя> для входа должны вести ровно в бот с этим токеном."""
    import hashlib as _h

    from app.core.deps import get_redis

    cfg = await get()
    if not cfg.tg_token:
        return ""
    key = "tg:me:" + _h.sha256(cfg.tg_token.encode()).hexdigest()[:16]
    r = get_redis()
    if cached := await r.get(key):
        return cached
    try:
        from app.notify import telegram as tg

        me = await tg.call("getMe", bot="client", _timeout=8)
        name = (me or {}).get("username") or ""
    except Exception:  # noqa: BLE001 — Telegram недоступен: используем сохранённое имя
        return cfg.tg_username
    if name:
        await r.set(key, name, ex=3600)
    return name or cfg.tg_username
