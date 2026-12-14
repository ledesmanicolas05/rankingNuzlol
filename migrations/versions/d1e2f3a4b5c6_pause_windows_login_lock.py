"""Pause windows on Nuzlocke runs and login throttling on users

Revision ID: d1e2f3a4b5c6
Revises: c9d8e7f6a5b4
Create Date: 2026-12-14

"""
import calendar
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = 'd1e2f3a4b5c6'
down_revision = 'c9d8e7f6a5b4'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.add_column(sa.Column('failed_logins', sa.Integer(), nullable=False, server_default='0'))
        batch_op.add_column(sa.Column('locked_until', sa.DateTime(), nullable=True))
    with op.batch_alter_table('nuzlocke_run', schema=None) as batch_op:
        batch_op.add_column(sa.Column('pause_windows', sa.Text(), nullable=False, server_default='[]'))
    # Runs paused right now get an open window starting at the upgrade time.
    now_ms = calendar.timegm(datetime.now(timezone.utc).timetuple()) * 1000
    op.execute(sa.text("UPDATE nuzlocke_run SET pause_windows = :w WHERE is_paused")
               .bindparams(w=f'[[{now_ms}, null]]'))


def downgrade():
    with op.batch_alter_table('nuzlocke_run', schema=None) as batch_op:
        batch_op.drop_column('pause_windows')
    with op.batch_alter_table('user', schema=None) as batch_op:
        batch_op.drop_column('locked_until')
        batch_op.drop_column('failed_logins')
