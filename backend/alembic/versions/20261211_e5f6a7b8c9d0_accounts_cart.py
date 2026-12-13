"""Единый аккаунт клиента: дополнительные контакты, корзина на сервере, привязка ссылок из писем к аккаунту

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = 'e5f6a7b8c9d0'
down_revision = 'd4e5f6a7b8c9'
branch_labels = None
depends_on = None


def upgrade():
    # Дополнительные контакты: [{"kind": "email"|"phone", "value", "source": "vk"|"telegram"|…, "verified": bool}]
    # Основные email/phone клиента при привязке новых способов входа не меняются.
    op.add_column('customers', sa.Column('contacts', postgresql.JSONB(), nullable=False, server_default='[]'))
    # Ссылка из письма «привязать почту к аккаунту» знает, к какому аккаунту её привязать
    op.add_column('email_tokens', sa.Column('customer_id', sa.Integer(),
                                            sa.ForeignKey('customers.id', ondelete='CASCADE', name='fk_email_tokens_customer')))
    op.create_table(
        'carts',
        sa.Column('customer_id', sa.Integer(), sa.ForeignKey('customers.id', ondelete='CASCADE'), primary_key=True),
        sa.Column('tenant_id', sa.Integer(), sa.ForeignKey('tenants.id', ondelete='CASCADE'), nullable=False),
        sa.Column('lines', postgresql.JSONB(), nullable=False, server_default='[]'),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table('carts')
    op.drop_column('email_tokens', 'customer_id')
    op.drop_column('customers', 'contacts')
