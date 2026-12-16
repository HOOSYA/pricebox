from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    ARRAY, Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base, Timestamped

PRICE_UNITS = ("stem", "bunch", "pack", "piece")


class Category(Base, Timestamped):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("tenant_id", "slug"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(120))
    slug: Mapped[str] = mapped_column(String(120))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    icon: Mapped[str | None] = mapped_column(String(200))  # ключ изображения категории
    # Ключевые слова для автоопределения категории при импорте (нижний регистр, корни слов)
    match_keywords: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)


class Product(Base, Timestamped):
    __tablename__ = "products"
    __table_args__ = (
        Index("ix_products_tenant_active", "tenant_id", "is_active"),
        Index("ix_products_search", "search_text", postgresql_using="gin",
              postgresql_ops={"search_text": "gin_trgm_ops"}),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(300))
    aliases: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    kind: Mapped[str | None] = mapped_column(String(120))  # вид: «Роза», «Хризантема кустовая»
    variety: Mapped[str | None] = mapped_column(String(200))  # сорт: «Red Piano»
    country: Mapped[str | None] = mapped_column(String(80))
    color: Mapped[str | None] = mapped_column(String(40))
    stem_length_cm: Mapped[int | None] = mapped_column(Integer)
    pack_qty: Mapped[int | None] = mapped_column(Integer)  # разбанчовка: стеблей в банче/упаковке
    price_unit: Mapped[str] = mapped_column(String(10), default="stem")
    attributes: Mapped[dict] = mapped_column(JSONB, default=dict)
    description: Mapped[str | None] = mapped_column(Text)
    # Поля, изменённые вручную: импорт их не перезаписывает
    locked_fields: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)  # есть в текущем прайсе (ставит публикация)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # скрыт вручную
    no_preorder: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # не показывать в предзаказе
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    search_text: Mapped[str] = mapped_column(Text, default="")  # нормализованный текст для поиска

    images: Mapped[list["ProductImage"]] = relationship(
        order_by="(ProductImage.is_placeholder, ProductImage.is_main.desc(), ProductImage.sort)", lazy="selectin", cascade="all, delete-orphan"
    )
    category_links: Mapped[list["ProductCategory"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class ProductCategory(Base):
    __tablename__ = "product_categories"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"), primary_key=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, default=True)


class ProductImage(Base, Timestamped):
    __tablename__ = "product_images"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), index=True)
    storage_key: Mapped[str] = mapped_column(String(300))
    variants: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"thumb": key, "card": key, "full": key}
    width: Mapped[int | None]
    height: Mapped[int | None]
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_main: Mapped[bool] = mapped_column(Boolean, default=False)
    is_placeholder: Mapped[bool] = mapped_column(Boolean, default=False)  # фото вида, а не конкретного сорта
    credit: Mapped[str | None] = mapped_column(String(500))  # автор/лицензия для фото со свободной лицензией


class PriceVersion(Base):
    __tablename__ = "price_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    # parsing | review | publishing | published | archived | failed | discarded
    status: Mapped[str] = mapped_column(String(16), default="parsing")
    file_name: Mapped[str] = mapped_column(String(300))
    file_sha256: Mapped[str] = mapped_column(String(64))
    storage_key: Mapped[str | None] = mapped_column(String(300))
    profile_id: Mapped[int | None] = mapped_column(ForeignKey("import_profiles.id", ondelete="SET NULL"))
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    price_date: Mapped[date | None] = mapped_column(Date)  # дата из шапки прайса, если найдена
    stats: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text)


class PriceRow(Base):
    """Строка загруженного файла и решение по сопоставлению (черновик до публикации)."""

    __tablename__ = "price_rows"
    __table_args__ = (Index("ix_price_rows_version_decision", "version_id", "decision"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(ForeignKey("price_versions.id", ondelete="CASCADE"))
    sheet: Mapped[str] = mapped_column(String(120))
    row_index: Mapped[int] = mapped_column(Integer)
    raw: Mapped[dict] = mapped_column(JSONB)
    supplier_code: Mapped[str | None] = mapped_column(String(64))
    raw_name: Mapped[str] = mapped_column(String(500))
    group_name: Mapped[str | None] = mapped_column(String(200))
    parsed: Mapped[dict] = mapped_column(JSONB, default=dict)
    match_product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    confidence: Mapped[int] = mapped_column(Integer, default=0)
    match_reasons: Mapped[dict] = mapped_column(JSONB, default=dict)
    # auto | confirmed | new | skip | pending
    decision: Mapped[str] = mapped_column(String(12), default="pending")
    remember: Mapped[bool] = mapped_column(Boolean, default=False)
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    errors: Mapped[list[str]] = mapped_column(ARRAY(String), default=list)


class PriceItem(Base):
    """Цена товара в конкретной версии прайса. Каталог = товары ⋈ price_items текущей версии."""

    __tablename__ = "price_items"
    version_id: Mapped[int] = mapped_column(ForeignKey("price_versions.id", ondelete="CASCADE"), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"), primary_key=True, index=True)
    supplier_code: Mapped[str | None] = mapped_column(String(64))
    raw_name: Mapped[str] = mapped_column(String(500))
    pack_qty: Mapped[int | None] = mapped_column(Integer)
    price_unit: Mapped[str] = mapped_column(String(10), default="stem")
    price_per_stem: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    price_per_pack: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    is_new: Mapped[bool] = mapped_column(Boolean, default=False)  # впервые появился в этой версии
    prev_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))  # цена единицы заказа в прошлом прайсе, если изменилась
    is_back: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")  # снова в продаже после перерыва


class ImportProfile(Base, Timestamped):
    __tablename__ = "import_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    header_signature: Mapped[str] = mapped_column(String(64), index=True)
    header_row: Mapped[int | None] = mapped_column(Integer)
    column_map: Mapped[dict] = mapped_column(JSONB, default=dict)  # поле → индекс колонки
    options: Mapped[dict] = mapped_column(JSONB, default=dict)


class MatchMemory(Base):
    __tablename__ = "match_memory"
    __table_args__ = (UniqueConstraint("tenant_id", "source_key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"))
    source_key: Mapped[str] = mapped_column(String(300))  # "code:<код>" или "name:<нормализованное название>"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="CASCADE"))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("staff_users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
