from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, SmallInteger, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, Timestamped

ORDER_STATUSES = {
    "new": "Новый",
    "accepted": "Принят",
    "processing": "В обработке",
    "awaiting": "Ожидает подтверждения",
    "assembled": "Собран",
    "done": "Завершён",
    "cancelled": "Отменён",
}


class Order(Base, Timestamped):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("tenant_id", "number"),
        UniqueConstraint("tenant_id", "idempotency_key"),
        Index("ix_orders_tenant_status", "tenant_id", "status"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="new")
    contact: Mapped[dict] = mapped_column(JSONB, default=dict)  # имя/телефон/компания на момент заказа
    comment: Mapped[str | None] = mapped_column(Text)
    desired_date: Mapped[date | None] = mapped_column(Date)
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=0)  # к оплате — со скидкой
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # сумма позиций без скидки
    discount_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=0, server_default="0")
    kind: Mapped[str] = mapped_column(String(10), default="order", server_default="order")  # order | preorder
    preorder_round: Mapped[str | None] = mapped_column(String(32))  # начало круга предзаказа (ISO), для сводки
    price_version_id: Mapped[int | None] = mapped_column(ForeignKey("price_versions.id", ondelete="SET NULL"))
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"), index=True)
    # Отзыв клиента после завершения: оценка 1–5 (из неё — рейтинг менеджера) и комментарий
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    rating_comment: Mapped[str | None] = mapped_column(Text)
    rated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Претензия после получения (цветы приехали плохие и т. п.): open — ждёт менеджера, resolved — решена
    claim_status: Mapped[str | None] = mapped_column(String(10))
    claim_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Доставка (снимок на момент заказа): internal — наша доставка, pickup — самовывоз, external — такси/курьер
    delivery: Mapped[dict | None] = mapped_column(JSONB)
    # Сборка на складе — видит только менеджер; клиент увидит «Собран», когда менеджер подтвердит
    wh_state: Mapped[str | None] = mapped_column(String(12))  # None | picking | picked
    wh_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    wh_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    wh_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Заказ ИП (организации клиента): для какого адреса-магазина и куда идёт его переписка.
    # chat_in_common=False — у заказа своя ветка чата; True — сообщения ветки видны и в общем чате ИП.
    org_id: Mapped[int | None] = mapped_column(ForeignKey("customer_orgs.id", ondelete="SET NULL"), index=True)
    point_id: Mapped[int | None] = mapped_column(ForeignKey("customer_points.id", ondelete="SET NULL"))
    chat_in_common: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    items: Mapped[list["OrderItem"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(300))
    pack_qty: Mapped[int | None] = mapped_column(Integer)
    price_unit: Mapped[str] = mapped_column(String(10))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # цена за упаковку на момент заказа
    qty: Mapped[int] = mapped_column(Integer)  # количество упаковок
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    image_key: Mapped[str | None] = mapped_column(String(300))
    # Позиция может «не доехать»: статус ставит менеджер/закупка, клиенту предлагается замена или позиция снимается
    status: Mapped[str] = mapped_column(String(16), default="ok", server_default="ok")
    status_note: Mapped[str | None] = mapped_column(Text)
    replacement: Mapped[dict | None] = mapped_column(JSONB)
    # Склад: взято упаковок; отметка кладовщика ждёт менеджера (short — взял меньше: wh_qty из qty)
    picked: Mapped[int | None] = mapped_column(Integer)
    wh_mark: Mapped[str | None] = mapped_column(String(12))
    wh_note: Mapped[str | None] = mapped_column(Text)
    wh_qty: Mapped[int | None] = mapped_column(Integer)


ITEM_STATUSES = {
    "ok": "В заказе",
    "check": "Уточняется наличие",
    "missing": "Не приехал",
    "quality": "Брак",
    "missort": "Пересорт",
    "replace": "Предложена замена",
    "replaced": "Заменён",
    "removed": "Убран из заказа",
}
ITEM_PROBLEMS = ("check", "missing", "quality", "missort")
WH_MARKS = {"short": "Взял меньше", "missing": "Нет на складе", "quality": "Качество", "missort": "Пересорт"}


class SupplyMark(Base):
    """Отметка закупки на товар целиком (не приехал, брак, пересорт) — без привязки к заказу.
    Действует на активные заказы и на новые: позиция с этим товаром сразу получает отметку."""
    __tablename__ = "supply_marks"
    __table_args__ = (UniqueConstraint("tenant_id", "product_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(Text)
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrderMessage(Base):
    """Сообщение общего чата клиента и магазина. Диалог один на клиента; order_id — метка «по заказу №…»:
    из сообщений с меткой складывается отрывок переписки, который хранится вместе с заказом."""
    __tablename__ = "order_messages"
    __table_args__ = (Index("ix_order_messages_order_id", "order_id", "id"),
                      Index("ix_order_messages_customer", "customer_id", "id"),
                      Index("ix_order_messages_org", "org_id", "id", postgresql_where=text("org_id IS NOT NULL")))
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(10), default="web", server_default="web")  # web | telegram | max
    author: Mapped[str] = mapped_column(String(10))  # customer | staff | system
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attachments: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")  # фото: [{url, thumb, w, h}]
    kind: Mapped[str] = mapped_column(String(10), default="text", server_default="text")  # text | claim
    # Переписка ИП: org_id задан — сообщение в чатах организации (без order_id — общий чат ИП, с order_id — ветка заказа)
    org_id: Mapped[int | None] = mapped_column(ForeignKey("customer_orgs.id", ondelete="SET NULL"))


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(16), default="admin")  # admin | telegram | system
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrderChangeRequest(Base):
    """Запрос клиента на изменение заказа, который менеджер подтверждает (окно «до начала сборки»).

    Открытый (pending) запрос у заказа один: новый запрос того же вида заменяет прежний, другого вида — дополняет.
    payload: {"items": {"changes": [...], "add": [...]}, "delivery": {...}, "cancel": true, "v": номер правки}.
    """
    __tablename__ = "order_change_requests"
    __table_args__ = (Index("ix_order_change_requests_pending", "order_id", unique=True,
                            postgresql_where=text("status = 'pending'")),)
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(10))  # items | cancel | delivery
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(10), default="pending", server_default="pending")  # pending | applied | rejected
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(Text)


class OrderNote(Base):
    __tablename__ = "order_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomerNote(Base):
    __tablename__ = "customer_notes"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    staff_user_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomerPoint(Base):
    """Точка клиента: магазин с адресом и своим закупщиком (у одного ИП может быть много магазинов)."""
    __tablename__ = "customer_points"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="", server_default="")
    address: Mapped[str] = mapped_column(Text)
    contact_name: Mapped[str | None] = mapped_column(String(200))
    contact_phone: Mapped[str | None] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Адрес ИП: точка принадлежит организации (customer_id — владелец ИП), участникам раздаётся владельцем
    org_id: Mapped[int | None] = mapped_column(ForeignKey("customer_orgs.id", ondelete="SET NULL"), index=True)


class CustomerOrg(Base):
    """ИП / юрлицо клиента с несколькими адресами. Людей добавляет только владелец — приглашением."""
    __tablename__ = "customer_orgs"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    inn: Mapped[str | None] = mapped_column(String(20))
    owner_customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), unique=True)
    manager_id: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomerOrgMember(Base):
    """Человек в ИП. Один аккаунт — не больше одной организации. role: owner | member;
    all_points — отвечает за все адреса (видит всё, как владелец, но состав ИП не меняет)."""
    __tablename__ = "customer_org_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    org_id: Mapped[int] = mapped_column(ForeignKey("customer_orgs.id", ondelete="CASCADE"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="CASCADE"), unique=True)
    role: Mapped[str] = mapped_column(String(10), default="member", server_default="member")
    all_points: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Что человек уже прочитал в чатах ИП: {"0": id (общий чат), "<order_id>": id} — у каждого своё «непрочитано»
    reads: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CustomerOrgMemberPoint(Base):
    __tablename__ = "customer_org_member_points"
    member_id: Mapped[int] = mapped_column(ForeignKey("customer_org_members.id", ondelete="CASCADE"), primary_key=True)
    point_id: Mapped[int] = mapped_column(ForeignKey("customer_points.id", ondelete="CASCADE"), primary_key=True)


class CustomerOrgInvite(Base):
    """Одноразовое приглашение в ИП: в БД только хеш токена, срок — 7 дней."""
    __tablename__ = "customer_org_invites"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    org_id: Mapped[int] = mapped_column(ForeignKey("customer_orgs.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(200), default="", server_default="")
    point_ids: Mapped[list] = mapped_column(JSONB, default=list, server_default="[]")
    all_points: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_by: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
