"""staff_users.customer_id (единый вход) и products.hidden (ручное скрытие карточки)

Revision ID: b7c1d2e3f4a5
Revises: 3fee8bc4aece
"""
import sqlalchemy as sa
from alembic import op

revision = 'b7c1d2e3f4a5'
down_revision = '3fee8bc4aece'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('staff_users', sa.Column('customer_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_staff_users_customer_id_customers', 'staff_users', 'customers', ['customer_id'], ['id'],
                          ondelete='SET NULL')
    op.create_unique_constraint('uq_staff_users_customer_id', 'staff_users', ['customer_id'])
    # Ручное скрытие карточки из каталога — публикация прайса его не трогает
    op.add_column('products', sa.Column('hidden', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    op.drop_column('products', 'hidden')
    op.drop_constraint('uq_staff_users_customer_id', 'staff_users', type_='unique')
    op.drop_constraint('fk_staff_users_customer_id_customers', 'staff_users', type_='foreignkey')
    op.drop_column('staff_users', 'customer_id')
