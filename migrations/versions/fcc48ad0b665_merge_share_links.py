"""merge share links

Revision ID: fcc48ad0b665
Revises: add_installation_installer_name, add_share_links
Create Date: 2026-09-30 10:11:16.483437

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'fcc48ad0b665'
down_revision = ('add_installation_installer_name', 'add_share_links')
branch_labels = None
depends_on = None


def upgrade():
    pass


def downgrade():
    pass
