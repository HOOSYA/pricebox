"""Запросы клиента на изменение заказа (состав, отмена, дата и доставка), которые подтверждает менеджер.

Только новая таблица, живые строки не трогаются. Открытый запрос у заказа один (частичный уникальный индекс).

Revision ID: chreq0101
Revises: c2orgs2712
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "chreq0101"
down_revision = "c2orgs2712"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "order_change_requests",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("order_id", sa.Integer, sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("tenant_id", sa.Integer, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("customer_id", sa.Integer, sa.ForeignKey("customers.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("payload", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("decided_by", sa.Integer, sa.ForeignKey("staff_users.id", ondelete="SET NULL")),
        sa.Column("comment", sa.Text),
    )
    op.create_index("ix_order_change_requests_pending", "order_change_requests", ["order_id"], unique=True,
                    postgresql_where=sa.text("status = 'pending'"))


def downgrade():
    op.drop_index("ix_order_change_requests_pending", table_name="order_change_requests")
    op.drop_table("order_change_requests")
