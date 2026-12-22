import json
import os
from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Адрес сайта, заданный в админке (Настройки → Адрес сайта: домен и HTTPS). Лежит в общем томе uploads —
# его видят api, worker и bot; веб-сервер этот том наружу не отдаёт.
SITE_FILE = "/data/uploads/site.json"
_site: tuple[float, dict] = (0.0, {})


def site_state() -> dict:
    """{"domain": "price.example.ru", "https": true} или {} — если в админке ничего не меняли."""
    global _site
    try:
        m = os.stat(SITE_FILE).st_mtime
    except OSError:
        return {}
    if m != _site[0]:
        try:
            with open(SITE_FILE, encoding="utf-8") as f:
                _site = (m, json.load(f))
        except (OSError, ValueError):
            return {}
    return _site[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: str = "dev"  # dev | prod
    # Внешний адрес сайта (ссылки в письмах и ботах): PUBLIC_URL из .env, а если в админке задан домен/HTTPS — он
    public_url_env: str = Field("http://localhost:8088", validation_alias=AliasChoices("PUBLIC_URL", "public_url"))
    database_url: str = "postgresql+asyncpg://flower:flower@postgres:5432/flower"
    redis_url: str = "redis://redis:6379/0"
    default_tenant: str = "main"  # slug компании по умолчанию (в .env — DEFAULT_TENANT)

    session_ttl_days: int = 30
    staff_session_ttl_hours: int = 12

    # Telegram — токен только из окружения
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    secrets_key: str = ""  # Fernet-ключ: токены ботов, сохранённые из админки, лежат в БД зашифрованными
    telegram_webhook_secret: str = ""
    telegram_initdata_max_age: int = 86400
    # Если api.telegram.org недоступен с сервера: свой адрес Bot API (зеркало/прокси) или HTTP(S)/SOCKS-прокси
    telegram_api_url: str = "https://api.telegram.org"
    telegram_proxy: str = ""
    # polling — сервер сам забирает сообщения (работает за NAT/домашним интернетом, входящий доступ не нужен);
    # webhook — Telegram присылает сообщения на https://<домен>/api/telegram/webhook
    telegram_mode: str = "polling"

    # Каталог поставщика Crocus (страница разработчика /admin/dev/crocus). Без входа видно почти всё; если нужен
    # аккаунт владельца — сюда заголовок Cookie его вошедшей сессии crocusshop (вход клиент сам не делает).
    crocus_cookie: str = ""
    crocus_proxy: str = ""  # HTTP(S)/SOCKS-прокси, если сайт поставщика недоступен с сервера

    # VK ID (OAuth 2.1 + PKCE): ID приложения и сервисный ключ из кабинета id.vk.ru.
    # Значения по умолчанию — их можно переопределить в админке (Настройки → Вход), там они хранятся зашифрованными.
    vk_client_id: str = ""
    vk_client_secret: str = ""  # сервисный ключ доступа (service_token) — для конфиденциального приложения

    # MAX: бот партнёрской платформы (business.max.ru) — вход на сайте через бота и вход в мини-приложении MAX
    max_client_id: str = ""  # не используется: OAuth для сайтов у MAX нет
    max_client_secret: str = ""
    max_bot_token: str = ""
    max_bot_username: str = ""
    # platform-api2.max.ru подписан сертификатом Минцифры (нет в стандартных хранилищах доверия) —
    # тот же API на platform-api.max.ru с обычным сертификатом, проверка TLS не отключается
    max_api_url: str = "https://platform-api.max.ru"
    # Аварийный вход в админку по email+паролю сотрудника. Обычно выключен: вход один — аккаунт сайта + роль.
    staff_password_login: bool = False

    # Email
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "noreply@example.com"
    smtp_tls: bool = True
    # Отправка через настоящий ящик (relay в контейнере mail). Если задан — письма уходят от имени этого ящика:
    # у серверов почтового хостинга правильный PTR, SPF и DKIM, поэтому письма не попадают в спам.
    # Письмо «подтвердите email» после регистрации. Пока выключено: аккаунт работает сразу, письма не шлём.
    email_verification: bool = False
    mail_relayhost: str = ""
    mail_relay_user: str = ""

    # S3 / MinIO
    s3_endpoint: str = "http://minio:9000"
    s3_public_url: str = "/media"
    s3_bucket: str = "flowers"
    s3_access_key: str = ""
    s3_secret_key: str = ""

    max_upload_mb: int = 15
    cors_origins: str = ""

    @property
    def public_url(self) -> str:
        st = site_state()
        if st.get("domain"):
            return f"{'https' if st.get('https') else 'http'}://{st['domain']}"
        return self.public_url_env

    @public_url.setter
    def public_url(self, v: str) -> None:  # для тестов
        self.public_url_env = v


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
