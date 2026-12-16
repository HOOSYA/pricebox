from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base, Timestamped

DEFAULT_TENANT_SETTINGS = {
    "match_auto_threshold": 95,
    "match_review_threshold": 80,
    "telegram_recipients": [],  # chat_id получателей уведомлений о заказах
    "theme": {"accent": "#7A1230"},
}


class Tenant(Base, Timestamped):
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200), default="Актуальный прайс")
    manager_name: Mapped[str] = mapped_column(String(200), default="")
    domain: Mapped[str | None] = mapped_column(String(200), unique=True)
    settings: Mapped[dict] = mapped_column(JSONB, default=lambda: dict(DEFAULT_TENANT_SETTINGS))
    # Указатель на опубликованную версию прайса: переключается атомарно в транзакции публикации
    current_price_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("price_versions.id", use_alter=True, ondelete="SET NULL")
    )


class StaffUser(Base, Timestamped):
    __tablename__ = "staff_users"
    __table_args__ = (UniqueConstraint("tenant_id", "email"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(200), default="")
    role: Mapped[str] = mapped_column(String(20), default="manager")  # owner | admin (старший менеджер) | manager | purchasing
    telegram_id: Mapped[int | None] = mapped_column(BigInteger)
    # Единый вход: клиентский аккаунт сотрудника (привязывается явно из админки, не по совпадению email)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    settings: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")  # уведомления, приём заказов своих клиентов
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Customer(Base, Timestamped):
    __tablename__ = "customers"
    __table_args__ = (Index("ix_customers_tenant_phone", "tenant_id", "phone"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(254))
    company: Mapped[str | None] = mapped_column(String(200))
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL", use_alter=True), index=True)
    notes: Mapped[str | None] = mapped_column(Text)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Одобрение регистрации: approved | pending | rejected (см. Настройки → Доступ у разработчика)
    access: Mapped[str] = mapped_column(String(16), default="approved", server_default="approved")
    access_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    access_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL", use_alter=True))
    # Дополнительные контакты: [{"kind": "email"|"phone", "value", "source", "verified"}]. Основные email/phone
    # при привязке новых способов входа не меняются — почта из VK и т. п. записывается сюда.
    contacts: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    # Персональная скидка (%), ставит менеджер; применяется к сумме заказа
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0, server_default="0")


class AuthIdentity(Base, Timestamped):
    """Способ входа клиента. Несколько identity → один customer (без дублей в CRM)."""

    __tablename__ = "auth_identities"
    __table_args__ = (UniqueConstraint("tenant_id", "provider", "provider_uid"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(20))  # telegram | vk | max | email
    provider_uid: Mapped[str] = mapped_column(String(254))
    secret_hash: Mapped[str | None] = mapped_column(String(255))  # пароль для email
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict] = mapped_column(JSONB, default=dict)


class Session(Base):
    __tablename__ = "sessions"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    subject_type: Mapped[str] = mapped_column(String(10))  # customer | staff
    subject_id: Mapped[int] = mapped_column(index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))


class EmailToken(Base):
    __tablename__ = "email_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(254))
    purpose: Mapped[str] = mapped_column(String(10))  # verify | reset | magic (вход по ссылке) | bind (привязка почты)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))  # для bind
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    data: Mapped[dict] = mapped_column(JSONB, default=dict)
    ip: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)


class NotificationLog(Base):
    __tablename__ = "notification_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    dedup_key: Mapped[str] = mapped_column(String(200), unique=True)  # защита от повторной отправки
    channel: Mapped[str] = mapped_column(String(20), default="telegram")
    recipient: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(40))
    ref_id: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | sent | failed
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Cart(Base):
    """Корзина клиента на сервере: одна на аккаунт — видна на сайте, в Telegram и MAX, на любом устройстве."""

    __tablename__ = "carts"
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    lines: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    pre_lines: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")  # корзина предзаказа
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PushSubscription(Base):
    """Подписка браузера/установленного приложения на push-уведомления (Web Push, VAPID)."""

    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    failed: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
