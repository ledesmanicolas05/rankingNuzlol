"""User preferences (motto, favourite champion, motion, ranking tab, glow) and a server-side roulette result

Revision ID: c9d8e7f6a5b4
Revises: b7c1d2e3f4a5
Create Date: 2026-12-12

"""
from alembic import op
import sqlalchemy as sa


revision = 'c9d8e7f6a5b4'
down_revision = 'b7c1d2e3f4a5'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('prefs_json', sa.Text(), nullable=False, server_default='{}'))
    with op.batch_alter_table('nuzlocke_run', schema=None) as batch_op:
        batch_op.add_column(sa.Column('roulette_pending', sa.String(length=30), nullable=True))


def downgrade():
    with op.batch_alter_table('nuzlocke_run', schema=None) as batch_op:
        batch_op.drop_column('roulette_pending')
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_column('prefs_json')
