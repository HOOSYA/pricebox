"""Команда менеджеров: привязка клиентов и заказов к менеджеру, настройки сотрудника,
статусы позиций заказа (нет/брак/пересорт, замена), чат по заказу.

Revision ID: c1a2b3d4e5f6
Revises: b7c1d2e3f4a5
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = 'c1a2b3d4e5f6'
down_revision = 'b7c1d2e3f4a5'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('customers', sa.Column('manager_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_customers_manager_id_staff_users', 'customers', 'staff_users', ['manager_id'], ['id'],
                          ondelete='SET NULL')
    op.create_index('ix_customers_manager_id', 'customers', ['manager_id'])
    op.add_column('orders', sa.Column('manager_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_orders_manager_id_staff_users', 'orders', 'staff_users', ['manager_id'], ['id'],
                          ondelete='SET NULL')
    op.create_index('ix_orders_manager_id', 'orders', ['manager_id'])
    op.add_column('staff_users', sa.Column('settings', postgresql.JSONB(), server_default='{}', nullable=False))

    op.add_column('order_items', sa.Column('status', sa.String(16), server_default='ok', nullable=False))
    op.add_column('order_items', sa.Column('status_note', sa.Text(), nullable=True))
    op.add_column('order_items', sa.Column('replacement', postgresql.JSONB(), nullable=True))

    op.create_table(
        'order_messages',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('order_id', sa.Integer(), sa.ForeignKey('orders.id', ondelete='CASCADE', name='fk_order_messages_order_id_orders'),
                  nullable=False),
        sa.Column('author', sa.String(10), nullable=False),  # customer | staff | system
        sa.Column('staff_user_id', sa.Integer(),
                  sa.ForeignKey('staff_users.id', ondelete='SET NULL', name='fk_order_messages_staff_user_id_staff_users')),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('read_at', sa.DateTime(timezone=True), nullable=True),  # прочитано другой стороной
        sa.PrimaryKeyConstraint('id', name='pk_order_messages'),
    )
    op.create_index('ix_order_messages_order_id', 'order_messages', ['order_id', 'id'])


def downgrade() -> None:
    op.drop_table('order_messages')
    for c in ('replacement', 'status_note', 'status'):
        op.drop_column('order_items', c)
    op.drop_column('staff_users', 'settings')
    op.drop_index('ix_orders_manager_id', 'orders')
    op.drop_constraint('fk_orders_manager_id_staff_users', 'orders', type_='foreignkey')
    op.drop_column('orders', 'manager_id')
    op.drop_index('ix_customers_manager_id', 'customers')
    op.drop_constraint('fk_customers_manager_id_staff_users', 'customers', type_='foreignkey')
    op.drop_column('customers', 'manager_id')
