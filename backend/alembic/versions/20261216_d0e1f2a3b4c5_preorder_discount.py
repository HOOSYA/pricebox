"""Предзаказ, персональная скидка, «подешевело / снова в продаже», push-уведомления

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "d0e1f2a3b4c5"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade():
    # Карточка может не участвовать в предзаказе (снята с производства и т. п.)
    op.add_column("products", sa.Column("no_preorder", sa.Boolean, nullable=False, server_default="false"))
    # Цена в прошлом прайсе (если изменилась) и «снова в продаже» — для пометок в каталоге
    op.add_column("price_items", sa.Column("prev_price", sa.Numeric(12, 2)))
    op.add_column("price_items", sa.Column("is_back", sa.Boolean, nullable=False, server_default="false"))
    # Заказ: обычный или предзаказ (с меткой круга), персональная скидка
    op.add_column("orders", sa.Column("kind", sa.String(10), nullable=False, server_default="order"))
    op.add_column("orders", sa.Column("preorder_round", sa.String(32)))
    op.add_column("orders", sa.Column("discount_pct", sa.Numeric(5, 2), nullable=False, server_default="0"))
    op.add_column("orders", sa.Column("subtotal", sa.Numeric(12, 2)))
    op.execute("UPDATE orders SET subtotal = total")
    op.create_index("ix_orders_tenant_round", "orders", ["tenant_id", "kind", "preorder_round"])
    op.add_column("customers", sa.Column("discount_pct", sa.Numeric(5, 2), nullable=False, server_default="0"))
    op.add_column("carts", sa.Column("pre_lines", JSONB, nullable=False, server_default="[]"))
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("tenant_id", sa.Integer, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("customer_id", sa.Integer, sa.ForeignKey("customers.id", ondelete="CASCADE"), index=True),
        sa.Column("staff_user_id", sa.Integer, sa.ForeignKey("staff_users.id", ondelete="CASCADE"), index=True),
        sa.Column("endpoint", sa.Text, nullable=False, unique=True),
        sa.Column("p256dh", sa.String(200), nullable=False),
        sa.Column("auth", sa.String(100), nullable=False),
        sa.Column("user_agent", sa.String(300)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("failed", sa.Integer, nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_table("push_subscriptions")
    op.drop_column("carts", "pre_lines")
    op.drop_column("customers", "discount_pct")
    op.drop_index("ix_orders_tenant_round", "orders")
    for c in ("subtotal", "discount_pct", "preorder_round", "kind"):
        op.drop_column("orders", c)
    op.drop_column("price_items", "is_back")
    op.drop_column("price_items", "prev_price")
    op.drop_column("products", "no_preorder")
