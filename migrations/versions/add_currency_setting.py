"""Add tenant currency setting.

Revision ID: add_currency_setting
Revises: add_share_links, add_installation_installer_name
"""

from alembic import op
import sqlalchemy as sa


revision = 'add_currency_setting'
down_revision = ('add_share_links', 'add_installation_installer_name')
branch_labels = None
depends_on = None


def _has_column(table, column):
    inspector = sa.inspect(op.get_bind())
    return column in [c['name'] for c in inspector.get_columns(table)]


def upgrade():
    if _has_column('tenants', 'currency_code'):
        return
    op.add_column(
        'tenants',
        sa.Column('currency_code', sa.String(length=3), nullable=False, server_default='INR'),
    )


def downgrade():
    if _has_column('tenants', 'currency_code'):
        op.drop_column('tenants', 'currency_code')
