"""Enable row level security on every table (Postgres only).

Supabase publishes the public schema through its REST API. With RLS on and no
policies, the anon/authenticated roles cannot read or write anything; the app
connects as the table owner, which bypasses RLS.

Revision ID: a1b2c3d4e5f6
Revises: f2e57ac51735
"""
from alembic import op

revision = 'a1b2c3d4e5f6'
down_revision = 'f2e57ac51735'
branch_labels = None
depends_on = None

TABLES = ['alembic_version', 'shop_item', 'user', 'nuzlocke_run', 'profile_cache', 'reto_q_season', 'solo_match',
          'solo_stats', 'user_items', 'nuzlocke_champion', 'nuzlocke_match', 'reto_q_entry']


def upgrade():
    if op.get_context().dialect.name != 'postgresql':
        return
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')


def downgrade():
    if op.get_context().dialect.name != 'postgresql':
        return
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
