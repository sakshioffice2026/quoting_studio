"""Add visual_scenes and visual_scene_openings (project-level photo scene).

Revision ID: add_visual_scenes
Revises: add_installation_installer_name
Create Date: 2026-10-06 00:00:01.000000
"""
from alembic import op
import sqlalchemy as sa


revision      = 'add_visual_scenes'
down_revision = 'add_installation_installer_name'
branch_labels = None
depends_on    = None


def upgrade():
    op.create_table(
        'visual_scenes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('tenant_id', sa.Integer(), sa.ForeignKey('tenants.id'),
                  nullable=False),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id'),
                  nullable=False),
        sa.Column('quotation_id', sa.Integer(), sa.ForeignKey('quotations.id'),
                  nullable=True),
        sa.Column('photo_path', sa.String(length=500), nullable=True),
        sa.Column('photo_width', sa.Integer(), nullable=True),
        sa.Column('photo_height', sa.Integer(), nullable=True),
        sa.Column('rendered_path', sa.String(length=500), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False,
                  server_default='1'),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_visual_scenes_tenant_id', 'visual_scenes',
                    ['tenant_id'])
    op.create_index('ix_visual_scenes_project_id', 'visual_scenes',
                    ['project_id'])
    op.create_index('ix_visual_scenes_quotation_id', 'visual_scenes',
                    ['quotation_id'])

    op.create_table(
        'visual_scene_openings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('scene_id', sa.Integer(),
                  sa.ForeignKey('visual_scenes.id'), nullable=False),
        sa.Column('window_id', sa.Integer(), sa.ForeignKey('windows.id'),
                  nullable=False),
        sa.Column('corners_json', sa.Text(), nullable=True),
        sa.Column('opacity', sa.Float(), nullable=False,
                  server_default='0.92'),
        sa.Column('brightness', sa.Float(), nullable=False,
                  server_default='1.0'),
        sa.Column('glass_tint', sa.String(length=20), nullable=False,
                  server_default='clear'),
        sa.Column('z_index', sa.Integer(), nullable=False,
                  server_default='0'),
        sa.Column('created_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_visual_scene_openings_scene_id',
                    'visual_scene_openings', ['scene_id'])
    op.create_index('ix_visual_scene_openings_window_id',
                    'visual_scene_openings', ['window_id'])


def downgrade():
    op.drop_index('ix_visual_scene_openings_window_id',
                  table_name='visual_scene_openings')
    op.drop_index('ix_visual_scene_openings_scene_id',
                  table_name='visual_scene_openings')
    op.drop_table('visual_scene_openings')
    op.drop_index('ix_visual_scenes_quotation_id', table_name='visual_scenes')
    op.drop_index('ix_visual_scenes_project_id', table_name='visual_scenes')
    op.drop_index('ix_visual_scenes_tenant_id', table_name='visual_scenes')
    op.drop_table('visual_scenes')
