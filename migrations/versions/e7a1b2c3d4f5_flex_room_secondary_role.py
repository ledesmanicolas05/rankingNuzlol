"""Flex rooms, secondary role and secondary champion pool

Revision ID: e7a1b2c3d4f5
Revises: d1e2f3a4b5c6
Create Date: 2026-12-16

"""
from alembic import op
import sqlalchemy as sa


revision = 'e7a1b2c3d4f5'
down_revision = 'd1e2f3a4b5c6'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('nuzlocke_run', schema=None) as batch_op:
        batch_op.add_column(sa.Column('secondary_lane', sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column('secondary_bonus_claimed', sa.Boolean(), nullable=False,
                                      server_default=sa.false()))
    with op.batch_alter_table('nuzlocke_champion', schema=None) as batch_op:
        batch_op.add_column(sa.Column('pool', sa.String(length=10), nullable=False, server_default='main'))
    with op.batch_alter_table('nuzlocke_match', schema=None) as batch_op:
        batch_op.add_column(sa.Column('pool', sa.String(length=10), nullable=False, server_default='main'))

    op.create_table(
        'flex_room',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=8), nullable=False),
        sa.Column('host_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=10), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('locked_at', sa.DateTime(), nullable=True),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('draw_json', sa.Text(), nullable=True),
        sa.Column('live_game_id', sa.BigInteger(), nullable=True),
        sa.Column('live_json', sa.Text(), nullable=True),
        sa.Column('live_checked_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['host_id'], ['user.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code'),
    )
    op.create_table(
        'flex_room_member',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('room_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('joined_at', sa.DateTime(), nullable=False),
        sa.Column('role', sa.String(length=10), nullable=True),
        sa.Column('lane', sa.String(length=20), nullable=True),
        sa.ForeignKeyConstraint(['room_id'], ['flex_room.id']),
        sa.ForeignKeyConstraint(['user_id'], ['user.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('room_id', 'user_id', name='flex_room_member_unique'),
    )
    with op.batch_alter_table('flex_room_member', schema=None) as batch_op:
        batch_op.create_index('ix_flex_room_member_room_id', ['room_id'], unique=False)
        batch_op.create_index('ix_flex_room_member_user_id', ['user_id'], unique=False)

    # Same as every other table (see a1b2c3d4e5f6): keep Supabase's public REST API out of them.
    if op.get_context().dialect.name == 'postgresql':
        for table in ('flex_room', 'flex_room_member'):
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade():
    with op.batch_alter_table('flex_room_member', schema=None) as batch_op:
        batch_op.drop_index('ix_flex_room_member_user_id')
        batch_op.drop_index('ix_flex_room_member_room_id')
    op.drop_table('flex_room_member')
    op.drop_table('flex_room')
    with op.batch_alter_table('nuzlocke_match', schema=None) as batch_op:
        batch_op.drop_column('pool')
    with op.batch_alter_table('nuzlocke_champion', schema=None) as batch_op:
        batch_op.drop_column('pool')
    with op.batch_alter_table('nuzlocke_run', schema=None) as batch_op:
        batch_op.drop_column('secondary_bonus_claimed')
        batch_op.drop_column('secondary_lane')
