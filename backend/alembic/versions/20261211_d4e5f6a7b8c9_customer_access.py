"""Одобрение регистраций: статус доступа клиента

Revision ID: d4e5f6a7b8c9
Revises: c1a2b3d4e5f6
"""
import sqlalchemy as sa
from alembic import op

revision = 'd4e5f6a7b8c9'
down_revision = 'c1a2b3d4e5f6'
branch_labels = None
depends_on = None


def upgrade():
    # approved — цены и заказ открыты; pending — ждёт одобрения администрации; rejected — отклонён
    op.add_column('customers', sa.Column('access', sa.String(16), nullable=False, server_default='approved'))
    op.add_column('customers', sa.Column('access_at', sa.DateTime(timezone=True)))
    op.add_column('customers', sa.Column('access_by', sa.Integer(),
                                         sa.ForeignKey('staff_users.id', ondelete='SET NULL', name='fk_customers_access_by_staff_users')))
    op.create_index('ix_customers_tenant_access', 'customers', ['tenant_id', 'access'])


def downgrade():
    op.drop_index('ix_customers_tenant_access', 'customers')
    op.drop_column('customers', 'access_by')
    op.drop_column('customers', 'access_at')
    op.drop_column('customers', 'access')
