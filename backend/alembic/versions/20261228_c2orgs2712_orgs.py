"""ИП с несколькими адресами: организация клиента, участники (люди на адресах), приглашения;
адрес и ветка чата у заказа, org_id у точек и сообщений.

Только новые таблицы и nullable-колонки (chat_in_common — с серверным значением false), живые строки не переписываются.

Revision ID: c2orgs2712
Revises: f2a3b4c5d6e7
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "c2orgs2712"
down_revision = "f2a3b4c5d6e7"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "customer_orgs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("tenant_id", sa.Integer, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("inn", sa.String(20)),
        sa.Column("owner_customer_id", sa.Integer, sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("manager_id", sa.Integer, sa.ForeignKey("staff_users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "customer_org_members",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("tenant_id", sa.Integer, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("org_id", sa.Integer, sa.ForeignKey("customer_orgs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("customer_id", sa.Integer, sa.ForeignKey("customers.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("role", sa.String(10), nullable=False, server_default="member"),
        sa.Column("all_points", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("reads", JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_table(
        "customer_org_invites",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("tenant_id", sa.Integer, sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("org_id", sa.Integer, sa.ForeignKey("customer_orgs.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("label", sa.String(200), nullable=False, server_default=""),
        sa.Column("point_ids", JSONB, nullable=False, server_default="[]"),
        sa.Column("all_points", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("customers.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True)),
        sa.Column("used_by", sa.Integer, sa.ForeignKey("customers.id", ondelete="SET NULL")),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
    )
    op.add_column("customer_points", sa.Column("org_id", sa.Integer, sa.ForeignKey("customer_orgs.id", ondelete="SET NULL")))
    op.create_index("ix_customer_points_org_id", "customer_points", ["org_id"])
    op.create_table(
        "customer_org_member_points",
        sa.Column("member_id", sa.Integer, sa.ForeignKey("customer_org_members.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("point_id", sa.Integer, sa.ForeignKey("customer_points.id", ondelete="CASCADE"), primary_key=True),
    )
    op.add_column("orders", sa.Column("org_id", sa.Integer, sa.ForeignKey("customer_orgs.id", ondelete="SET NULL")))
    op.add_column("orders", sa.Column("point_id", sa.Integer, sa.ForeignKey("customer_points.id", ondelete="SET NULL")))
    op.add_column("orders", sa.Column("chat_in_common", sa.Boolean, nullable=False, server_default="false"))
    op.create_index("ix_orders_org_id", "orders", ["org_id"])
    op.add_column("order_messages", sa.Column("org_id", sa.Integer, sa.ForeignKey("customer_orgs.id", ondelete="SET NULL")))
    # Список чатов менеджера: последнее сообщение и непрочитанные по ИП (частичный — обычных клиентов не задевает)
    op.create_index("ix_order_messages_org", "order_messages", ["org_id", "id"], postgresql_where=sa.text("org_id IS NOT NULL"))


def downgrade():
    op.drop_index("ix_order_messages_org", table_name="order_messages")
    op.drop_column("order_messages", "org_id")
    op.drop_index("ix_orders_org_id", table_name="orders")
    op.drop_column("orders", "chat_in_common")
    op.drop_column("orders", "point_id")
    op.drop_column("orders", "org_id")
    op.drop_table("customer_org_member_points")
    op.drop_index("ix_customer_points_org_id", table_name="customer_points")
    op.drop_column("customer_points", "org_id")
    op.drop_table("customer_org_invites")
    op.drop_table("customer_org_members")
    op.drop_table("customer_orgs")
