"""Общий чат с клиентом: сообщения принадлежат клиенту, заказ — необязательная метка (отрывок диалога по заказу)

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
"""
import sqlalchemy as sa
from alembic import op

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("order_messages", sa.Column("tenant_id", sa.Integer))
    op.add_column("order_messages", sa.Column("customer_id", sa.Integer))
    # web | telegram | max — откуда пришло сообщение
    op.add_column("order_messages", sa.Column("source", sa.String(10), nullable=False, server_default="web"))
    op.execute("UPDATE order_messages m SET tenant_id = o.tenant_id, customer_id = o.customer_id FROM orders o WHERE o.id = m.order_id")
    op.alter_column("order_messages", "tenant_id", nullable=False)
    op.alter_column("order_messages", "customer_id", nullable=False)
    op.create_foreign_key("fk_order_messages_tenant_id_tenants", "order_messages", "tenants", ["tenant_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_order_messages_customer_id_customers", "order_messages", "customers", ["customer_id"], ["id"], ondelete="CASCADE")
    op.alter_column("order_messages", "order_id", nullable=True)
    # удаление заказа не стирает переписку — сообщение просто теряет метку
    op.drop_constraint("fk_order_messages_order_id_orders", "order_messages", type_="foreignkey")
    op.create_foreign_key("fk_order_messages_order_id_orders", "order_messages", "orders", ["order_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_order_messages_customer", "order_messages", ["customer_id", "id"])
    op.create_index("ix_order_messages_tenant_unread", "order_messages", ["tenant_id", "customer_id"],
                    postgresql_where=sa.text("read_at IS NULL AND author = 'customer'"))


def downgrade():
    op.drop_index("ix_order_messages_tenant_unread", "order_messages")
    op.drop_index("ix_order_messages_customer", "order_messages")
    op.execute("DELETE FROM order_messages WHERE order_id IS NULL")
    op.drop_constraint("fk_order_messages_order_id_orders", "order_messages", type_="foreignkey")
    op.create_foreign_key("fk_order_messages_order_id_orders", "order_messages", "orders", ["order_id"], ["id"], ondelete="CASCADE")
    op.drop_constraint("fk_order_messages_customer_id_customers", "order_messages", type_="foreignkey")
    op.drop_constraint("fk_order_messages_tenant_id_tenants", "order_messages", type_="foreignkey")
    op.alter_column("order_messages", "order_id", nullable=False)
    op.drop_column("order_messages", "source")
    op.drop_column("order_messages", "customer_id")
    op.drop_column("order_messages", "tenant_id")
