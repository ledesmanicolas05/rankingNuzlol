"""Flex room members can leave after the draw: remember when

Revision ID: f3b4c5d6e7a8
Revises: e7a1b2c3d4f5
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa


revision = 'f3b4c5d6e7a8'
down_revision = 'e7a1b2c3d4f5'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('flex_room_member', schema=None) as batch_op:
        batch_op.add_column(sa.Column('left_at', sa.DateTime(), nullable=True))


def downgrade():
    with op.batch_alter_table('flex_room_member', schema=None) as batch_op:
        batch_op.drop_column('left_at')
