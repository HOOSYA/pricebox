"""Оценка заказа клиентом, претензии после получения, фото в чате заказа

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = 'f6a7b8c9d0e1'
down_revision = 'e5f6a7b8c9d0'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('orders', sa.Column('rating', sa.SmallInteger()))  # 1–5, оценка клиента после завершения
    op.add_column('orders', sa.Column('rating_comment', sa.Text()))
    op.add_column('orders', sa.Column('rated_at', sa.DateTime(timezone=True)))
    op.add_column('orders', sa.Column('claim_status', sa.String(10)))  # null | open | resolved
    op.add_column('orders', sa.Column('claim_at', sa.DateTime(timezone=True)))
    op.create_index('ix_orders_tenant_claim', 'orders', ['tenant_id', 'claim_status'])
    op.create_index('ix_orders_manager_rating', 'orders', ['manager_id', 'rated_at'])
    # Фото к сообщению: [{"url", "thumb", "w", "h"}]
    op.add_column('order_messages', sa.Column('attachments', postgresql.JSONB(), nullable=False, server_default='[]'))
    op.add_column('order_messages', sa.Column('kind', sa.String(10), nullable=False, server_default='text'))  # text | claim


def downgrade():
    op.drop_column('order_messages', 'kind')
    op.drop_column('order_messages', 'attachments')
    op.drop_index('ix_orders_manager_rating', 'orders')
    op.drop_index('ix_orders_tenant_claim', 'orders')
    for c in ('claim_at', 'claim_status', 'rated_at', 'rating_comment', 'rating'):
        op.drop_column('orders', c)
