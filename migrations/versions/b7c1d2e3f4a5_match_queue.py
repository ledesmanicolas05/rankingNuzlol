"""Store the ranked queue of each saved match (SoloQ 420 / Flex 440)

Revision ID: b7c1d2e3f4a5
Revises: a1b2c3d4e5f6
Create Date: 2026-12-10

"""
from alembic import op
import sqlalchemy as sa


revision = 'b7c1d2e3f4a5'
down_revision = 'a1b2c3d4e5f6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('solo_match', schema=None) as batch_op:
        batch_op.add_column(sa.Column('queue_id', sa.Integer(), nullable=False, server_default='420'))
        batch_op.create_index('ix_solo_match_user_queue_date', ['user_id', 'queue_id', 'date'], unique=False)


def downgrade():
    with op.batch_alter_table('solo_match', schema=None) as batch_op:
        batch_op.drop_index('ix_solo_match_user_queue_date')
        batch_op.drop_column('queue_id')
