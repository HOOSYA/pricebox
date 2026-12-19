from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, SmallInteger, String, Text, UniqueConstraint, func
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
                      Index("ix_order_messages_customer", "customer_id", "id"))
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
