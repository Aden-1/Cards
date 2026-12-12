"""Give saved feedback a category while keeping existing messages in the inbox."""

from alembic import op
import sqlalchemy as sa

revision = '20261212020000'
down_revision = '20261212010000'
branch_labels = None
depends_on = None


def upgrade():
    # NULL is the inbox state, so existing rows need no backfill.
    op.add_column('feedback', sa.Column('category', sa.String(16)))


def downgrade():
    op.drop_column('feedback', 'category')
