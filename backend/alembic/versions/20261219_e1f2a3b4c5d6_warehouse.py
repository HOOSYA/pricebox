"""Склад: сборка заказа кладовщиком (видит только менеджер), отметки кладовщика на подтверждение менеджеру

Revision ID: e1f2a3b4c5d6
Revises: d0e1f2a3b4c5
"""
import sqlalchemy as sa
from alembic import op

revision = "e1f2a3b4c5d6"
down_revision = "d0e1f2a3b4c5"
branch_labels = None
depends_on = None


def upgrade():
    # Состояние сборки: null — ждёт, picking — собирается, picked — собран кладовщиком (ждёт подтверждения менеджера)
    op.add_column("orders", sa.Column("wh_state", sa.String(12)))
    op.add_column("orders", sa.Column("wh_by", sa.Integer, sa.ForeignKey("staff_users.id", ondelete="SET NULL")))
    op.add_column("orders", sa.Column("wh_started_at", sa.DateTime(timezone=True)))
    op.add_column("orders", sa.Column("wh_done_at", sa.DateTime(timezone=True)))
    # Позиция: сколько упаковок взято; отметка кладовщика (short|missing|quality|missort) — клиенту только после менеджера
    op.add_column("order_items", sa.Column("picked", sa.Integer))
    op.add_column("order_items", sa.Column("wh_mark", sa.String(12)))
    op.add_column("order_items", sa.Column("wh_note", sa.Text))
    op.add_column("order_items", sa.Column("wh_qty", sa.Integer))


def downgrade():
    for c in ("wh_qty", "wh_note", "wh_mark", "picked"):
        op.drop_column("order_items", c)
    for c in ("wh_done_at", "wh_started_at", "wh_by", "wh_state"):
        op.drop_column("orders", c)
